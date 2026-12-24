"""The missions domain over HTTP, part 1 (#28, #305): plan, start and cancel, the transitions
that are refused, the commands of a launch and of an abort, concurrent launches, validation,
idempotency, names and removal. Moved from the integration folder in phase 4 of
docs/architecture/test-architecture.md.

The drones are rows only: nothing answers START_MISSION, so a started mission stays DISPATCHING
(live), and a test that starts one takes a drone of its own. Which role may call what is the
permission matrix's (test_permissions.py). The pushes are heard as a dispatcher's socket hears
them. The function-level race against a removal stays in services/api/tests/integration."""

from __future__ import annotations

import secrets
import threading
import uuid
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from skyhaul_api.config import Config
from skyhaul_fleet_core.models import AuditEntry, Command, Drone, Role
from skyhaul_fleet_core.models import Mission as MissionRow
from sqlalchemy import select

from tests.client.client import SkyhaulApi
from tests.client.domains.missions import MissionsApi
from tests.client.events.listener import EventListener
from tests.client.models import Mission, MissionState, Waypoint
from tests.client.response import ApiResponse

if TYPE_CHECKING:  # the fixtures' types; pytest finds the fixtures by name
    from stack_support import Stack

    from ..conftest import BrokerListener, Published, Skyhaul

pytestmark = pytest.mark.integration

HOME = (32.0, 34.8)
MissionCall = Callable[[MissionsApi, str], ApiResponse[object]]


def waypoint(north_m: float, altitude_m: float = 10.0) -> Waypoint:
    return Waypoint(lat=HOME[0] + north_m / 111_000, lon=HOME[1], altitude_m=altitude_m)


def _add_drone(skyhaul: Skyhaul) -> str:
    """A drone of its own namespace, as a row: no simulator flies it."""
    drone_id = f"m{secrets.token_hex(3)}-d001"
    with skyhaul.database() as db:
        db.add(Drone(id=drone_id, name="Test drone", home_lat=HOME[0], home_lon=HOME[1]))
        db.commit()
    return drone_id


@pytest.fixture
def drone_id(skyhaul: Skyhaul) -> str:
    return _add_drone(skyhaul)


def _command_types(skyhaul: Skyhaul, drone_id: str) -> list[str]:
    """The drone's stored commands, oldest first."""
    with skyhaul.database() as db:
        rows = db.scalars(
            select(Command.type).where(Command.drone_id == drone_id).order_by(Command.created_at)
        )
        return [str(getattr(row, "value", row)) for row in rows]


def _planned_mission(api: SkyhaulApi, drone_id: str, name: str | None = None) -> Mission:
    response = api.missions.create(drone_id, [waypoint(30)], start=False, name=name)
    return response.data.mission


def test_a_planned_mission_can_be_cancelled(
    skyhaul: Skyhaul, dispatcher: SkyhaulApi, drone_id: str
) -> None:
    mission = _planned_mission(dispatcher, drone_id)
    assert mission.state is MissionState.PLANNED

    response = dispatcher.missions.cancel(mission.id)

    assert response.status_code == HTTPStatus.OK
    assert response.data.state is MissionState.CANCELLED
    assert _command_types(skyhaul, drone_id) == []


@pytest.mark.parametrize(
    "call",
    [
        pytest.param(lambda missions, mission_id: missions.start(mission_id), id="start"),
        pytest.param(lambda missions, mission_id: missions.cancel(mission_id), id="cancel"),
    ],
)
def test_a_cancelled_mission_cannot_be_started_or_cancelled(
    skyhaul: Skyhaul, dispatcher: SkyhaulApi, call: MissionCall, drone_id: str
) -> None:
    mission = _planned_mission(dispatcher, drone_id)
    assert dispatcher.missions.cancel(mission.id).status_code == HTTPStatus.OK

    response = call(dispatcher.missions, mission.id)

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.error == "illegal_transition"
    assert _command_types(skyhaul, drone_id) == []


def test_a_mission_is_started_only_once(
    skyhaul: Skyhaul, dispatcher: SkyhaulApi, drone_id: str
) -> None:
    mission = _planned_mission(dispatcher, drone_id)

    started = dispatcher.missions.start(mission.id)
    again = dispatcher.missions.start(mission.id)

    assert started.status_code == HTTPStatus.ACCEPTED
    assert started.data.mission.state is MissionState.DISPATCHING
    assert again.status_code == HTTPStatus.CONFLICT
    assert again.error == "illegal_transition"
    assert _command_types(skyhaul, drone_id) == ["START_MISSION"]


