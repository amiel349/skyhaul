"""The ingestor against real Postgres, Redis and RabbitMQ (#27). The test publishes what
a drone would, through the Codec; that the simulator's own telemetry arrives is the E2E suite's.

Deferred tests (light test mode; #19 owns the load ones):
- Throughput at 200 drones, prefetch tuning, poison-message flood, restart mid-batch under
  load, Redis down while Postgres is up (#19).
- A real SIGTERM to a subprocess ingestor (last flush, exit 0) and the broker-loss exit 1.
- The registry cache seeing a soft delete only after its 30 s TTL.
"""

from __future__ import annotations

import json
import threading
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pika
import pytest
import redis
from pydantic import BaseModel
from skyhaul_contracts.codec import Codec
from skyhaul_contracts.message import Message
from skyhaul_contracts.topology import DEAD_LETTER_QUEUE
from skyhaul_contracts.types import MessageType
from skyhaul_contracts.v1 import (
    AlertPayload,
    BatteryPayload,
    MissionStatusPayload,
    PositionPayload,
)
from skyhaul_fleet_core.db import make_engine, make_session_factory
from skyhaul_fleet_core.keys import EVENTS_CHANNEL, stopped_namespace_key
from skyhaul_fleet_core.models import Alert, Telemetry
from skyhaul_fleet_core.namespaces import namespace_of
from skyhaul_ingestor.consumer import EXIT_NO_QUEUE, Ingestor, build
from skyhaul_ingestor.handlers import StateUpdate, handle
from skyhaul_ingestor.state import StateWriter
from skyhaul_ingestor.watchdog import Retention
from sqlalchemy import Engine, create_engine, func, select, text, update
from sqlalchemy.orm import Session

from .conftest import Stack, StartIngestor, wait_until

pytestmark = pytest.mark.integration

codec = Codec()
EXAMPLES = Path(__file__).resolve().parents[4] / "contracts/examples/v1"
type Publish = Callable[[Message[BaseModel] | bytes, str], None]


def rows(engine: Engine, drone_id: str, type: str | None = None) -> list[Telemetry]:
    statement = select(Telemetry).where(Telemetry.drone_id == drone_id)
    if type is not None:
        statement = statement.where(Telemetry.type == type)
    with Session(engine) as session:
        return list(session.scalars(statement))


def battery(drone_id: str, pct: float = 80.0, ts: datetime | None = None) -> Message[BaseModel]:
    payload = BatteryPayload(charge_pct=pct, est_remaining_s=600)
    return codec.new(MessageType.BATTERY, drone_id, payload, None, ts=ts)


def position(drone_id: str, lat: float, ts: datetime) -> Message[BaseModel]:
    payload = PositionPayload(
        lat=lat, lon=34.8, altitude_m=20, heading_deg=0, ground_speed_mps=0, target=None
    )
    return codec.new(MessageType.POSITION, drone_id, payload, str(uuid.uuid4()), ts=ts)


def test_missing_queue_makes_the_ingestor_exit_with_a_clear_error_and_declare_nothing(
    stack: Stack,
    start_ingestor: StartIngestor,
    caplog: pytest.LogCaptureFixture,
) -> None:
    assert start_ingestor(queue="ingestor.missing").close() == EXIT_NO_QUEUE
    assert "ingestor.missing does not exist" in caplog.text
    connection = pika.BlockingConnection(stack.amqp)
    with pytest.raises(pika.exceptions.ChannelClosedByBroker):
        connection.channel().queue_declare("ingestor.missing", passive=True)
    connection.close()


def example(type: MessageType, drone_id: str) -> Message[BaseModel]:
    """The contract's example of what a drone sends, as ``drone_id`` sends it now."""
    payload = codec.decode((EXAMPLES / type.value / "valid/minimal.json").read_bytes()).payload
    return codec.new(type, drone_id, payload, None, ts=datetime.now(UTC))


