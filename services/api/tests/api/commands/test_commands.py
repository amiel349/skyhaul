"""The commands domain over HTTP (#26): a sent command is stored, audited and put on the
broker; a fly-to's three commands, and the 409 for a drone off the ground; refusals store
nothing; the per-user limit; idempotency; a broker that cannot take a command. Moved from the
integration folder in phase 4 of docs/architecture/test-architecture.md.

No drone and no ingestor run here: what is published is read with the broker listener, and
the drone's answer (ACK, NACK, timeout) is proven by the ingestor's integration tests (the
NACK's reason and detail, every reply's time) and the E2E command outcomes. Which role may send
is the permission matrix's (test_permissions.py)."""

from __future__ import annotations

import secrets
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import TYPE_CHECKING

import pytest
from skyhaul_api.config import Config
from skyhaul_fleet_core.models import AuditEntry, Command, Drone, Role
from sqlalchemy import func, select
from stack_support import Stack

from tests.client.models import CommandStatus, GeoPoint
from tests.client.refusal import refused
from tests.client.transport import ServerError

if TYPE_CHECKING:  # the fixtures' types; pytest finds the fixtures by name
    from ..conftest import BrokerListener, Skyhaul

pytestmark = pytest.mark.integration

GOTO = {"lat": 32.0, "lon": 34.8, "altitude_m": 30}


def _drone(skyhaul: Skyhaul) -> str:
    """A registered drone of its own namespace (no simulator flies it)."""
    drone_id = f"c{secrets.token_hex(3)}-d001"
    with skyhaul.database() as db:
        db.add(Drone(id=drone_id, name="Test drone", home_lat=32.0, home_lon=34.8))
        db.commit()
    return drone_id


def _missing() -> str:
    return f"m{secrets.token_hex(3)}-d001"


def _stored(skyhaul: Skyhaul, drone_id: str) -> list[Command]:
    with skyhaul.database() as db:
        return list(db.scalars(select(Command).where(Command.drone_id == drone_id)))


def test_a_sent_command_is_stored_audited_and_published_under_the_request_id(
    skyhaul: Skyhaul, broker: BrokerListener
) -> None:
    dispatcher = skyhaul.actor(Role.DISPATCHER)
    drone_id = _drone(skyhaul)
    broker.listen(drone_id)

    sent = dispatcher.api.drones.send(drone_id, "ARM")

    assert (sent.drone_id, sent.type, sent.status) == (drone_id, "ARM", CommandStatus.SENT)
    assert sent.correlation_id in skyhaul.log.correlation_ids  # the request's X-Request-ID
    assert sent.requested_by == dispatcher.user.id
    published = broker.next()
    assert published.routing_key == f"drone.{drone_id}.ARM"
    assert (published.envelope["msg_id"], published.envelope["correlation_id"]) == (
        sent.id,
        sent.correlation_id,
    )
    assert published.envelope["drone_id"] == drone_id
    assert sent.id in [c.id for c in dispatcher.api.drones.commands(drone_id)]
    assert dispatcher.api.commands.get(sent.id).status is CommandStatus.SENT
    with skyhaul.database() as db:
        audited = db.execute(
            select(AuditEntry.action, AuditEntry.actor_user_id).where(
                AuditEntry.target_id == sent.id
            )
        ).all()
    assert [(action, str(actor)) for action, actor in audited] == [
        ("command.send", sent.requested_by)
    ]


def test_a_fly_to_out_of_range_is_422_naming_the_field_and_stores_nothing(
    skyhaul: Skyhaul,
) -> None:
    drone_id = _drone(skyhaul)
    with refused(422, "validation_failed") as refusal:
        skyhaul.actor(Role.DISPATCHER).api.drones.fly_to(
            drone_id, GeoPoint(lat=32.0, lon=34.8), altitude_m=500
        )
    assert refusal.value.fields == ("altitude_m",)
    assert _stored(skyhaul, drone_id) == []


def test_a_fly_to_sends_arm_takeoff_and_goto_for_a_landed_drone_under_one_request(
    skyhaul: Skyhaul, broker: BrokerListener
) -> None:
    drone_id = _drone(skyhaul)
    skyhaul.set_live_state(drone_id, {"flight_state": "LANDED"})
    broker.listen(drone_id)
    target = GeoPoint(lat=32.002, lon=34.8)

    commands = skyhaul.actor(Role.DISPATCHER).api.drones.fly_to(drone_id, target, altitude_m=20)

    assert [c.type for c in commands] == ["ARM", "TAKEOFF", "GOTO"]
    assert len({c.correlation_id for c in commands}) == 1
    published = [broker.next() for _ in commands]
    assert [p.envelope["msg_id"] for p in published] == [c.id for c in commands]
    takeoff, goto = (p.envelope["payload"] for p in published[1:])
    assert isinstance(takeoff, dict)
    assert isinstance(goto, dict)
    assert takeoff["altitude_m"] == 20
    assert {**target.model_dump(), "altitude_m": 20}.items() <= goto.items()


@pytest.mark.parametrize("flight_state", ["HOVERING", None], ids=["off the ground", "no state"])
def test_a_fly_to_for_a_drone_that_is_not_landed_is_409_and_stores_nothing(
    skyhaul: Skyhaul, flight_state: str | None
) -> None:
    drone_id = _drone(skyhaul)
    if flight_state is not None:
        skyhaul.set_live_state(drone_id, {"flight_state": flight_state})

    with refused(409, "drone_not_landed"):
        skyhaul.actor(Role.DISPATCHER).api.drones.fly_to(
            drone_id, GeoPoint(lat=32.002, lon=34.8), altitude_m=20
        )

    assert _stored(skyhaul, drone_id) == []