def test_a_launch_of_a_landed_drone_sends_arm_then_start_mission_under_the_mission(
    skyhaul: Skyhaul, dispatcher: SkyhaulApi, broker: BrokerListener, drone_id: str
) -> None:
    skyhaul.set_live_state(drone_id, {"flight_state": "LANDED"})
    broker.listen(drone_id)

    launched = dispatcher.missions.create(drone_id, [waypoint(40), waypoint(60)], start=True)
    fence = dispatcher.drones.send(drone_id, "LAND").data

    assert launched.status_code == HTTPStatus.CREATED
    mission = launched.data.mission
    arm, start = broker.until(fence.id)[:-1]
    assert [arm.routing_key, start.routing_key] == [
        f"drone.{drone_id}.ARM",
        f"drone.{drone_id}.START_MISSION",
    ]
    payload = start.envelope["payload"]
    assert isinstance(payload, dict)
    assert payload["mission_id"] == mission.id
    with skyhaul.database() as db:
        row = db.get(MissionRow, uuid.UUID(mission.id))
        assert row is not None
        stored = db.scalars(select(Command).where(Command.mission_id == row.id)).all()
    # One request, one id: the mission's correlation id is on both commands.
    assert {arm.envelope["correlation_id"], start.envelope["correlation_id"]} == {
        str(row.correlation_id)
    }
    assert {str(c.id) for c in stored} == {arm.envelope["msg_id"], start.envelope["msg_id"]}
    events = dispatcher.missions.events(mission.id).data.items
    assert (events[0].kind, events[0].data.get("state")) == ("created", "DISPATCHING")
    assert [e.data["command_id"] for e in events if e.kind == "command"] == [
        arm.envelope["msg_id"],
        start.envelope["msg_id"],
    ]


ELSEWHERE = waypoint(-30, altitude_m=20)


def _abort_and_read_command(
    skyhaul: Skyhaul,
    dispatcher: SkyhaulApi,
    broker: BrokerListener,
    drone_id: str,
    action: str,
    target: Waypoint | None,
) -> Published:
    """A live mission aborted with ``action``: the abort command as the broker got it, after
    the mission's START_MISSION, under the same correlation id and linked to the mission, which
    is still DISPATCHING (ABORTED comes with the drone's final status, the ingestor's tests)."""
    broker.listen(drone_id)
    launched = dispatcher.missions.create(drone_id, [waypoint(3000, 50)], start=True)
    mission = launched.data.mission

    response = dispatcher.missions.abort(mission.id, action, target=target)
    assert response.status_code == HTTPStatus.ACCEPTED
    fence = dispatcher.drones.send(drone_id, "LAND").data

    start, abort = broker.until(fence.id)[:-1]
    assert abort.routing_key == f"drone.{drone_id}.{action}"
    assert abort.envelope["correlation_id"] == start.envelope["correlation_id"]
    with skyhaul.database() as db:
        sent = db.get(Command, uuid.UUID(str(abort.envelope["msg_id"])))
        assert sent is not None
        assert str(sent.mission_id) == mission.id
    assert dispatcher.missions.get(mission.id).data.state is MissionState.DISPATCHING
    return abort


@pytest.mark.parametrize("action", ["LAND", "RETURN_HOME"])
def test_an_abort_sends_its_command_for_the_mission_which_runs_on_until_the_drone_says(
    skyhaul: Skyhaul, dispatcher: SkyhaulApi, broker: BrokerListener, action: str, drone_id: str
) -> None:
    abort = _abort_and_read_command(skyhaul, dispatcher, broker, drone_id, action, None)

    assert abort.envelope["payload"] == {}


def test_an_abort_with_go_to_sends_the_drone_elsewhere_with_a_goto_that_ends_the_mission(
    skyhaul: Skyhaul, dispatcher: SkyhaulApi, broker: BrokerListener, drone_id: str
) -> None:
    abort = _abort_and_read_command(skyhaul, dispatcher, broker, drone_id, "GOTO", ELSEWHERE)

    # #272: only a mission's abort may send a GOTO that ends the mission.
    assert abort.envelope["payload"] == {**ELSEWHERE.model_dump(), "abort_mission": True}


