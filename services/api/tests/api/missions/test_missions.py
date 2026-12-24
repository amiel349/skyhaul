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
from typing import TYPE_CHECKING

import pytest
from skyhaul_api.config import Config
from skyhaul_fleet_core.models import AuditEntry, Command, Drone, Role
from skyhaul_fleet_core.models import Mission as MissionRow
from sqlalchemy import select

from tests.client import routes
from tests.client.actor import Actor
from tests.client.events.listener import EventListener
from tests.client.models import Mission, MissionState, Waypoint
from tests.client.refusal import refused
from tests.client.route import Route
from tests.client.transport import ServerError

if TYPE_CHECKING:  # the fixtures' types; pytest finds the fixtures by name
    from stack_support import Stack

    from ..conftest import BrokerListener, Published, Skyhaul

pytestmark = pytest.mark.integration

HOME = (32.0, 34.8)


def waypoint(north_m: float, altitude_m: float = 10.0) -> Waypoint:
    return Waypoint(lat=HOME[0] + north_m / 111_000, lon=HOME[1], altitude_m=altitude_m)


def _drone(skyhaul: Skyhaul) -> str:
    """A drone of its own namespace, as a row: no simulator flies it."""
    drone_id = f"m{secrets.token_hex(3)}-d001"
    with skyhaul.database() as db:
        db.add(Drone(id=drone_id, name="Test drone", home_lat=HOME[0], home_lon=HOME[1]))
        db.commit()
    return drone_id


def _command_types(skyhaul: Skyhaul, drone_id: str) -> list[str]:
    """The drone's stored commands, oldest first."""
    with skyhaul.database() as db:
        rows = db.scalars(
            select(Command.type).where(Command.drone_id == drone_id).order_by(Command.created_at)
        )
        return [str(getattr(row, "value", row)) for row in rows]


def _plan(actor: Actor, drone_id: str, name: str | None = None) -> Mission:
    return actor.api.missions.create(drone_id, [waypoint(30)], start=False, name=name)


def test_plan_start_and_cancel_and_the_refused_moves_are_409_with_no_command(
    skyhaul: Skyhaul,
) -> None:
    dispatcher = skyhaul.actor(Role.DISPATCHER)
    missions = dispatcher.api.missions
    drone_id = _drone(skyhaul)

    planned = _plan(dispatcher, drone_id)
    assert planned.state is MissionState.PLANNED
    assert missions.cancel(planned.id).state is MissionState.CANCELLED
    for move in (missions.start, missions.cancel):
        with refused(409, "illegal_transition"):
            move(planned.id)
    assert _command_types(skyhaul, drone_id) == []

    second = _plan(dispatcher, drone_id)
    assert missions.start(second.id).state is MissionState.DISPATCHING
    sent = _command_types(skyhaul, drone_id)
    assert sent[-1] == "START_MISSION"
    with refused(409, "illegal_transition"):
        missions.start(second.id)
    assert _command_types(skyhaul, drone_id) == sent


def test_a_launch_of_a_landed_drone_sends_arm_then_start_mission_under_the_mission(
    skyhaul: Skyhaul, broker: BrokerListener
) -> None:
    dispatcher = skyhaul.actor(Role.DISPATCHER)
    drone_id = _drone(skyhaul)
    skyhaul.set_live_state(drone_id, {"flight_state": "LANDED"})
    broker.listen(drone_id)

    mission = dispatcher.api.missions.create(drone_id, [waypoint(40), waypoint(60)], start=True)
    fence = dispatcher.api.drones.send(drone_id, "LAND").data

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
    events = dispatcher.api.missions.events(mission.id)
    assert (events[0].kind, events[0].data.get("state")) == ("created", "DISPATCHING")
    assert [e.data["command_id"] for e in events if e.kind == "command"] == [
        arm.envelope["msg_id"],
        start.envelope["msg_id"],
    ]


ELSEWHERE = waypoint(-30, altitude_m=20)


