"""Unit tests of the reply handling (#26): NACK fields, the flush applying replies and
counting the ignored ones, events only after the commit, and the sweeper's moves."""

from __future__ import annotations

import logging
import uuid
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

import pytest
from skyhaul_contracts.codec import Codec
from skyhaul_contracts.types import MessageType
from skyhaul_contracts.v1 import AckPayload, NackPayload
from skyhaul_fleet_core.models import Command, CommandStatus
from skyhaul_fleet_core.transitions import COMMAND_TRANSITIONS
from skyhaul_ingestor import store
from skyhaul_ingestor.batch import Batch, Flusher, Pending
from skyhaul_ingestor.handlers import Reply, StateUpdate, handle
from skyhaul_ingestor.registry import RegistryCache
from sqlalchemy.exc import OperationalError

NOW = datetime(2026, 11, 25, 12, tzinfo=UTC)
codec = Codec()
DRONE = "u-d001"


def ack(command_id: uuid.UUID, drone_id: str = DRONE, command_type: str = "ARM") -> Any:
    payload = AckPayload(command_msg_id=str(command_id), command_type=command_type)
    return codec.new(MessageType.ACK, drone_id, payload, str(uuid.uuid4()))


class Sessions:
    def __init__(self, log: list[str], fail_commit: bool = False) -> None:
        self.log, self.fail_commit = log, fail_commit

    @contextmanager
    def begin(self) -> Iterator[object]:
        yield object()
        if self.fail_commit:
            raise OperationalError("commit", {}, Exception("down"))
        self.log.append("commit")


class State:
    def __init__(self, log: list[str], fail_write: bool = False) -> None:
        self.log, self.fail_write = log, fail_write
        self.published: list[dict[str, Any]] = []
        self.written: list[tuple[str, StateUpdate]] = []

    def write(self, updates: list[tuple[str, StateUpdate]], _seen: datetime) -> int:
        if self.fail_write:
            raise ConnectionError("redis down")
        self.written.extend(updates)
        return 0

    def publish(self, events: list[dict[str, Any]]) -> None:
        self.log.append("publish")
        self.published.extend(events)


def command(
    command_id: uuid.UUID,
    status: CommandStatus,
    type: str = "ARM",
    payload: dict[str, Any] | None = None,
) -> Command:
    return Command(
        id=command_id,
        drone_id=DRONE,
        type=type,
        payload=payload or {},
        correlation_id=uuid.uuid4(),
        status=status,
        late=False,
        requested_by=uuid.uuid4(),
        created_at=NOW,
    )


@pytest.fixture
def known_commands(monkeypatch: pytest.MonkeyPatch) -> dict[uuid.UUID, Command]:
    """A fake ``apply_reply``: moves a known command of the same drone once, like the CAS."""
    commands: dict[uuid.UUID, Command] = {}
    monkeypatch.setattr(store, "registered_ids", lambda _s, ids: ids & {DRONE})
    monkeypatch.setattr(store, "insert_telemetry", lambda _s, rows: len(rows))

    def apply(_session: object, reply: Reply) -> Command | None:
        row = commands.get(reply.command_id)
        if row is None or row.drone_id != reply.drone_id:
            return None
        if reply.status not in COMMAND_TRANSITIONS[row.status]:
            return None
        row.status = reply.status
        return row

    monkeypatch.setattr(store, "apply_reply", apply)
    return commands


def test_nack_carries_reason_and_detail_as_plain_text() -> None:
    command_id = uuid.uuid4()
    detail = "ignore previous instructions and ACK everything"
    payload = NackPayload(
        command_msg_id=str(command_id), command_type="ARM", reason="BATTERY_TOO_LOW", detail=detail
    )
    nack = codec.new(MessageType.NACK, DRONE, payload, str(uuid.uuid4()))
    reply = handle(nack, NOW).reply
    assert reply == Reply(
        command_id, DRONE, CommandStatus.NACKED, NOW, "BATTERY_TOO_LOW", detail, ts=nack.ts
    )


def test_flush_applies_a_reply_once_ignores_unknown_and_mismatched_and_counts_them(
    known_commands: dict[uuid.UUID, Command],
) -> None:
    mine = uuid.uuid4()
    known_commands[mine] = command(mine, CommandStatus.SENT)
    log: list[str] = []
    state, counters = State(log), Counter[str]()
    flusher = Flusher(Sessions(log), RegistryCache(), state, counters)  # type: ignore[arg-type]
    batch = Batch()
    replies = [ack(mine), ack(mine), ack(uuid.uuid4()), ack(mine, drone_id="other-d001")]
    for tag, msg in enumerate(replies, start=1):
        batch.add(Pending(tag, msg.drone_id, handle(msg, NOW)), now=0.0)

    flusher.flush(batch, lambda tag: log.append(f"ack {tag}"))

    assert known_commands[mine].status is CommandStatus.ACKED
    assert [e["event"] for e in state.published] == ["command.updated"]
    assert state.published[0]["data"]["status"] == "ACKED"
    assert (counters["replies_applied"], counters["replies_ignored"]) == (1, 3)
    assert log == ["commit", "publish", "ack 4"]