@pytest.mark.parametrize(
    ("action", "target"),
    [("GOTO", None), ("LAND", ELSEWHERE)],
    ids=["go to without a target", "land with a target"],
)
def test_an_abort_go_to_needs_a_target_and_the_other_actions_refuse_one(
    skyhaul: Skyhaul, dispatcher: SkyhaulApi, action: str, target: Waypoint | None, drone_id: str
) -> None:
    launched = dispatcher.missions.create(drone_id, [waypoint(3000, 50)], start=True)
    mission = launched.data.mission

    response = dispatcher.missions.abort(mission.id, action, target=target)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.error == "validation_failed"
    assert dispatcher.missions.get(mission.id).data.state is MissionState.DISPATCHING
    assert _command_types(skyhaul, drone_id) == ["START_MISSION"]


def test_concurrent_launches_for_one_drone_give_one_201_and_the_rest_409(
    dispatcher: SkyhaulApi, drone_id: str
) -> None:
    barrier = threading.Barrier(5)
    statuses: list[int] = []

    def launch() -> None:
        barrier.wait()
        response = dispatcher.missions.create(drone_id, [waypoint(30)], start=True)
        statuses.append(response.status_code)

    threads = [threading.Thread(target=launch) for _ in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert sorted(statuses) == [
        HTTPStatus.CREATED,
        HTTPStatus.CONFLICT,
        HTTPStatus.CONFLICT,
        HTTPStatus.CONFLICT,
        HTTPStatus.CONFLICT,
    ]


@pytest.mark.parametrize(
    "waypoints",
    [
        pytest.param([waypoint(10)] * 51, id="too many"),
        pytest.param([waypoint(10, altitude_m=500)], id="too high"),
        pytest.param([], id="none"),
    ],
)
def test_bad_or_too_many_waypoints_are_422(
    dispatcher: SkyhaulApi, waypoints: list[Waypoint], drone_id: str
) -> None:
    response = dispatcher.missions.create(drone_id, waypoints, start=False)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.error == "validation_failed"


def test_a_mission_for_an_unknown_drone_is_404(dispatcher: SkyhaulApi) -> None:
    response = dispatcher.missions.create("nobody-d001", [waypoint(10)], start=False)

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.error == "not_found"


def test_an_unknown_mission_is_404(dispatcher: SkyhaulApi) -> None:
    response = dispatcher.missions.get(str(uuid.uuid4()))

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.error == "not_found"


def test_an_idempotency_key_replays_the_mission_and_sends_nothing(
    skyhaul: Skyhaul, dispatcher: SkyhaulApi, drone_id: str
) -> None:
    key = secrets.token_hex(8)

    first = dispatcher.missions.create(drone_id, [waypoint(20)], start=False, idempotency_key=key)
    again = dispatcher.missions.create(drone_id, [waypoint(20)], start=False, idempotency_key=key)

    assert first.status_code == HTTPStatus.CREATED
    assert again.status_code == HTTPStatus.CREATED
    mission = first.data.mission
    assert again.data.mission.id == mission.id
    stored = dispatcher.missions.list(drone_id=drone_id).data.items
    assert [m.id for m in stored] == [mission.id]
    assert _command_types(skyhaul, drone_id) == []


def test_a_missions_name_is_trimmed(dispatcher: SkyhaulApi, drone_id: str) -> None:
    mission = _planned_mission(dispatcher, drone_id, name="  Harbour run  ")

    assert mission.name == "Harbour run"


def test_a_mission_is_renamed_and_cleared_with_one_event_per_change(
    dispatcher: SkyhaulApi, drone_id: str
) -> None:
    mission = _planned_mission(dispatcher, drone_id)

    names = [
        dispatcher.missions.rename(mission.id, "Pier 4").data.name,
        dispatcher.missions.rename(mission.id, "Pier 4").data.name,  # the same name: no event
        dispatcher.missions.rename(mission.id, None).data.name,
    ]

    assert names == ["Pier 4", "Pier 4", None]
    events = dispatcher.missions.events(mission.id).data.items
    renamed = [event.data for event in events if event.kind == "renamed"]
    assert renamed == [{"name": "Pier 4"}, {"name": None}]


@pytest.mark.parametrize(
    "name",
    [
        "   ",
        "",
        "x" * 81,
        "bell\x07",
        "line\nbreak",
        "a\u2028b",
        "a\u200bb",
        "\u2800\u2800",
        " \u2800 ",
    ],
)
def test_a_blank_long_or_control_character_name_is_422_and_nothing_changes(
    dispatcher: SkyhaulApi, name: str, drone_id: str
) -> None:
    mission = _planned_mission(dispatcher, drone_id, name="Keep")

    renamed = dispatcher.missions.rename(mission.id, name)
    created = dispatcher.missions.create(drone_id, [waypoint(30)], start=False, name=name)

    assert renamed.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert renamed.error == "validation_failed"
    assert created.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert created.error == "validation_failed"
    assert dispatcher.missions.get(mission.id).data.name == "Keep"


def test_a_removed_mission_is_not_listed_and_audited_once(
    skyhaul: Skyhaul, dispatcher: SkyhaulApi, drone_id: str
) -> None:
    mission = _planned_mission(dispatcher, drone_id)

    assert dispatcher.missions.remove(mission.id).status_code == HTTPStatus.NO_CONTENT
    assert dispatcher.missions.remove(mission.id).status_code == HTTPStatus.NOT_FOUND

    assert dispatcher.missions.list(drone_id=drone_id).data.items == ()
    with skyhaul.database() as db:
        audited = db.scalars(
            select(AuditEntry.id).where(
                AuditEntry.action == "mission.remove", AuditEntry.target_id == mission.id
            )
        )
        assert len(list(audited)) == 1


@pytest.mark.parametrize(
    "call",
    [
        pytest.param(lambda missions, mission_id: missions.get(mission_id), id="get"),
        pytest.param(lambda missions, mission_id: missions.events(mission_id), id="events"),
        pytest.param(lambda missions, mission_id: missions.rename(mission_id, "x"), id="rename"),
        pytest.param(lambda missions, mission_id: missions.start(mission_id), id="start"),
        pytest.param(lambda missions, mission_id: missions.cancel(mission_id), id="cancel"),
        pytest.param(lambda missions, mission_id: missions.remove(mission_id), id="remove"),
    ],
)
def test_every_call_to_a_removed_mission_is_404(
    dispatcher: SkyhaulApi, call: MissionCall, drone_id: str
) -> None:
    mission = _planned_mission(dispatcher, drone_id)
    assert dispatcher.missions.remove(mission.id).status_code == HTTPStatus.NO_CONTENT

    response = call(dispatcher.missions, mission.id)

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.error == "not_found"


def test_a_finished_mission_can_be_removed(dispatcher: SkyhaulApi, drone_id: str) -> None:
    mission = _planned_mission(dispatcher, drone_id)
    assert dispatcher.missions.cancel(mission.id).status_code == HTTPStatus.OK

    assert dispatcher.missions.remove(mission.id).status_code == HTTPStatus.NO_CONTENT

    assert dispatcher.missions.get(mission.id).status_code == HTTPStatus.NOT_FOUND


def test_a_live_mission_cannot_be_removed_and_stays_live(
    dispatcher: SkyhaulApi, drone_id: str
) -> None:
    """Nothing answers START_MISSION, so the mission stays DISPATCHING (live)."""
    mission = _planned_mission(dispatcher, drone_id)
    assert dispatcher.missions.start(mission.id).status_code == HTTPStatus.ACCEPTED

    response = dispatcher.missions.remove(mission.id)

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.error == "mission_live"
    assert dispatcher.missions.get(mission.id).data.state is MissionState.DISPATCHING


def test_a_delete_racing_a_start_has_one_winner(dispatcher: SkyhaulApi, drone_id: str) -> None:
    mission = _planned_mission(dispatcher, drone_id)
    barrier = threading.Barrier(2)
    results: dict[str, int] = {}

    def remove() -> None:
        barrier.wait()
        results["remove"] = dispatcher.missions.remove(mission.id).status_code

    def start() -> None:
        barrier.wait()
        results["start"] = dispatcher.missions.start(mission.id).status_code

    threads = [threading.Thread(target=remove), threading.Thread(target=start)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)

    # The delete won (the start finds nothing, or loses its transition) or the start won (the
    # delete sees a live mission). Never both: no 204 with a 202.
    assert (results["remove"], results["start"]) in {
        (HTTPStatus.NO_CONTENT, HTTPStatus.NOT_FOUND),
        (HTTPStatus.NO_CONTENT, HTTPStatus.CONFLICT),
        (HTTPStatus.CONFLICT, HTTPStatus.ACCEPTED),
    }


def test_an_idempotency_key_of_a_removed_mission_is_409_key_reused(
    dispatcher: SkyhaulApi, drone_id: str
) -> None:
    key = secrets.token_hex(8)
    first = dispatcher.missions.create(
        drone_id, [waypoint(30)], start=False, idempotency_key=key
    ).data.mission
    assert dispatcher.missions.remove(first.id).status_code == HTTPStatus.NO_CONTENT

    response = dispatcher.missions.create(
        drone_id, [waypoint(30)], start=False, idempotency_key=key
    )

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.error == "idempotency_key_reused"


def _wait_for_earlier_events(listener: EventListener, api: SkyhaulApi, drone_id: str) -> None:
    """Rename a new mission of ``drone_id`` and wait for its ``mission.updated``: every event
    pushed before it has then arrived, or never will (the API pushes in order, and the socket
    delivers in order)."""
    fence = _planned_mission(api, drone_id)
    assert api.missions.rename(fence.id, "Fence").status_code == HTTPStatus.OK
    listener.wait_for(
        "mission.updated", drone_id, lambda data: data["id"] == fence.id, description="the fence"
    )


def _is_mission(mission_id: str) -> Callable[[Mapping[str, object]], bool]:
    return lambda data: data["id"] == mission_id


def test_a_rename_pushes_mission_updated_once_and_the_same_name_pushes_nothing(
    skyhaul: Skyhaul, drone_id: str
) -> None:
    dispatcher = skyhaul.actor(Role.DISPATCHER)
    mission = _planned_mission(dispatcher.api, drone_id)
    listener = skyhaul.listen(dispatcher, drone_id)

    assert dispatcher.api.missions.rename(mission.id, "Pier 4").status_code == HTTPStatus.OK
    assert dispatcher.api.missions.rename(mission.id, "Pier 4").status_code == HTTPStatus.OK
    _wait_for_earlier_events(listener, dispatcher.api, drone_id)

    updated = listener.arrived("mission.updated", drone_id, _is_mission(mission.id))
    assert [event.data["name"] for event in updated] == ["Pier 4"]
    assert listener.arrived("mission.removed", drone_id, _is_mission(mission.id)) == ()


def test_a_removal_pushes_mission_removed_exactly_once(skyhaul: Skyhaul, drone_id: str) -> None:
    dispatcher = skyhaul.actor(Role.DISPATCHER)
    mission = _planned_mission(dispatcher.api, drone_id)
    listener = skyhaul.listen(dispatcher, drone_id)

    assert dispatcher.api.missions.remove(mission.id).status_code == HTTPStatus.NO_CONTENT
    assert dispatcher.api.missions.remove(mission.id).status_code == HTTPStatus.NOT_FOUND
    _wait_for_earlier_events(listener, dispatcher.api, drone_id)

    removed = listener.arrived("mission.removed", drone_id, _is_mission(mission.id))
    assert [event.data for event in removed] == [{"id": mission.id, "drone_id": drone_id}]
    assert listener.arrived("mission.updated", drone_id, _is_mission(mission.id)) == ()


def test_a_start_that_never_reached_the_broker_fails_the_mission_with_a_pushed_alert(
    skyhaul_on: Callable[[Config], AbstractContextManager[Skyhaul]],
    stack: Stack,
    vhost_without_queues: str,
) -> None:
    # The vhost has the command exchange and no queue: the broker returns START_MISSION.
    with skyhaul_on(stack.config(rabbitmq_vhost=vhost_without_queues)) as skyhaul:
        dispatcher = skyhaul.actor(Role.DISPATCHER)
        drone_id = _add_drone(skyhaul)
        listener = skyhaul.listen(dispatcher, drone_id)

        response = dispatcher.api.missions.create(
            drone_id, [waypoint(30)], start=True, name="Pier 9"
        )

        assert response.status_code == HTTPStatus.SERVICE_UNAVAILABLE
        assert response.error == "command_not_sent"
        (mission,) = dispatcher.api.missions.list(drone_id=drone_id).data.items
        assert (mission.state, mission.failure_reason) == (MissionState.FAILED, "command_not_sent")
        (alert,) = dispatcher.api.alerts.list(drone_id=drone_id).data.items
        assert (alert.code, alert.severity, alert.message) == (
            "MISSION_FAILED",
            "WARNING",
            "Mission Pier 9 failed: command_not_sent",
        )
        assert dispatcher.api.alerts.acknowledge(alert.id).status_code == HTTPStatus.OK
        listener.wait_for(
            "alert.updated", drone_id, _is_mission(alert.id), description="the acknowledgement"
        )
        raised = listener.arrived("alert.raised", drone_id)
        assert [event.data["id"] for event in raised] == [alert.id]
