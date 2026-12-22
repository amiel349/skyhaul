"""The reply CAS and the command sweeper on a real Postgres, as the least-privilege ingestor
role (#26). The full flow (API, broker, simulator) is E2E's (tests/e2e/api, tests/e2e/ui).
"""

from __future__ import annotations

import secrets
import uuid
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import redis
from skyhaul_contracts.codec import Codec
from skyhaul_contracts.types import MessageType
from skyhaul_contracts.v1 import AckPayload, NackPayload
from skyhaul_fleet_core.clock import FakeClock
from skyhaul_fleet_core.db import make_engine, make_session_factory
from skyhaul_fleet_core.live_state import read_live_state
from skyhaul_fleet_core.models import (
    Alert,
    AlertCode,
    Command,
    CommandStatus,
    Mission,
    MissionState,
    Role,
    User,
)
from skyhaul_ingestor import store
from skyhaul_ingestor.batch import Batch, Flusher, Pending
from skyhaul_ingestor.handlers import Reply, handle
from skyhaul_ingestor.registry import RegistryCache
from skyhaul_ingestor.state import StateWriter
from skyhaul_ingestor.watchdog import CommandSweeper
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from .conftest import Stack

pytestmark = pytest.mark.integration

NOW = datetime.now(UTC)


class Events:
    def __init__(self) -> None:
        self.published: list[dict[str, Any]] = []

    def publish(self, events: list[dict[str, Any]]) -> None:
        self.published.extend(events)


def add_command(
    engine: Engine,
    drone_id: str,
    status: CommandStatus,
    age_s: float,
    type: str = "ARM",
    payload: dict[str, Any] | None = None,
) -> uuid.UUID:
    with Session(engine) as session, session.begin():
        email = f"u-{uuid.uuid4().hex[:8]}@example.com"
        # Never logs in: the hash is a random placeholder, not a credential.
        user = User(email=email, password_hash=secrets.token_hex(16), role=Role.DISPATCHER)
        session.add(user)
        session.flush()
        command = Command(
            id=uuid.uuid4(),
            drone_id=drone_id,
            type=type,
            payload=payload or {},
            correlation_id=uuid.uuid4(),
            status=status,
            requested_by=user.id,
            created_at=NOW - timedelta(seconds=age_s),
            sent_at=NOW - timedelta(seconds=age_s) if status is CommandStatus.SENT else None,
        )
        session.add(command)
        return command.id


def status_of(engine: Engine, command_id: uuid.UUID) -> tuple[CommandStatus, bool]:
    with Session(engine) as session:
        row = session.get(Command, command_id)
        assert row is not None
        return row.status, row.late


def test_sweep_times_out_sent_fails_pending_and_a_late_reply_wins_once(
    stack: Stack, engine: Engine, drone_id: str, register: Callable[[str], None]
) -> None:
    register(drone_id)
    old_sent = add_command(engine, drone_id, CommandStatus.SENT, age_s=11)
    fresh_sent = add_command(engine, drone_id, CommandStatus.SENT, age_s=1)
    old_pending = add_command(engine, drone_id, CommandStatus.PENDING, age_s=31)
    sessions = make_session_factory(make_engine(stack.ingestor_url, pool_size=1))
    events = Events()
    clock = FakeClock(wall_start=NOW)
    sweeper = CommandSweeper(sessions, events, clock=clock)  # type: ignore[arg-type]

    assert sweeper.maybe_run(0.0) == 2
    assert status_of(engine, old_sent) == (CommandStatus.TIMED_OUT, False)
    assert status_of(engine, fresh_sent) == (CommandStatus.SENT, False)
    assert status_of(engine, old_pending) == (CommandStatus.FAILED, False)
    assert {e["data"]["id"] for e in events.published} == {str(old_sent), str(old_pending)}

    def reply(command_id: uuid.UUID, status: CommandStatus, drone: str = drone_id) -> bool:
        with sessions.begin() as session:
            moved = store.apply_reply(session, Reply(command_id, drone, status, NOW))
            return moved is not None

    # A late ACK wins with late=true; a duplicate or a later NACK changes nothing.
    assert reply(old_sent, CommandStatus.ACKED)
    assert not reply(old_sent, CommandStatus.ACKED)
    assert not reply(old_sent, CommandStatus.NACKED)
    assert status_of(engine, old_sent) == (CommandStatus.ACKED, True)
    # An ACK before the sweep is not late, and the sweep then leaves it alone.
    assert not reply(fresh_sent, CommandStatus.ACKED, drone="other-d001")
    assert reply(fresh_sent, CommandStatus.ACKED)
    clock.advance(60)
    sweeper = CommandSweeper(sessions, events, clock=clock)  # type: ignore[arg-type]
    sweeper.maybe_run(0.0)
    assert status_of(engine, fresh_sent) == (CommandStatus.ACKED, False)
    # FAILED is not final for replies: the broker may have routed it after the deadline.
    # A late NACK wins with late=true, and nothing moves it afterwards (#28, PR #34 review).
    assert reply(old_pending, CommandStatus.NACKED)
    assert status_of(engine, old_pending) == (CommandStatus.NACKED, True)
    assert not reply(old_pending, CommandStatus.ACKED)


