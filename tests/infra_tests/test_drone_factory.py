from __future__ import annotations

from unittest.mock import Mock

import pytest

from tests.infra.api.models import Drone, DroneState, GeoPoint
from tests.infra.drones.factory import DroneFactory
from tests.infra.namespace import Namespace, demo_center
from tests.infra.waiting import Waiter, WaitTimeout


def _drone(drone_id: str, flight_state: str | None) -> Drone:
    state = None if flight_state is None else DroneState(flight_state=flight_state, armed=False)
    return Drone(id=drone_id, name="n", home=GeoPoint(lat=1, lon=2), state=state)


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def pause(self, seconds: float) -> None:
        self.now += seconds


def _factory(api: Mock, clock: FakeClock) -> DroneFactory:
    simulator = Mock()
    simulator.spawn.return_value = "e1-d001"
    waiter = Waiter(timeout=1, redact=str, clock=clock, pause=clock.pause)
    return DroneFactory(Namespace("e1"), api, Mock(), simulator, waiter, launch_timeout=30)


def test_register_uses_the_factorys_namespace() -> None:
    api = Mock()

    _factory(api, FakeClock()).register(name="Courier")

    api.register.assert_called_once_with("e1-d901", "Courier", demo_center())


def test_launch_returns_the_drone_only_once_it_is_live() -> None:
    api = Mock()
    api.get.side_effect = [_drone("e1-d001", None), _drone("e1-d001", "LANDED")]

    drone = _factory(api, FakeClock()).launch()

    assert drone.state is not None
    assert api.register.call_args.args[0] == "e1-d001"
    assert api.get.call_count == 2


@pytest.mark.parametrize(("override", "waited"), [(None, 30.0), (5.0, 5.0)])
def test_launch_waits_for_the_slow_operation_timeout_unless_told_otherwise(
    override: float | None, waited: float
) -> None:
    api, clock = Mock(), FakeClock()
    api.get.return_value = _drone("e1-d001", None)

    with pytest.raises(WaitTimeout, match=r"first telemetry of e1-d001"):
        _factory(api, clock).launch(timeout=override)

    assert clock.now == pytest.approx(waited)


def _live_factory(*spawned: str) -> tuple[DroneFactory, Mock]:
    """A factory whose simulator spawns ``spawned`` in turn; every drone is live at once."""
    api = Mock()
    api.get.side_effect = lambda drone_id: _drone(drone_id, "LANDED")
    simulator = Mock()
    simulator.spawn.side_effect = list(spawned)
    waiter = Waiter(timeout=1, redact=str)
    factory = DroneFactory(Namespace("e1"), api, Mock(), simulator, waiter, launch_timeout=30)
    return factory, api


def test_a_reserve_registers_all_its_drones_before_it_waits_for_any() -> None:
    factory, api = _live_factory("e1-d001", "e1-d002")

    factory.reserve(2)

    assert [c[0] for c in api.method_calls] == ["register", "register", "get", "get"]


def test_a_reserve_gives_each_drone_once_and_then_launches_a_new_one() -> None:
    factory, _ = _live_factory("e1-d001", "e1-d002", "e1-d003")
    reserve = factory.reserve(2)

    taken = [reserve.take().id for _ in range(3)]

    assert taken == ["e1-d001", "e1-d002", "e1-d003"]