def _abort(
    skyhaul: Skyhaul, broker: BrokerListener, action: str, target: Waypoint | None
) -> Published:
    """A live mission aborted with ``action``: the abort command as the broker got it, after
    the mission's START_MISSION, under the same correlation id and linked to the mission, which
    is still DISPATCHING (ABORTED comes with the drone's final status, the ingestor's tests)."""
    dispatcher = skyhaul.actor(Role.DISPATCHER)
    drone_id = _drone(skyhaul)
    broker.listen(drone_id)
    mission = dispatcher.api.missions.create(drone_id, [waypoint(3000, 50)], start=True)

    dispatcher.api.missions.abort(mission.id, action, target=target)
    fence = dispatcher.api.drones.send(drone_id, "LAND").data

    start, abort = broker.until(fence.id)[:-1]
    assert abort.routing_key == f"drone.{drone_id}.{action}"
    assert abort.envelope["correlation_id"] == start.envelope["correlation_id"]
    with skyhaul.database() as db:
        sent = db.get(Command, uuid.UUID(str(abort.envelope["msg_id"])))
        assert sent is not None
        assert str(sent.mission_id) == mission.id
    assert dispatcher.api.missions.get(mission.id).state is MissionState.DISPATCHING
    return abort


@pytest.mark.parametrize("action", ["LAND", "RETURN_HOME"])
def test_an_abort_sends_its_command_for_the_mission_which_runs_on_until_the_drone_says(
    skyhaul: Skyhaul, broker: BrokerListener, action: str
) -> None:
    abort = _abort(skyhaul, broker, action, None)

    assert abort.envelope["payload"] == {}


def test_an_abort_with_go_to_sends_the_drone_elsewhere_with_a_goto_that_ends_the_mission(
    skyhaul: Skyhaul, broker: BrokerListener
) -> None:
    abort = _abort(skyhaul, broker, "GOTO", ELSEWHERE)

    # #272: only a mission's abort may send a GOTO that ends the mission.
    assert abort.envelope["payload"] == {**ELSEWHERE.model_dump(), "abort_mission": True}


@pytest.mark.parametrize(
    ("action", "target"),
    [("GOTO", None), ("LAND", ELSEWHERE)],
    ids=["go to without a target", "land with a target"],
)
def test_an_abort_go_to_needs_a_target_and_the_other_actions_refuse_one(
    skyhaul: Skyhaul, action: str, target: Waypoint | None
) -> None:
    missions = skyhaul.actor(Role.DISPATCHER).api.missions
    drone_id = _drone(skyhaul)
    mission = missions.create(drone_id, [waypoint(3000, 50)], start=True)

    with refused(422, "validation_failed"):
        missions.abort(mission.id, action, target=target)

    assert missions.get(mission.id).state is MissionState.DISPATCHING
    assert _command_types(skyhaul, drone_id) == ["START_MISSION"]


def test_concurrent_launches_for_one_drone_give_one_201_and_the_rest_409(
    skyhaul: Skyhaul,
) -> None:
    dispatcher = skyhaul.actor(Role.DISPATCHER)
    body = {"drone_id": _drone(skyhaul), "waypoints": [waypoint(30).model_dump()], "start": True}
    barrier = threading.Barrier(5)
    statuses: list[int] = []

    def launch() -> None:
        barrier.wait()
        statuses.append(dispatcher.api.call(routes.CREATE_MISSION, body=body).status)

    threads = [threading.Thread(target=launch) for _ in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert sorted(statuses) == [201, 409, 409, 409, 409]


@pytest.mark.parametrize(
    "waypoints",
    [
        pytest.param([waypoint(10)] * 51, id="too many"),
        pytest.param([waypoint(10, altitude_m=500)], id="too high"),
        pytest.param([], id="none"),
    ],
)
def test_bad_or_too_many_waypoints_are_422(skyhaul: Skyhaul, waypoints: list[Waypoint]) -> None:
    drone_id = _drone(skyhaul)
    with refused(422, "validation_failed"):
        skyhaul.actor(Role.DISPATCHER).api.missions.create(drone_id, waypoints, start=False)


def test_an_unknown_drone_or_mission_is_404(skyhaul: Skyhaul) -> None:
    missions = skyhaul.actor(Role.DISPATCHER).api.missions
    with refused(404, "not_found"):
        missions.create("nobody-d001", [waypoint(10)], start=False)
    with refused(404, "not_found"):
        missions.get(str(uuid.uuid4()))


def test_an_idempotency_key_replays_the_mission_and_sends_nothing(skyhaul: Skyhaul) -> None:
    missions = skyhaul.actor(Role.DISPATCHER).api.missions
    drone_id = _drone(skyhaul)
    key = secrets.token_hex(8)

    first = missions.create(drone_id, [waypoint(20)], start=False, idempotency_key=key)
    again = missions.create(drone_id, [waypoint(20)], start=False, idempotency_key=key)

    assert again.id == first.id
    assert [m.id for m in missions.list(drone_id=drone_id)] == [first.id]
    assert _command_types(skyhaul, drone_id) == []


def test_a_mission_is_named_trimmed_renamed_and_cleared_with_one_event_per_change(
    skyhaul: Skyhaul,
) -> None:
    dispatcher = skyhaul.actor(Role.DISPATCHER)
    missions = dispatcher.api.missions
    mission = _plan(dispatcher, _drone(skyhaul), name="  Harbour run  ")
    assert mission.name == "Harbour run"

    assert missions.rename(mission.id, "Pier 4").name == "Pier 4"
    assert missions.rename(mission.id, "Pier 4").name == "Pier 4"  # the same name: no event
    assert missions.rename(mission.id, None).name is None

    renamed = [e.data for e in missions.events(mission.id) if e.kind == "renamed"]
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
    skyhaul: Skyhaul, name: str
) -> None:
    dispatcher = skyhaul.actor(Role.DISPATCHER)
    drone_id = _drone(skyhaul)
    mission = _plan(dispatcher, drone_id, name="Keep")

    with refused(422, "validation_failed"):
        dispatcher.api.missions.rename(mission.id, name)
    with refused(422, "validation_failed"):
        _plan(dispatcher, drone_id, name=name)

    assert dispatcher.api.missions.get(mission.id).name == "Keep"