def test_an_acked_set_speed_reaches_the_drone_s_live_state(
    stack: Stack,
    engine: Engine,
    drone_id: str,
    register: Callable[[str], None],
    redis_client: redis.Redis,
) -> None:
    register(drone_id)
    speed = {"speed_mps": 6.5}
    command_id = add_command(engine, drone_id, CommandStatus.SENT, 1, "SET_SPEED", speed)
    sessions = make_session_factory(make_engine(stack.ingestor_url, pool_size=1))
    writer = StateWriter(redis.Redis.from_url(stack.redis_url))
    flusher = Flusher(sessions, RegistryCache(), writer, Counter())
    payload = AckPayload(command_msg_id=str(command_id), command_type="SET_SPEED")
    ack = Codec().new(MessageType.ACK, drone_id, payload, None)
    batch = Batch()
    batch.add(Pending(1, drone_id, handle(ack, NOW)), 0)

    flusher.flush(batch, lambda _tag: None)

    state = read_live_state(redis_client.hgetall(f"drone:{drone_id}"))
    assert state is not None
    assert state["cruise_mps"] == 6.5


def test_a_nack_is_stored_with_its_reason_and_detail_and_every_reply_with_its_time(
    stack: Stack, engine: Engine, drone_id: str, register: Callable[[str], None]
) -> None:
    """From the drone's messages to the command rows: the API's own tests run no drone, and E2E
    reads only the reason."""
    register(drone_id)
    refused = add_command(engine, drone_id, CommandStatus.SENT, 1, "TAKEOFF", {"altitude_m": 20})
    accepted = add_command(engine, drone_id, CommandStatus.SENT, 1)
    sessions = make_session_factory(make_engine(stack.ingestor_url, pool_size=1))
    writer = StateWriter(redis.Redis.from_url(stack.redis_url))
    flusher = Flusher(sessions, RegistryCache(), writer, Counter())
    codec = Codec()
    nack = NackPayload(
        command_msg_id=str(refused),
        command_type="TAKEOFF",
        reason="INVALID_STATE",
        detail="Not armed.",
    )
    ack = AckPayload(command_msg_id=str(accepted), command_type="ARM")
    replies = [
        codec.new(MessageType.NACK, drone_id, nack, None),
        codec.new(MessageType.ACK, drone_id, ack, None),
    ]
    batch = Batch()
    for tag, reply in enumerate(replies, start=1):
        batch.add(Pending(tag, drone_id, handle(reply, NOW)), 0)

    flusher.flush(batch, lambda _tag: None)

    with Session(engine) as session:
        nacked, acked = session.get(Command, refused), session.get(Command, accepted)
        assert nacked is not None
        assert acked is not None
        assert (nacked.status, nacked.nack_reason, nacked.nack_detail) == (
            CommandStatus.NACKED,
            "INVALID_STATE",
            "Not armed.",
        )
        assert acked.status is CommandStatus.ACKED
        assert nacked.replied_at is not None
        assert acked.replied_at is not None


