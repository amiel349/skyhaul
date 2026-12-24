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
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from skyhaul_api.config import Config
from skyhaul_fleet_core.models import AuditEntry, Command, Drone, Role
from sqlalchemy import select
from stack_support import Stack

from tests.client.client import SkyhaulApi
from tests.client.models import CommandStatus, GeoPoint

if TYPE_CHECKING:  # the fixtures' types; pytest finds the fixtures by name
    from ..conftest import BrokerListener, Skyhaul

pytestmark = pytest.mark.integration

NEARBY = GeoPoint(lat=32.002, lon=34.8)
GOTO = {"lat": 32.0, "lon": 34.8, "altitude_m": 30}


def _add_drone(skyhaul: Skyhaul) -> str:
    """A registered drone of its own namespace (no simulator flies it)."""
    drone_id = f"c{secrets.token_hex(3)}-d001"
    with skyhaul.database() as db:
        db.add(Drone(id=drone_id, name="Test drone", home_lat=32.0, home_lon=34.8))
        db.commit()
    return drone_id


@pytest.fixture
def drone_id(skyhaul: Skyhaul) -> str:
    return _add_drone(skyhaul)


def _unknown_drone_id() -> str:
    return f"m{secrets.token_hex(3)}-d001"


def _stored_commands(skyhaul: Skyhaul, drone_id: str) -> list[Command]:
    with skyhaul.database() as db:
        return list(db.scalars(select(Command).where(Command.drone_id == drone_id)))


def test_a_sent_command_is_stored_audited_and_published_under_the_request_id(
    skyhaul: Skyhaul, broker: BrokerListener, drone_id: str
) -> None:
    dispatcher = skyhaul.actor(Role.DISPATCHER)
    broker.listen(drone_id)

    sent = dispatcher.api.drones.send(drone_id, "ARM").data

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
    assert sent.id in [c.id for c in dispatcher.api.drones.commands(drone_id).data.items]
    assert dispatcher.api.commands.get(sent.id).data.status is CommandStatus.SENT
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
    skyhaul: Skyhaul, dispatcher: SkyhaulApi, drone_id: str
) -> None:

    response = dispatcher.drones.fly_to(drone_id, NEARBY, altitude_m=500)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.error == "validation_failed"
    assert response.fields == ("altitude_m",)
    assert _stored_commands(skyhaul, drone_id) == []


def test_a_fly_to_sends_arm_takeoff_and_goto_for_a_landed_drone_under_one_request(
    skyhaul: Skyhaul, dispatcher: SkyhaulApi, broker: BrokerListener, drone_id: str
) -> None:
    skyhaul.set_live_state(drone_id, {"flight_state": "LANDED"})
    broker.listen(drone_id)

    response = dispatcher.drones.fly_to(drone_id, NEARBY, altitude_m=20)

    assert response.status_code == HTTPStatus.ACCEPTED
    commands = response.data.commands
    assert [c.type for c in commands] == ["ARM", "TAKEOFF", "GOTO"]
    assert len({c.correlation_id for c in commands}) == 1
    published = [broker.next() for _ in commands]
    assert [p.envelope["msg_id"] for p in published] == [c.id for c in commands]
    takeoff, goto = (p.envelope["payload"] for p in published[1:])
    assert isinstance(takeoff, dict)
    assert isinstance(goto, dict)
    assert takeoff["altitude_m"] == 20
    assert goto == {**NEARBY.model_dump(), "altitude_m": 20}


@pytest.mark.parametrize("flight_state", ["HOVERING", None], ids=["off the ground", "no state"])
def test_a_fly_to_for_a_drone_that_is_not_landed_is_409_and_stores_nothing(
    skyhaul: Skyhaul, dispatcher: SkyhaulApi, flight_state: str | None, drone_id: str
) -> None:
    if flight_state is not None:
        skyhaul.set_live_state(drone_id, {"flight_state": flight_state})

    response = dispatcher.drones.fly_to(drone_id, NEARBY, altitude_m=20)

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.error == "drone_not_landed"
    assert _stored_commands(skyhaul, drone_id) == []


