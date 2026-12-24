"""Namespaces, their cleanup and the read-only database session, with fakes."""

from __future__ import annotations

import re
from http import HTTPStatus
from typing import Any

import psycopg
import pytest

from tests.client.redaction import Secret
from tests.client.response import ApiResponse, NoContent
from tests.infra.db.postgres_db import read_only_connector
from tests.infra.namespace import (
    NAMESPACE_RE,
    Namespace,
    NamespaceCleaner,
    NamespaceCleanupError,
    NamespaceFactory,
)


def test_namespaces_are_unique_across_workers_attempts_and_runs() -> None:
    factories = [
        NamespaceFactory(tag, worker)
        for tag in ("0a1b2c", "ffffff")
        for worker in ("gw0", "gw1", "gw11")
    ]

    names = [factory.create().name for factory in factories for _ in range(1500)]

    assert len(set(names)) == len(names)
    assert all(NAMESPACE_RE.fullmatch(name) for name in names)
    assert not any(name.startswith("sb") for name in names)


def test_without_xdist_the_worker_is_number_zero() -> None:
    assert re.fullmatch("e0a1b2cw0n1", NamespaceFactory("0a1b2c", "master").create().name)


@pytest.mark.parametrize("name", ["sbabc", "has-dash", "UPPER", "", "x" * 17])
def test_a_reserved_or_malformed_namespace_is_refused(name: str) -> None:
    with pytest.raises(ValueError, match="not a usable test namespace"):
        Namespace(name)


def test_drone_ids_of_a_namespace_stay_clear_of_the_simulators() -> None:
    namespace = Namespace("e1")

    assert [namespace.drone_spec().id for _ in range(2)] == ["e1-d901", "e1-d902"]


class FakeStack:
    """The simulator, the drone inventory and the drone API; ``broken`` steps raise."""

    def __init__(self, *broken: str) -> None:
        self.broken = broken
        self.calls: list[str] = []
        self.refused: set[str] = set()

    def reset(self, namespace: str) -> None:
        self._call(f"reset {namespace}")

    def live_drone_ids(self, namespace: str) -> tuple[str, ...]:
        self._call(f"list {namespace}")
        return (f"{namespace}-d001", f"{namespace}-d002")

    def remove(self, drone_id: str) -> ApiResponse[NoContent]:
        self._call(f"remove {drone_id}")
        return ApiResponse(
            HTTPStatus.NOT_FOUND if drone_id in self.refused else HTTPStatus.NO_CONTENT, {}
        )

    def _call(self, call: str) -> None:
        self.calls.append(call)
        if call in self.broken:
            raise RuntimeError(call)


def test_cleanup_silences_the_simulator_then_removes_every_drone() -> None:
    stack = FakeStack()

    NamespaceCleaner(stack, stack, stack).clean(Namespace("e1"))

    assert stack.calls == ["reset e1", "list e1", "remove e1-d001", "remove e1-d002"]


def test_a_failed_cleanup_step_does_not_stop_the_others_and_all_are_reported() -> None:
    stack = FakeStack("reset e1", "remove e1-d001")

    with pytest.raises(NamespaceCleanupError, match="cleanup of namespace e1") as raised:
        NamespaceCleaner(stack, stack, stack).clean(Namespace("e1"))

    assert stack.calls[-1] == "remove e1-d002"
    assert [str(e) for e in raised.value.exceptions] == ["reset e1", "remove e1-d001"]


def test_a_drone_the_api_refuses_to_remove_fails_the_cleanup() -> None:
    stack = FakeStack()
    stack.refused = {"e1-d001"}

    with pytest.raises(NamespaceCleanupError) as raised:
        NamespaceCleaner(stack, stack, stack).clean(Namespace("e1"))

    (failure,) = raised.value.exceptions
    assert "e1-d001 was not removed" in str(failure)
    assert stack.calls[-1] == "remove e1-d002"


def test_the_database_session_is_opened_read_only(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}
    monkeypatch.setattr(psycopg, "connect", lambda _url, **options: seen.update(options))

    read_only_connector(Secret("postgresql://x"), 10)()

    assert "-c default_transaction_read_only=on" in seen["options"]
    assert "-c statement_timeout=10000" in seen["options"]
    assert (seen["autocommit"], seen["connect_timeout"]) == (True, 10)