def test_one_fly_to_spends_three_commands_of_the_minute(skyhaul: Skyhaul) -> None:
    """Thirty a minute: ten fly-to calls spend them all, even when each is a 404."""
    drones = skyhaul.actor(Role.DISPATCHER).api.drones
    missing = _missing()
    for _ in range(10):
        with refused(404, "not_found"):
            drones.fly_to(missing, GeoPoint(lat=32.002, lon=34.8), altitude_m=20)
    with refused(429, "rate_limited"):
        drones.send(missing, "ARM")


@pytest.mark.parametrize(
    ("command_type", "payload"),
    [
        pytest.param("SPIN", None, id="unknown type"),
        pytest.param("TAKEOFF", {"altitude_m": 987654}, id="altitude out of range"),
        pytest.param("GOTO", {"lat": 32.0, "lon": 34.8}, id="goto without altitude"),
        pytest.param("START_MISSION", {}, id="start mission"),
        # #272: only a mission's abort ends a mission with a GOTO.
        pytest.param("GOTO", {**GOTO, "abort_mission": True}, id="goto that aborts a mission"),
    ],
)
def test_a_contract_violation_or_start_mission_is_422_and_stores_nothing(
    skyhaul: Skyhaul, command_type: str, payload: dict[str, object] | None
) -> None:
    drone_id = _drone(skyhaul)
    with refused(422, "validation_failed") as refusal:
        skyhaul.actor(Role.DISPATCHER).api.drones.send(drone_id, command_type, payload)
    assert refusal.value.fields
    assert "987654" not in str(refusal.value)
    assert _stored(skyhaul, drone_id) == []


def test_an_unknown_drone_is_404_and_the_31st_command_of_a_minute_is_429_per_user(
    skyhaul: Skyhaul,
) -> None:
    dispatcher = skyhaul.actor(Role.DISPATCHER)
    missing = _missing()
    for _ in range(30):
        with refused(404, "not_found"):
            dispatcher.api.drones.send(missing, "ARM")
    assert _stored(skyhaul, missing) == []

    with refused(429, "rate_limited") as limited:
        dispatcher.api.drones.send(missing, "ARM")
    assert int(limited.value.headers["retry-after"]) > 0
    # Mission launches spend from the same counter, so they cannot bypass the limit.
    with refused(429, "rate_limited"):
        dispatcher.api.missions.create(missing, [], start=True)
    # Per user: another dispatcher is not limited.
    with refused(404, "not_found"):
        skyhaul.actor(Role.DISPATCHER).api.drones.send(missing, "ARM")


def test_the_same_idempotency_key_returns_the_first_command_and_publishes_once(
    skyhaul: Skyhaul, broker: BrokerListener
) -> None:
    drones = skyhaul.actor(Role.DISPATCHER).api.drones
    drone_id = _drone(skyhaul)
    broker.listen(drone_id)
    key = secrets.token_hex(8)

    first = drones.send(drone_id, "ARM", idempotency_key=key)
    again = drones.send(drone_id, "ARM", idempotency_key=key)
    unkeyed = [drones.send(drone_id, "ARM") for _ in range(2)]
    goto_key = secrets.token_hex(8)
    drones.send(drone_id, "GOTO", GOTO, idempotency_key=goto_key)
    with refused(409, "idempotency_key_reused"):
        drones.send(drone_id, "GOTO", {**GOTO, "lat": 32.1}, idempotency_key=goto_key)
    fence = drones.send(drone_id, "LAND")

    assert again.id == first.id
    assert len({c.id for c in unkeyed}) == 2
    published = [p.envelope["msg_id"] for p in broker.until(fence.id)]
    assert len(published) == len(set(published)) == 5  # keyed ARM, two unkeyed, GOTO, fence
    assert first.id in published
    with skyhaul.database() as db:
        keyed = db.scalar(select(func.count()).where(Command.idempotency_key == key))
    assert keyed == 1


@pytest.mark.timeout(120)  # as before the move: a broker that never answers takes a while
@pytest.mark.parametrize("broker_fault", ["no queue for the command", "unreachable"])
def test_a_broker_that_cannot_take_the_command_is_503_and_the_command_failed(
    skyhaul_on: Callable[[Config], AbstractContextManager[Skyhaul]],
    stack: Stack,
    vhost_without_queues: str,
    broker_fault: str,
) -> None:
    config = (
        stack.config(rabbitmq_vhost=vhost_without_queues)
        if broker_fault == "no queue for the command"
        else stack.config(rabbitmq_port=1)
    )
    with skyhaul_on(config) as skyhaul:
        drone_id = _drone(skyhaul)
        # The one 5xx a test expects: ``refused`` never accepts one, so the error is read here.
        with pytest.raises(ServerError) as failed:
            skyhaul.actor(Role.DISPATCHER).api.drones.send(drone_id, "ARM")
        assert (failed.value.status, failed.value.code) == (503, "command_not_sent")
        assert [c.status.value for c in _stored(skyhaul, drone_id)] == ["FAILED"]