def test_a_removed_mission_is_gone_from_every_read_and_write_and_a_second_delete_is_404(
    skyhaul: Skyhaul,
) -> None:
    dispatcher = skyhaul.actor(Role.DISPATCHER)
    missions = dispatcher.api.missions
    drone_id = _drone(skyhaul)
    mission = _plan(dispatcher, drone_id)

    missions.remove(mission.id, missing_ok=False)

    calls: list[Callable[[], object]] = [
        lambda: missions.get(mission.id),
        lambda: missions.events(mission.id),
        lambda: missions.rename(mission.id, "x"),
        lambda: missions.start(mission.id),
        lambda: missions.cancel(mission.id),
        lambda: missions.remove(mission.id, missing_ok=False),
    ]
    for call in calls:
        with refused(404, "not_found"):
            call()
    assert mission.id not in [m.id for m in missions.list(drone_id=drone_id)]
    with skyhaul.database() as db:
        audited = db.scalars(
            select(AuditEntry.id).where(
                AuditEntry.action == "mission.remove", AuditEntry.target_id == mission.id
            )
        )
        assert len(list(audited)) == 1


def test_a_finished_mission_can_be_removed(skyhaul: Skyhaul) -> None:
    dispatcher = skyhaul.actor(Role.DISPATCHER)
    mission = _plan(dispatcher, _drone(skyhaul))
    dispatcher.api.missions.cancel(mission.id)

    dispatcher.api.missions.remove(mission.id, missing_ok=False)

    with refused(404, "not_found"):
        dispatcher.api.missions.get(mission.id)


def test_a_live_mission_cannot_be_removed_and_stays_live(skyhaul: Skyhaul) -> None:
    """Nothing answers START_MISSION, so the mission stays DISPATCHING (live)."""
    dispatcher = skyhaul.actor(Role.DISPATCHER)
    mission = _plan(dispatcher, _drone(skyhaul))
    dispatcher.api.missions.start(mission.id)

    with refused(409, "mission_live"):
        dispatcher.api.missions.remove(mission.id, missing_ok=False)

    assert dispatcher.api.missions.get(mission.id).state is MissionState.DISPATCHING