def test_a_drones_telemetry_lands_in_postgres_and_redis_on_one_thread(
    engine: Engine,
    redis_client: redis.Redis,
    register: Callable[[str], None],
    drone_id: str,
    start_ingestor: StartIngestor,
    publish: Publish,
) -> None:
    stranger = drone_id.replace("-d001", "-d002")
    register(drone_id)
    events = redis_client.pubsub()
    events.subscribe(EVENTS_CHANNEL)
    baseline = threading.active_count()
    running = start_ingestor()
    for type in (MessageType.HEARTBEAT, MessageType.POSITION, MessageType.BATTERY):
        publish(example(type, stranger), "")
        publish(example(type, drone_id), "")

    # The queue is in order: once the last message is stored, every one before it was handled.
    wait_until(lambda: rows(engine, drone_id, "BATTERY"), what="BATTERY rows")
    state = wait_until(
        lambda: (s := redis_client.hgetall(f"drone:{drone_id}")) and "battery_pct" in s and s,
        what="latest state",
    )
    assert threading.active_count() == baseline + 1  # the ingestor thread, nothing else
    (row,) = rows(engine, drone_id, "POSITION")
    assert row.received_at >= row.ts - timedelta(seconds=5)
    assert set(row.payload) >= {"lat", "lon", "altitude_m"}
    assert {r.type for r in rows(engine, drone_id)} == {"POSITION", "BATTERY"}  # no HEARTBEAT
    assert {"flight_state", "lat", "last_heartbeat_at", "link"} <= set(state)
    assert json.loads(state["link"]) == "UP"
    assert rows(engine, stranger) == []
    assert not redis_client.exists(f"drone:{stranger}")
    assert running.counters["unregistered_drone_messages"] > 0
    pushed = [
        m for m in iter(lambda: events.get_message(timeout=0.5), None) if m["type"] == "message"
    ]
    ours = [json.loads(m["data"]) for m in pushed if drone_id in m["data"]]
    assert ours
    assert ours[0]["event"] == "drone.state"
    assert set(ours[0]["data"]) == {"drone_id", "state"}
    running.close()


def test_mission_status_and_alert_are_stored_once_with_their_envelope(
    engine: Engine,
    register: Callable[[str], None],
    drone_id: str,
    start_ingestor: StartIngestor,
    publish: Publish,
) -> None:
    register(drone_id)
    running = start_ingestor()
    status = codec.new(
        MessageType.MISSION_STATUS,
        drone_id,
        MissionStatusPayload(
            mission_id=str(uuid.uuid4()),
            state="ACTIVE",
            waypoint_index=0,
            waypoints_total=2,
            progress_pct=0,
        ),
        str(uuid.uuid4()),
    )
    alert = codec.new(
        MessageType.ALERT,
        drone_id,
        AlertPayload(code="LOW_BATTERY", severity="WARNING", message="<b>low</b>", value=19.0),
        None,
    )
    publish(status, "")
    publish(status, "")  # a redelivery: same msg_id
    publish(alert, "")
    publish(alert, "")  # a redelivered alert: the same msg_id
    # A fence: the queue is in order, so once this position is stored both alerts were handled.
    # Counting acks would not do: the shared queue may hold leftovers from earlier tests.
    publish(position(drone_id, 32.0, datetime.now(UTC)), "")
    wait_until(lambda: rows(engine, drone_id, "POSITION"), what="the fence message")
    assert sorted(r.type for r in rows(engine, drone_id)) == ["ALERT", "MISSION_STATUS", "POSITION"]

    by_type = {r.type: r for r in rows(engine, drone_id)}
    assert str(by_type["MISSION_STATUS"].msg_id) == status.msg_id
    assert str(by_type["MISSION_STATUS"].correlation_id) == status.correlation_id
    assert by_type["MISSION_STATUS"].ts.isoformat().startswith(status.ts[:19])
    assert by_type["ALERT"].payload["message"] == "<b>low</b>"  # plain data, unchanged
    with Session(engine) as session:
        stored = session.scalars(select(Alert).where(Alert.drone_id == drone_id)).all()
    assert [
        (a.code.value, a.severity.value, a.message, a.value, a.source.value) for a in stored
    ] == [("LOW_BATTERY", "WARNING", "<b>low</b>", 19.0, "DRONE")]
    assert running.counters["duplicates"] >= 1
    running.close()


def test_a_removed_alert_stays_removed_when_its_message_is_redelivered(
    engine: Engine,
    register: Callable[[str], None],
    drone_id: str,
    start_ingestor: StartIngestor,
    publish: Publish,
) -> None:
    register(drone_id)
    running = start_ingestor()
    alert = codec.new(
        MessageType.ALERT,
        drone_id,
        AlertPayload(code="LOW_BATTERY", severity="WARNING", message="low", value=19.0),
        None,
    )
    publish(alert, "")
    wait_until(lambda: stored_alerts(engine, drone_id), what="the alert")
    with Session(engine) as session, session.begin():  # removed, as the API removes one
        session.execute(
            update(Alert).where(Alert.drone_id == drone_id).values(deleted_at=func.now())
        )

    publish(alert, "")  # the broker delivers the same message again
    publish(position(drone_id, 32.0, datetime.now(UTC)), "")  # a fence, as above
    wait_until(lambda: rows(engine, drone_id, "POSITION"), what="the fence message")

    (stored,) = stored_alerts(engine, drone_id)
    assert stored.deleted_at is not None
    running.close()


def stored_alerts(engine: Engine, drone_id: str) -> list[Alert]:
    with Session(engine) as session:
        return list(session.scalars(select(Alert).where(Alert.drone_id == drone_id)))


