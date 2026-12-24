from __future__ import annotations

from http import HTTPStatus
from unittest.mock import Mock

import pytest

from tests.client.models import Alert, AlertPage, Drone, DroneState, GeoPoint
from tests.client.response import ApiResponse
from tests.infra.drones.factory import DroneFactory
from tests.infra.namespace import Namespace, demo_center
from tests.infra.waiting import Waiter, WaitTimeout


def _drone(drone_id: str, flight_state: str | None) -> Drone:
    state = None
    if flight_state is not None:
        state = DroneState(flight_state=flight_state, armed=False, est_remaining_s=None)
    return Drone(id=drone_id, name="n", home=GeoPoint(lat=1, lon=2), state=state)


def _answer(drone: Drone) -> ApiResponse[Drone]:
    return ApiResponse(HTTPStatus.OK, {}, _data=drone)


def _drones_api() -> Mock:
    """A drones API that registers whatever it is given."""
    api = Mock()
    api.register.side_effect = lambda drone_id, *_: _answer(_drone(drone_id, None))
    return api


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
    return DroneFactory(
        Namespace("e1"), api, Mock(), simulator, waiter, fakes=Mock(), launch_timeout=30
    )


def test_register_uses_the_factorys_namespace() -> None:
    api = Mock()

    _factory(api, FakeClock()).register(name="Courier")

    api.register.assert_called_once_with("e1-d901", "Courier", demo_center())


def test_launch_returns_the_drone_only_once_it_is_live() -> None:
    api = _drones_api()
    api.get.side_effect = [_answer(_drone("e1-d001", s)) for s in (None, "LANDED")]

    drone = _factory(api, FakeClock()).launch()

    assert drone.state is not None
    assert api.register.call_args.args[0] == "e1-d001"
    assert api.get.call_count == 2


@pytest.mark.parametrize(("override", "waited"), [(None, 30.0), (5.0, 5.0)])
def test_launch_waits_for_the_slow_operation_timeout_unless_told_otherwise(
    override: float | None, waited: float
) -> None:
    api, clock = _drones_api(), FakeClock()
    api.get.return_value = _answer(_drone("e1-d001", None))

    with pytest.raises(WaitTimeout, match=r"first telemetry of e1-d001"):
        _factory(api, clock).launch(timeout=override)

    assert clock.now == pytest.approx(waited)


def _live_factory(*spawned: str) -> tuple[DroneFactory, Mock]:
    """A factory whose simulator spawns ``spawned`` in turn; every drone is live at once."""
    api = _drones_api()
    api.get.side_effect = lambda drone_id: _answer(_drone(drone_id, "LANDED"))
    simulator = Mock()
    simulator.spawn.side_effect = list(spawned)
    waiter = Waiter(timeout=1, redact=str)
    factory = DroneFactory(
        Namespace("e1"), api, Mock(), simulator, waiter, fakes=Mock(), launch_timeout=30
    )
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


def _fake_factory(api: Mock, alerts: Mock, fakes: Mock) -> DroneFactory:
    clock = FakeClock()
    waiter = Waiter(timeout=1, redact=str, clock=clock, pause=clock.pause)
    return DroneFactory(
        Namespace("e1"), api, alerts, Mock(), waiter, fakes=fakes, launch_timeout=30
    )


def test_a_fake_drone_is_registered_before_it_talks_and_returned_once_the_api_shows_it() -> None:
    api, fakes = Mock(), Mock()
    order: list[str] = []

    def recorded(step: str, result: object) -> object:
        order.append(step)
        return result

    api.register.side_effect = lambda *_: recorded("register", _answer(_drone("e1-d901", None)))
    fakes.power_on.side_effect = lambda *_: recorded("power on", Mock(id="e1-d901"))
    not_yet = _drone("e1-d901", "LANDED")  # landed, but the battery has not arrived
    state = DroneState(flight_state="LANDED", armed=False, battery_pct=40, est_remaining_s=None)
    live = not_yet.model_copy(update={"state": state})
    api.get.side_effect = [_answer(not_yet), _answer(live)]

    _fake_factory(api, Mock(), fakes).fake(battery_pct=40)

    # Telemetry of an unregistered drone would be dropped, and remembered for a while.
    assert order == ["register", "power on"]
    assert api.get.call_count == 2


def test_raising_an_alert_returns_the_new_one_not_an_earlier_one_of_the_same_code() -> None:
    def alert(alert_id: str) -> Alert:
        return Alert(
            id=alert_id,
            drone_id="e1-d901",
            code="LOW_BATTERY",
            severity="WARNING",
            message="Battery low",
            value=None,
            source="DRONE",
            acknowledged_by=None,
            acknowledged_at=None,
            cleared_at=None,
        )

    alerts, drone = Mock(), Mock(id="e1-d901")
    pages = [(alert("old"),), (alert("old"),), (alert("new"), alert("old"))]
    alerts.list.side_effect = [Mock(data=AlertPage(items=page, next_cursor=None)) for page in pages]

    raised = _fake_factory(Mock(), alerts, Mock()).raise_alert(drone, "LOW_BATTERY")

    drone.raise_alert.assert_called_once_with("LOW_BATTERY")
    assert raised.id == "new"


def test_a_wait_for_a_flight_gets_the_slow_operation_timeout() -> None:
    clock = FakeClock()

    with pytest.raises(WaitTimeout, match="the marker to move"):
        _factory(Mock(), clock).wait_for_flight(lambda: 0, bool, description="the marker to move")

    assert clock.now == pytest.approx(30)