def test_a_delete_racing_a_start_has_one_winner(skyhaul: Skyhaul) -> None:
    dispatcher = skyhaul.actor(Role.DISPATCHER)
    mission = _plan(dispatcher, _drone(skyhaul))
    barrier = threading.Barrier(2)
    results: dict[str, int] = {}

    def run(name: str, route: Route) -> None:
        barrier.wait()
        results[name] = dispatcher.api.call(route, mission_id=mission.id).status

    threads = [
        threading.Thread(target=run, args=("remove", routes.REMOVE_MISSION)),
        threading.Thread(target=run, args=("start", routes.START_MISSION)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)

    # The delete won (the start finds nothing, or loses its transition) or the start won (the
    # delete sees a live mission). Never both: no 204 with a 202.
    assert (results["remove"], results["start"]) in {(204, 404), (204, 409), (409, 202)}


def test_an_idempotency_key_of_a_removed_mission_is_409_key_reused(skyhaul: Skyhaul) -> None:
    missions = skyhaul.actor(Role.DISPATCHER).api.missions
    drone_id = _drone(skyhaul)
    key = secrets.token_hex(8)
    first = missions.create(drone_id, [waypoint(30)], start=False, idempotency_key=key)
    missions.remove(first.id, missing_ok=False)

    with refused(409, "idempotency_key_reused"):
        missions.create(drone_id, [waypoint(30)], start=False, idempotency_key=key)


def _fence(listener: EventListener, actor: Actor, drone_id: str) -> None:
    """Rename a new mission of ``drone_id`` and wait for its ``mission.updated``: every event
    pushed before it has then arrived, or never will (the API pushes in order, and the socket
    delivers in order)."""
    fence = _plan(actor, drone_id)
    actor.api.missions.rename(fence.id, "Fence")
    listener.wait_for(
        "mission.updated", drone_id, lambda data: data["id"] == fence.id, description="the fence"
    )


def _about(mission_id: str) -> Callable[[Mapping[str, object]], bool]:
    return lambda data: data["id"] == mission_id


def test_a_rename_pushes_mission_updated_once_and_the_same_name_pushes_nothing(
    skyhaul: Skyhaul,
) -> None:
    dispatcher = skyhaul.actor(Role.DISPATCHER)
    drone_id = _drone(skyhaul)
    mission = _plan(dispatcher, drone_id)
    listener = skyhaul.listen(dispatcher, drone_id)

    dispatcher.api.missions.rename(mission.id, "Pier 4")
    dispatcher.api.missions.rename(mission.id, "Pier 4")
    _fence(listener, dispatcher, drone_id)

    updated = listener.arrived("mission.updated", drone_id, _about(mission.id))
    assert [event.data["name"] for event in updated] == ["Pier 4"]
    assert listener.arrived("mission.removed", drone_id, _about(mission.id)) == ()


def test_a_removal_pushes_mission_removed_exactly_once(skyhaul: Skyhaul) -> None:
    dispatcher = skyhaul.actor(Role.DISPATCHER)
    drone_id = _drone(skyhaul)
    mission = _plan(dispatcher, drone_id)
    listener = skyhaul.listen(dispatcher, drone_id)

    dispatcher.api.missions.remove(mission.id)
    dispatcher.api.missions.remove(mission.id)
    _fence(listener, dispatcher, drone_id)

    removed = listener.arrived("mission.removed", drone_id, _about(mission.id))
    assert [event.data for event in removed] == [{"id": mission.id, "drone_id": drone_id}]
    assert listener.arrived("mission.updated", drone_id, _about(mission.id)) == ()


def test_a_start_that_never_reached_the_broker_fails_the_mission_with_a_pushed_alert(
    skyhaul_on: Callable[[Config], AbstractContextManager[Skyhaul]],
    stack: Stack,
    vhost_without_queues: str,
) -> None:
    # The vhost has the command exchange and no queue: the broker returns START_MISSION.
    with skyhaul_on(stack.config(rabbitmq_vhost=vhost_without_queues)) as skyhaul:
        dispatcher = skyhaul.actor(Role.DISPATCHER)
        drone_id = _drone(skyhaul)
        listener = skyhaul.listen(dispatcher, drone_id)

        # The one 5xx a test expects: ``refused`` never accepts one, so the error is read here.
        with pytest.raises(ServerError) as failed:
            dispatcher.api.missions.create(drone_id, [waypoint(30)], start=True, name="Pier 9")

        assert (failed.value.status, failed.value.code) == (503, "command_not_sent")
        (mission,) = dispatcher.api.missions.list(drone_id=drone_id)
        assert (mission.state, mission.failure_reason) == (MissionState.FAILED, "command_not_sent")
        (alert,) = dispatcher.api.alerts.list(drone_id=drone_id)
        assert (alert.code, alert.severity, alert.message) == (
            "MISSION_FAILED",
            "WARNING",
            "Mission Pier 9 failed: command_not_sent",
        )
        dispatcher.api.alerts.acknowledge(alert.id)
        listener.wait_for(
            "alert.updated", drone_id, _about(alert.id), description="the acknowledgement"
        )
        raised = listener.arrived("alert.raised", drone_id)
        assert [event.data["id"] for event in raised] == [alert.id]