def test_older_ts_never_overwrites_newer_state_and_one_event_per_drone_per_flush(
    redis_client: redis.Redis, drone_id: str, stack: Stack
) -> None:
    writer = StateWriter(redis.Redis.from_url(stack.redis_url))
    now = datetime.now(UTC)
    events = redis_client.pubsub()
    events.subscribe(EVENTS_CHANNEL)
    events.get_message(timeout=1)  # the subscribe confirmation

    def pos(lat: float, ts: datetime) -> tuple[str, StateUpdate]:
        msg = position(drone_id, lat, ts)
        return drone_id, StateUpdate("pos", msg.ts, msg.payload.model_dump(mode="json"))

    sent = writer.write([pos(1.0, now), pos(2.0, now - timedelta(seconds=1)), pos(3.0, now)], now)

    assert sent == 1
    assert json.loads(redis_client.hget(f"drone:{drone_id}", "lat") or "null") == 1.0
    message = events.get_message(timeout=2)
    assert message is not None
    assert json.loads(message["data"])["data"]["state"]["position"]["lat"] == 1.0
    assert events.get_message(timeout=0.5) is None
    assert writer.write([pos(0.5, now - timedelta(seconds=5))], now) == 0


def test_state_still_queued_when_a_sandbox_stops_does_not_come_back(
    redis_client: redis.Redis, drone_id: str, stack: Stack
) -> None:
    """#149: the registry cache may take the stopped run's drones for registered for 30 s."""
    writer = StateWriter(redis.Redis.from_url(stack.redis_url))
    other = f"x{drone_id}"
    now = datetime.now(UTC)

    def pos(drone: str, after_s: float) -> tuple[str, StateUpdate]:
        msg = position(drone, 1.0, now + timedelta(seconds=after_s))
        return drone, StateUpdate("pos", msg.ts, msg.payload.model_dump(mode="json"))

    assert writer.write([pos(drone_id, 0)], now) == 1
    # What a stop does (SandboxManager._clear_redis).
    redis_client.set(stopped_namespace_key(namespace_of(drone_id)), 1, ex=60)
    redis_client.delete(f"drone:{drone_id}")

    assert writer.write([pos(drone_id, 1), pos(other, 1)], now) == 1  # the other one's

    assert not redis_client.exists(f"drone:{drone_id}")
    assert redis_client.exists(f"drone:{other}")


def test_live_mission_id_is_cleared_by_a_final_status_and_late_statuses_change_nothing(
    redis_client: redis.Redis, drone_id: str, stack: Stack
) -> None:
    writer = StateWriter(redis.Redis.from_url(stack.redis_url))
    start = datetime.now(UTC)
    a, b = str(uuid.uuid4()), str(uuid.uuid4())

    def status(mission_id: str, state: str, after_s: float) -> tuple[str, StateUpdate]:
        payload = MissionStatusPayload(
            mission_id=mission_id, state=state, waypoint_index=0, waypoints_total=1, progress_pct=0
        )
        ts = start + timedelta(seconds=after_s)
        update = handle(codec.new(MessageType.MISSION_STATUS, drone_id, payload, None, ts=ts), ts)
        assert update.state is not None
        return drone_id, update.state

    def live_mission_id() -> Any:
        return json.loads(redis_client.hget(f"drone:{drone_id}", "mission_id") or '"missing"')

    writer.write([status(a, "ACTIVE", 2), status(a, "COMPLETED", 4)], start)
    assert live_mission_id() is None
    writer.write([status(a, "ACTIVE", 3)], start)  # delayed: no finished mission comes back
    assert live_mission_id() is None
    writer.write([status(b, "ACTIVE", 8), status(a, "ABORTED", 5)], start)
    assert live_mission_id() == b  # a late final status of A leaves the newer B


def test_undecodable_message_goes_to_the_dlx_and_good_ones_keep_flowing(
    stack: Stack,
    engine: Engine,
    register: Callable[[str], None],
    drone_id: str,
    start_ingestor: StartIngestor,
    publish: Publish,
) -> None:
    register(drone_id)
    running = start_ingestor()
    garbage = f"not json {uuid.uuid4()}".encode()
    publish(garbage, f"drone.{drone_id}.POSITION")
    publish(battery(drone_id), "")
    wait_until(lambda: rows(engine, drone_id, "BATTERY"), what="the good message")
    running.close()

    connection = pika.BlockingConnection(stack.amqp)
    channel = connection.channel()
    dead = []
    while (got := channel.basic_get(DEAD_LETTER_QUEUE, auto_ack=True))[0] is not None:
        dead.append(got[2])
    connection.close()
    assert garbage in dead
    assert running.counters["undecodable"] == 1


class Crash(Exception):
    """Stands in for the process dying after the commit, before the ack."""


class _DeadChannel:
    def basic_ack(self, *_: Any, **__: Any) -> None:
        raise Crash


