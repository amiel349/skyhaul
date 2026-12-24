"""Test namespaces (ADR 0004): one for every test attempt, and one for a class that shares
data. Each has its own drone ids and is cleaned up by whoever opened it.

The sim and the API share one id space, ``<namespace>-dNNN``. Drone ids are never reused and
the API only soft-deletes, so a namespace name must be unique across workers and across runs
against the same database.
"""

from __future__ import annotations

import itertools
import re
import string
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from http import HTTPStatus
from pathlib import Path
from typing import Final, Protocol

from skyhaul_fleet_core.namespaces import is_reserved

from tests.client.models import ApiModel, GeoPoint
from tests.client.response import ApiResponse, NoContent
from tests.infra.utils.json_files import read_json

NAMESPACE_RE: Final = re.compile(r"[a-z0-9]{1,16}")
FIRST_OWN_INDEX: Final = 901
"""The simulator numbers its drones from d001; ids made here start far above them."""
DEMO_AREA: Final = Path(__file__).resolve().parents[2] / "contracts/geo/demo-area.v1.json"
_BASE36: Final = string.digits + string.ascii_lowercase


class _DemoArea(ApiModel):
    center: GeoPoint


def demo_center() -> GeoPoint:
    return read_json(DEMO_AREA, _DemoArea).center


@dataclass(frozen=True)
class DroneSpec:
    """What a test needs to register a drone."""

    id: str
    name: str
    home: GeoPoint


class Namespace:
    def __init__(self, name: str) -> None:
        if not NAMESPACE_RE.fullmatch(name) or is_reserved(name):
            raise ValueError(f"not a usable test namespace: {name!r}")
        self.name = name
        self._next_index = itertools.count(FIRST_OWN_INDEX)

    def drone_spec(self, home: GeoPoint | None = None) -> DroneSpec:
        """A drone of this namespace that no simulator knows."""
        drone_id = f"{self.name}-d{next(self._next_index)}"
        return DroneSpec(drone_id, f"E2E {drone_id}", home or demo_center())


class NamespaceFactory:
    """``e<run tag>w<worker>n<count>``: it starts with ``e``, so never the reserved ``sb``."""

    def __init__(self, run_tag: str, worker_id: str) -> None:
        """``run_tag``: 6 random hex characters per worker session. ``worker_id``: xdist's
        ``gw0``, ``gw1``..., or ``master`` without xdist."""
        number = worker_id.removeprefix("gw")
        self._prefix = f"e{run_tag}w{number if number.isdigit() else 0}n"
        self._count = itertools.count(1)

    def create(self) -> Namespace:
        return Namespace(self._prefix + _base36(next(self._count)))


def _base36(number: int) -> str:
    digits = ""
    while number:
        number, remainder = divmod(number, 36)
        digits = _BASE36[remainder] + digits
    return digits or "0"


class _SimulatorReset(Protocol):
    def reset(self, namespace: str) -> None: ...


class _DroneInventory(Protocol):
    def live_drone_ids(self, namespace: str) -> tuple[str, ...]: ...


class _DroneRemoval(Protocol):
    def remove(self, drone_id: str) -> ApiResponse[NoContent]: ...


class NamespaceCleanupError(ExceptionGroup[Exception]):
    pass


class NamespaceCleaner:
    def __init__(
        self, simulator: _SimulatorReset, inventory: _DroneInventory, drones: _DroneRemoval
    ) -> None:
        self._simulator = simulator
        self._inventory = inventory
        self._drones = drones

    def prepare(self, namespace: Namespace) -> None:
        self._simulator.reset(namespace.name)

    def clean(self, namespace: Namespace) -> None:
        """Reset the simulator, then remove every registered drone of the namespace, however
        it was registered. Every step runs even if an earlier one failed; the failures are
        raised together. pytest reports them as a teardown error next to the test's own
        result, so they never replace its assertion."""
        failures: list[Exception] = []
        # The simulator first, so its drones stop talking before they are removed.
        _attempt(failures, lambda: self._simulator.reset(namespace.name))
        found: list[str] = []
        _attempt(failures, lambda: _extend(found, self._inventory.live_drone_ids(namespace.name)))
        for drone_id in found:
            _attempt(failures, partial(self._remove, drone_id))
        if failures:
            raise NamespaceCleanupError(f"cleanup of namespace {namespace.name} failed", failures)

    def _remove(self, drone_id: str) -> None:
        response = self._drones.remove(drone_id)
        assert response.status_code == HTTPStatus.NO_CONTENT, (
            f"{drone_id} was not removed: {response}"
        )


class Namespaces:
    """Opens namespaces that are always cleaned up."""

    def __init__(self, factory: NamespaceFactory, cleaner: NamespaceCleaner) -> None:
        self._factory = factory
        self._cleaner = cleaner

    @contextmanager
    def owned(self) -> Iterator[Namespace]:
        """A new, empty namespace, emptied again on exit, whatever happened in between."""
        namespace = self._factory.create()
        self._cleaner.prepare(namespace)
        try:
            yield namespace
        finally:
            self._cleaner.clean(namespace)


def _extend(target: list[str], items: Iterable[str]) -> None:
    target.extend(items)


def _attempt(failures: list[Exception], step: Callable[[], None]) -> None:
    try:
        step()
    except Exception as exc:
        failures.append(exc)