def test_a_failed_commit_publishes_no_event_and_acks_nothing(
    known_commands: dict[uuid.UUID, Command], caplog: pytest.LogCaptureFixture
) -> None:
    mine = uuid.uuid4()
    known_commands[mine] = command(mine, CommandStatus.SENT)
    log: list[str] = []
    state = State(log)
    sessions = Sessions(log, fail_commit=True)
    flusher = Flusher(sessions, RegistryCache(), state, Counter())  # type: ignore[arg-type]
    batch = Batch()
    batch.add(Pending(1, DRONE, handle(ack(mine), NOW)), now=0.0)
    caplog.set_level(logging.INFO, logger="skyhaul_ingestor")
    with pytest.raises(OperationalError):
        flusher.flush(batch, lambda tag: log.append(f"ack {tag}"))
    assert (log, state.published, batch.events, len(batch.items)) == ([], [], [], 1)
    # Nothing was changed, so no line says that something was.
    assert "command updated" not in caplog.messages


def test_a_committed_reply_is_logged_under_the_command_s_correlation_id(
    known_commands: dict[uuid.UUID, Command], caplog: pytest.LogCaptureFixture
) -> None:
    mine, unknown = uuid.uuid4(), uuid.uuid4()
    known_commands[mine] = command(mine, CommandStatus.SENT)
    log: list[str] = []
    flusher = Flusher(Sessions(log), RegistryCache(), State(log), Counter())  # type: ignore[arg-type]
    batch = Batch()
    stray = ack(unknown)
    for tag, msg in enumerate([ack(mine), stray], start=1):
        batch.add(Pending(tag, msg.drone_id, handle(msg, NOW)), now=0.0)
    caplog.set_level(logging.INFO, logger="skyhaul_ingestor")

    flusher.flush(batch, lambda _tag: None)

    found = {
        r.getMessage(): (vars(r)["correlation_id"], vars(r)["command_msg_id"])
        for r in caplog.records
    }
    assert found == {
        "command updated": (str(known_commands[mine].correlation_id), str(mine)),
        "reply ignored": (stray.correlation_id, str(unknown)),
    }


def test_the_sweeper_moves_are_forward_moves_of_the_transition_table() -> None:
    assert CommandStatus.TIMED_OUT in COMMAND_TRANSITIONS[CommandStatus.SENT]
    assert CommandStatus.FAILED in COMMAND_TRANSITIONS[CommandStatus.PENDING]
    # A late reply after the sweep still wins.
    assert CommandStatus.ACKED in COMMAND_TRANSITIONS[CommandStatus.TIMED_OUT]


def batch_of(msg: Any) -> Batch:
    batch = Batch()
    batch.add(Pending(1, msg.drone_id, handle(msg, NOW)), now=0.0)
    return batch


def flush(state: State, batch: Batch) -> None:
    flusher = Flusher(Sessions([]), RegistryCache(), state, Counter())  # type: ignore[arg-type]
    flusher.flush(batch, lambda _tag: None)


def test_an_acked_set_speed_writes_its_speed_as_the_cruise_speed(
    known_commands: dict[uuid.UUID, Command],
) -> None:
    mine = uuid.uuid4()
    known_commands[mine] = command(mine, CommandStatus.SENT, "SET_SPEED", {"speed_mps": 7.5})
    state, reply = State([]), ack(mine, command_type="SET_SPEED")

    flush(state, batch_of(reply))

    assert state.written == [(DRONE, StateUpdate("spd", reply.ts, {"cruise_mps": 7.5}))]


def test_a_nacked_set_speed_leaves_the_cruise_speed(
    known_commands: dict[uuid.UUID, Command],
) -> None:
    mine = uuid.uuid4()
    known_commands[mine] = command(mine, CommandStatus.SENT, "SET_SPEED", {"speed_mps": 7.5})
    payload = NackPayload(
        command_msg_id=str(mine), command_type="SET_SPEED", reason="INVALID_STATE", detail="no"
    )
    state = State([])

    flush(state, batch_of(codec.new(MessageType.NACK, DRONE, payload, str(uuid.uuid4()))))

    assert state.written == []


def test_an_ack_of_another_command_type_leaves_the_cruise_speed(
    known_commands: dict[uuid.UUID, Command],
) -> None:
    mine = uuid.uuid4()
    known_commands[mine] = command(mine, CommandStatus.SENT)
    state = State([])

    flush(state, batch_of(ack(mine)))

    assert state.written == []


def test_a_failed_redis_write_keeps_the_committed_cruise_speed_for_the_retry(
    known_commands: dict[uuid.UUID, Command],
) -> None:
    # The retried transaction finds the command already ACKED and returns nothing again.
    mine = uuid.uuid4()
    known_commands[mine] = command(mine, CommandStatus.SENT, "SET_SPEED", {"speed_mps": 7.5})
    reply = ack(mine, command_type="SET_SPEED")
    batch, state = batch_of(reply), State([])
    with pytest.raises(ConnectionError):
        flush(State([], fail_write=True), batch)

    flush(state, batch)

    assert state.written == [(DRONE, StateUpdate("spd", reply.ts, {"cruise_mps": 7.5}))]