class DiesBeforeItsAck(Ingestor):
    """A real ingestor whose process dies at its first ack: the flush before it is done."""

    def __init__(self, real: Ingestor) -> None:
        self._real = real
        self.batch, self.counters = real.batch, real.counters

    def on_message(self, channel: Any, method: Any, properties: Any, body: bytes) -> None:
        self._real.on_message(channel, method, properties, body)

    def tick(self, _channel: Any) -> None:
        self._real.tick(_DeadChannel())

    def flush(self, _channel: Any) -> bool:
        return self._real.flush(_DeadChannel())


def test_crash_between_commit_and_ack_redelivers_without_a_duplicate_row(
    stack: Stack,
    engine: Engine,
    register: Callable[[str], None],
    drone_id: str,
    start_ingestor: StartIngestor,
    publish: Publish,
    tmp_path: Path,
) -> None:
    register(drone_id)
    first = start_ingestor(DiesBeforeItsAck(build(stack.config(tmp_path))))
    for pct in (90.0, 80.0, 70.0):
        publish(battery(drone_id, pct), "")
    wait_until(lambda: first.errors, what="the injected crash")
    first.thread.join(5)
    assert len(rows(engine, drone_id)) == 3  # committed, never acked

    second = start_ingestor()
    wait_until(lambda: second.counters["duplicates"] >= 3, what="the redelivery")
    assert len(rows(engine, drone_id)) == 3
    second.close()


class IngestorLogin:
    """Cuts the ingestor off from Postgres and gives it back. Restoring twice is harmless."""

    def __init__(self, admin: Engine) -> None:
        self._admin = admin

    def revoke(self) -> None:
        with self._admin.begin() as conn:
            conn.execute(text("ALTER ROLE skyhaul_ingestor NOLOGIN"))
            conn.execute(
                text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = :u"),
                {"u": "skyhaul_ingestor"},
            )

    def restore(self) -> None:
        with self._admin.begin() as conn:
            conn.execute(text("ALTER ROLE skyhaul_ingestor LOGIN"))


@pytest.fixture
def ingestor_login(stack: Stack) -> Iterator[IngestorLogin]:
    """The login is given back after the test, also a failed one."""
    # Only a superuser may change a role; the owner has no CREATEROLE.
    admin = create_engine(stack.postgres.get_connection_url())
    login = IngestorLogin(admin)
    yield login
    login.restore()
    admin.dispose()


def test_postgres_outage_acks_nothing_and_recovery_writes_everything_once(
    engine: Engine,
    register: Callable[[str], None],
    drone_id: str,
    start_ingestor: StartIngestor,
    publish: Publish,
    ingestor_login: IngestorLogin,
) -> None:
    register(drone_id)
    running = start_ingestor()
    ingestor_login.revoke()
    for pct in (90.0, 80.0, 70.0, 60.0):
        publish(battery(drone_id, pct), "")

    def held() -> int:
        # In the unacked batch: a failed flush raises before its ack and keeps it.
        return sum(1 for i in list(running.ingestor.batch.items) if i.drone_id == drone_id)

    wait_until(lambda: held() == 4, what="the messages in the batch")
    errors = running.counters["flush_errors"]
    wait_until(lambda: running.counters["flush_errors"] > errors, what="a failed flush")
    assert held() == 4
    assert rows(engine, drone_id) == []
    ingestor_login.restore()
    wait_until(lambda: len(rows(engine, drone_id)) == 4, what="the writes after recovery")
    wait_until(lambda: not running.ingestor.batch.items, what="the ack")
    running.close()
    assert len(rows(engine, drone_id)) == 4


def test_retention_deletes_rows_older_than_7_days_in_batches_and_keeps_newer(
    stack: Stack, engine: Engine, drone_id: str
) -> None:
    now = datetime.now(UTC)
    with Session(engine) as session, session.begin():
        for age in (8, 8, 8, 9, 30, 6, 0):
            msg = battery(drone_id, ts=now - timedelta(days=age))
            session.add(
                Telemetry(
                    msg_id=uuid.UUID(msg.msg_id),
                    drone_id=drone_id,
                    type="BATTERY",
                    ts=now - timedelta(days=age),
                    correlation_id=None,
                    payload={},
                )
            )
    sessions = make_session_factory(make_engine(stack.ingestor_url, pool_size=1))
    retention = Retention(sessions, days=7, batch_size=2)

    passes = [retention.maybe_run(now=0.0) for _ in range(3)]
    later = retention.maybe_run(now=1.0)

    assert passes == [2, 2, 1]
    assert later == 0  # the next run is an hour away
    with Session(engine) as session:
        left = session.scalar(
            select(func.count()).select_from(Telemetry).where(Telemetry.drone_id == drone_id)
        )
    assert left == 2
