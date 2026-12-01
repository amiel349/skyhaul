"""The staff workspace of a test: its namespace and drones exist only once something asks for
them, so a test that never does (a visitor's) resets and cleans nothing."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from unittest.mock import Mock

import pytest

from tests.infra.api.models import GeoPoint
from tests.infra.drones.factory import DroneFactory
from tests.infra.namespace import Namespace, Namespaces
from tests.infra.sim.control import SimulatorControl
from tests.infra.workspace import StaffWorkspace


class Journal:
    def __init__(self) -> None:
        self.lines: list[str] = []

    @contextmanager
    def owned(self) -> Iterator[Namespace]:
        self.lines.append("open namespace")
        try:
            yield Namespace("e1")
        finally:
            self.lines.append("clean namespace")

    @contextmanager
    def drones_for(self, namespace: Namespace) -> Iterator[DroneFactory]:
        self.lines.append(f"open drones of {namespace.name}")
        try:
            yield Mock(spec=DroneFactory)
        finally:
            self.lines.append("close drones")


@pytest.fixture
def journal() -> Journal:
    return Journal()


@pytest.fixture
def simulator() -> Mock:
    return Mock(spec=SimulatorControl)


@pytest.fixture
def workspace(journal: Journal, simulator: Mock) -> StaffWorkspace:
    namespaces = Mock(spec=Namespaces)
    namespaces.owned.side_effect = journal.owned
    return StaffWorkspace(namespaces, journal.drones_for, simulator)


def test_a_test_that_never_asks_for_drones_resets_and_cleans_no_namespace(
    workspace: StaffWorkspace, journal: Journal, simulator: Mock
) -> None:
    workspace.close()

    assert not workspace.is_open
    assert journal.lines == []
    assert simulator.mock_calls == []


def test_the_first_use_opens_one_namespace_with_its_drones_and_every_use_shares_it(
    workspace: StaffWorkspace, journal: Journal
) -> None:
    drones = workspace.drones
    assert workspace.drones is drones
    assert workspace.sim is workspace.sim

    assert workspace.is_open
    assert journal.lines == ["open namespace", "open drones of e1"]


def test_the_simulator_handle_is_limited_to_the_namespace_that_was_opened(
    workspace: StaffWorkspace, simulator: Mock
) -> None:
    workspace.sim.spawn(GeoPoint(lat=1, lon=2))

    simulator.spawn.assert_called_once_with("e1", GeoPoint(lat=1, lon=2))


def test_closing_switches_the_drones_off_before_the_namespace_is_cleaned(
    workspace: StaffWorkspace, journal: Journal
) -> None:
    _ = workspace.drones

    workspace.close()

    assert journal.lines[-2:] == ["close drones", "clean namespace"]