def test_one_fly_to_spends_three_commands_of_the_minute(dispatcher: SkyhaulApi) -> None:
    """Thirty a minute: ten fly-to calls spend them all, even when each is a 404."""
    missing = _unknown_drone_id()
    for _ in range(10):
        answer = dispatcher.drones.fly_to(missing, NEARBY, altitude_m=20)
        assert answer.status_code == HTTPStatus.NOT_FOUND

    response = dispatcher.drones.send(missing, "ARM")

    assert response.status_code == HTTPStatus.TOO_MANY_REQUESTS
    assert response.error == "rate_limited"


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
    skyhaul: Skyhaul,
    dispatcher: SkyhaulApi,
    command_type: str,
    payload: dict[str, object] | None,
    drone_id: str,
) -> None:

    response = dispatcher.drones.send(drone_id, command_type, payload)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.error == "validation_failed"
    assert response.fields
    assert "987654" not in str(response)  # the refused value is not repeated
    assert _stored_commands(skyhaul, drone_id) == []


def test_a_command_to_an_unknown_drone_is_404_and_stores_nothing(
    skyhaul: Skyhaul, dispatcher: SkyhaulApi
) -> None:
    missing = _unknown_drone_id()

    response = dispatcher.drones.send(missing, "ARM")

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.error == "not_found"
    assert _stored_commands(skyhaul, missing) == []


def test_a_user_sends_at_most_thirty_commands_a_minute(
    skyhaul: Skyhaul, dispatcher: SkyhaulApi
) -> None:
    missing = _unknown_drone_id()
    for _ in range(30):
        assert dispatcher.drones.send(missing, "ARM").status_code == HTTPStatus.NOT_FOUND

    response = dispatcher.drones.send(missing, "ARM")

    assert response.status_code == HTTPStatus.TOO_MANY_REQUESTS
    assert response.error == "rate_limited"
    assert int(response.headers["retry-after"]) > 0
    # Mission launches spend from the same counter, so they cannot bypass the limit.
    launch = dispatcher.missions.create(missing, [], start=True)
    assert launch.status_code == HTTPStatus.TOO_MANY_REQUESTS
    assert launch.error == "rate_limited"
    # Per user: another dispatcher is not limited.
    other = skyhaul.actor(Role.DISPATCHER).api.drones.send(missing, "ARM")
    assert other.status_code == HTTPStatus.NOT_FOUND
    assert other.error == "not_found"


def test_the_same_idempotency_key_returns_the_first_command_and_publishes_once(
    skyhaul: Skyhaul, dispatcher: SkyhaulApi, broker: BrokerListener, drone_id: str
) -> None:
    key = secrets.token_hex(8)
    broker.listen(drone_id)

    first = dispatcher.drones.send(drone_id, "ARM", idempotency_key=key).data
    again = dispatcher.drones.send(drone_id, "ARM", idempotency_key=key).data
    last = dispatcher.drones.send(drone_id, "LAND").data

    assert again.id == first.id
    assert [p.envelope["msg_id"] for p in broker.until(last.id)] == [first.id, last.id]
    assert len(_stored_commands(skyhaul, drone_id)) == 2


def test_commands_without_an_idempotency_key_are_separate(
    dispatcher: SkyhaulApi, broker: BrokerListener, drone_id: str
) -> None:
    broker.listen(drone_id)

    first = dispatcher.drones.send(drone_id, "ARM").data
    second = dispatcher.drones.send(drone_id, "ARM").data

    assert first.id != second.id
    assert [p.envelope["msg_id"] for p in broker.until(second.id)] == [first.id, second.id]


def test_an_idempotency_key_reused_for_another_payload_is_409_and_publishes_nothing(
    dispatcher: SkyhaulApi, broker: BrokerListener, drone_id: str
) -> None:
    key = secrets.token_hex(8)
    broker.listen(drone_id)
    first = dispatcher.drones.send(drone_id, "GOTO", GOTO, idempotency_key=key).data

    response = dispatcher.drones.send(drone_id, "GOTO", {**GOTO, "lat": 32.1}, idempotency_key=key)

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.error == "idempotency_key_reused"
    last = dispatcher.drones.send(drone_id, "LAND").data
    assert [p.envelope["msg_id"] for p in broker.until(last.id)] == [first.id, last.id]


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
        drone_id = _add_drone(skyhaul)

        response = skyhaul.actor(Role.DISPATCHER).api.drones.send(drone_id, "ARM")

        assert response.status_code == HTTPStatus.SERVICE_UNAVAILABLE
        assert response.error == "command_not_sent"
        assert [c.status.value for c in _stored_commands(skyhaul, drone_id)] == ["FAILED"]