class RecordingWriter(StateWriter):
    """The real state writer, which also keeps the events it published."""

    def __init__(self, client: redis.Redis) -> None:
        super().__init__(client)
        self.published: list[dict[str, Any]] = []

    def publish(self, events: Any) -> None:
        self.published.extend(events)
        super().publish(events)


def add_launch(engine: Engine, drone_id: str) -> tuple[uuid.UUID, uuid.UUID]:
    """A DISPATCHING mission of one stop and its sent START_MISSION, as a launch leaves them."""
    with Session(engine) as session, session.begin():
        # Never logs in: the hash is a random placeholder, not a credential.
        user = User(
            email=f"u-{uuid.uuid4().hex[:8]}@example.com",
            password_hash=secrets.token_hex(16),
            role=Role.DISPATCHER,
        )
        session.add(user)
        session.flush()
        mission = Mission(
            drone_id=drone_id,
            state=MissionState.DISPATCHING,
            waypoints=[{"lat": 32.0, "lon": 34.8, "altitude_m": 10}],
            correlation_id=uuid.uuid4(),
            created_by=user.id,
            started_at=NOW,
        )
        session.add(mission)
        session.flush()
        command = Command(
            id=uuid.uuid4(),
            drone_id=drone_id,
            type="START_MISSION",
            payload={"mission_id": str(mission.id), "waypoints": mission.waypoints},
            correlation_id=mission.correlation_id,
            status=CommandStatus.SENT,
            requested_by=user.id,
            mission_id=mission.id,
            created_at=NOW,
            sent_at=NOW,
        )
        session.add(command)
        return mission.id, command.id


@pytest.mark.parametrize("reply", ["ACK", "NACK"])
def test_the_start_mission_reply_makes_the_mission_active_or_failed_with_its_alert(
    stack: Stack, engine: Engine, drone_id: str, register: Callable[[str], None], reply: str
) -> None:
    """The START_MISSION reply is the drone's word on its mission: an ACK makes it ACTIVE, and
    a NACK (an ARM the drone refused leaves it LANDED, so START_MISSION is INVALID_STATE) makes
    it FAILED with the drone's reason and raises its MISSION_FAILED alert, both pushed."""
    register(drone_id)
    mission_id, command_id = add_launch(engine, drone_id)
    sessions = make_session_factory(make_engine(stack.ingestor_url, pool_size=1))
    writer = RecordingWriter(redis.Redis.from_url(stack.redis_url))
    flusher = Flusher(sessions, RegistryCache(), writer, Counter())
    codec = Codec()
    answer = (
        codec.new(
            MessageType.ACK,
            drone_id,
            AckPayload(command_msg_id=str(command_id), command_type="START_MISSION"),
            None,
        )
        if reply == "ACK"
        else codec.new(
            MessageType.NACK,
            drone_id,
            NackPayload(
                command_msg_id=str(command_id),
                command_type="START_MISSION",
                reason="INVALID_STATE",
                detail="Not armed.",
            ),
            None,
        )
    )
    batch = Batch()
    batch.add(Pending(1, drone_id, handle(answer, NOW)), 0)

    flusher.flush(batch, lambda _tag: None)

    with Session(engine) as session:
        mission = session.get(Mission, mission_id)
        assert mission is not None
        alerts = session.scalars(
            select(Alert).where(Alert.drone_id == drone_id, Alert.code == AlertCode.MISSION_FAILED)
        ).all()
    pushed = [(e["event"], e["data"].get("state")) for e in writer.published]
    if reply == "ACK":
        assert (mission.state, mission.failure_reason) == (MissionState.ACTIVE, None)
        assert alerts == []
        assert ("mission.updated", "ACTIVE") in pushed
        return
    assert (mission.state, mission.failure_reason) == (
        MissionState.FAILED,
        "INVALID_STATE: Not armed.",
    )
    assert mission.ended_at is not None
    (alert,) = alerts
    assert (alert.severity.value, alert.source.value, alert.message) == (
        "WARNING",
        "DERIVED",
        "Mission of 1 stop failed: INVALID_STATE: Not armed.",
    )
    assert ("mission.updated", "FAILED") in pushed
    raised = [e["data"]["id"] for e in writer.published if e["event"] == "alert.raised"]
    assert raised == [str(alert.id)]
