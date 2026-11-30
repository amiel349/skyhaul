"""The fake drone and its radio: what it sends (checked against the contract's JSON Schemas,
not only by the Codec that sent it), how it answers, and how its thread runs, stops and
fails. The radio's thread is the real one; only the broker channel is a fake."""

from __future__ import annotations

import contextlib
import json
import queue
import threading
from collections.abc import Callable, Iterator
from typing import Any
from unittest.mock import Mock

import pytest
from jsonschema import Draft202012Validator  # type: ignore[import-untyped]
from pydantic import BaseModel
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012
from skyhaul_contracts.codec import Codec
from skyhaul_contracts.errors import EncodeError
from skyhaul_contracts.message import Message
from skyhaul_contracts.types import TELEMETRY_TYPES, AlertCode, MessageType
from skyhaul_contracts.v1 import ArmPayload, StartMissionPayload, Waypoint

from tests.infra.api.models import Drone, GeoPoint
from tests.infra.drones.fake import HEARTBEAT_PERIOD_S, FakeDrone
from tests.infra.drones.fleet import FakeFleet
from tests.infra.drones.radio import DroneRadio, RadioError
from tests.infra.drones.replies import Ack, Nack, NoReply
from tests.infra.events.mailbox import MailboxBrokenError
from tests.infra.waiting import WaitTimeout
from tests.infra_tests.conftest import REPOSITORY

SCHEMAS = REPOSITORY / "contracts/schemas/v1"
CODEC = Codec()
TIMEOUT = 5.0
"""Generous: these waits end as soon as the other thread has done its part."""
NEVER_S = 3600.0
"""A heartbeat period that keeps heartbeats out of a test."""
CORRELATION_ID = "3f2b8c1a-0000-4000-8000-000000000001"


class FakeChannel:
    """A broker channel in memory. ``wait`` really blocks until woken or the time is up."""

    def __init__(self) -> None:
        self.bound: list[str] = []
        self.sent: list[bytes] = []
        self.waits: list[float | None] = []
        self.closed = threading.Event()
        self.broken: Exception | None = None
        """Set to make the next publish fail, as a lost connection would."""
        self.refuses_to_open: Exception | None = None
        self._inbox: queue.Queue[Callable[[], None]] = queue.Queue()
        self._sent = threading.Condition()
        self._on_command: Callable[[Message[BaseModel]], None] = lambda _: None
        self.thread: threading.Thread | None = None

    def open(self, on_command: Callable[[Message[BaseModel]], None]) -> None:
        if self.refuses_to_open:
            raise self.refuses_to_open
        self._on_command = on_command
        self.thread = threading.current_thread()

    def bind(self, drone_id: str) -> None:
        self._on_own_thread()
        self.bound.append(drone_id)

    def unbind(self, drone_id: str) -> None:
        self._on_own_thread()
        self.bound.remove(drone_id)

    def publish(self, message: Message[BaseModel]) -> None:
        self._on_own_thread()
        if self.broken:
            raise self.broken
        with self._sent:
            self.sent.append(CODEC.encode(message))
            self._sent.notify_all()

    def wait(self, seconds: float | None) -> None:
        self.waits.append(seconds)
        try:
            callback = self._inbox.get(timeout=seconds)
        except queue.Empty:
            return
        callback()

    def wake(self, callback: Callable[[], None]) -> None:
        self._inbox.put(callback)

    def close(self) -> None:
        self.closed.set()

    # -- what a test does ------------------------------------------------------------------

    def deliver(self, command: Message[BaseModel]) -> None:
        """As the broker delivers: on the channel's thread."""
        self.wake(lambda: self._on_command(command))

    def messages(self, kind: str | None = None) -> list[dict[str, Any]]:
        with self._sent:
            decoded = [json.loads(body) for body in self.sent]
        return [m for m in decoded if kind is None or m["type"] == kind]

    def wait_for_messages(self, kind: str, count: int) -> list[dict[str, Any]]:
        with self._sent:
            arrived = self._sent.wait_for(
                lambda: sum(json.loads(b)["type"] == kind for b in self.sent) >= count, TIMEOUT
            )
        assert arrived, f"fewer than {count} {kind} were sent"
        return self.messages(kind)

    def _on_own_thread(self) -> None:
        assert threading.current_thread() is self.thread, "pika used from another thread"


def _command(
    kind: MessageType, payload: BaseModel, drone_id: str = "e1-d901"
) -> Message[BaseModel]:
    return CODEC.new(kind, drone_id, payload, CORRELATION_ID)


def _arm(drone_id: str = "e1-d901") -> Message[BaseModel]:
    return _command(MessageType.ARM, ArmPayload(), drone_id)


def _start_mission() -> Message[BaseModel]:
    points = [Waypoint(lat=32.1, lon=34.8, altitude_m=20.0)] * 2
    return _command(
        MessageType.START_MISSION, StartMissionPayload(mission_id="m-1", waypoints=points)
    )


@pytest.fixture
def channel() -> FakeChannel:
    return FakeChannel()


@pytest.fixture
def radio(channel: FakeChannel) -> Iterator[DroneRadio]:
    radio = DroneRadio(channel, timeout=TIMEOUT, redact=lambda t: t.replace("hunter2", "***"))
    radio.start()
    yield radio
    with contextlib.suppress(RadioError):  # raised when the test broke it on purpose
        radio.stop()
    assert not radio.running


def _drone(radio: DroneRadio, drone_id: str = "e1-d901", period: float = NEVER_S) -> FakeDrone:
    registered = Drone(id=drone_id, name="n", home=GeoPoint(lat=32, lon=34), state=None)
    return FakeDrone(
        registered, radio, CODEC, redact=str, command_timeout=TIMEOUT, heartbeat_period_s=period
    )


@pytest.fixture
def drone(radio: DroneRadio) -> FakeDrone:
    fake = _drone(radio)
    fake.power_on(battery_pct=55)
    return fake


# --- what it sends ------------------------------------------------------------------------


def _schema_errors(message: dict[str, Any]) -> list[str]:
    resources = [
        (path.as_uri(), Resource.from_contents(_without_dialect(path.read_text()), DRAFT202012))
        for path in SCHEMAS.rglob("*.schema.json")
    ]
    registry: Registry = Registry().with_resources(resources)
    payload = SCHEMAS / "telemetry" / f"{message['type'].lower()}.schema.json"
    errors: list[str] = []
    for schema, instance in (
        (SCHEMAS / "envelope.schema.json", message),
        (payload, message["payload"]),
    ):
        validator = Draft202012Validator({"$ref": schema.as_uri()}, registry=registry)
        errors += [error.message for error in validator.iter_errors(instance)]
    return errors


def _without_dialect(text: str) -> dict[str, Any]:
    contents: dict[str, Any] = json.loads(text)
    contents.pop("$schema", None)
    return contents


def test_the_schema_check_refuses_a_broken_message(drone: FakeDrone, channel: FakeChannel) -> None:
    (battery,) = channel.messages("BATTERY")
    battery["payload"]["charge_pct"] = 101

    assert _schema_errors(battery) != []


def test_every_kind_of_message_a_fake_drone_sends_is_valid_by_the_contract_schemas(
    drone: FakeDrone, channel: FakeChannel
) -> None:
    drone.set_battery(8)
    drone.set_flight_state("ARMED")
    drone.fly_to(GeoPoint(lat=32.01, lon=34.02))
    for code in AlertCode:
        drone.raise_alert(code, value=8)
    channel.deliver(_start_mission())
    start = drone.wait_for_command("START_MISSION")
    drone.report_mission(start, "ACTIVE", waypoints_reached=1)
    drone.on_command("ARM", reply=Nack("INVALID_STATE"))
    channel.deliver(_arm())
    drone.wait_for_command("ARM")

    sent = channel.messages()

    assert {m["type"] for m in sent} == {kind.value for kind in TELEMETRY_TYPES}
    assert [error for message in sent for error in _schema_errors(message)] == []
    assert {m["drone_id"] for m in sent} == {"e1-d901"}


def test_powering_on_listens_before_it_says_anything(
    radio: DroneRadio, channel: FakeChannel
) -> None:
    order: list[str] = []
    bind, publish = channel.bind, channel.publish

    def recorded_bind(drone_id: str) -> None:
        order.append("bind")
        bind(drone_id)

    def recorded_publish(message: Message[BaseModel]) -> None:
        order.append(message.type.value)
        publish(message)

    channel.bind = recorded_bind  # type: ignore[method-assign]
    channel.publish = recorded_publish  # type: ignore[method-assign]

    _drone(radio).power_on(battery_pct=55)

    assert order == ["bind", "HEARTBEAT", "BATTERY"]


def test_flying_says_hovering_and_armed_then_where_it_is(
    drone: FakeDrone, channel: FakeChannel
) -> None:
    drone.fly_to(GeoPoint(lat=32.5, lon=34.5), altitude_m=30)

    heartbeat, position = channel.messages()[-2:]
    assert (heartbeat["payload"]["flight_state"], heartbeat["payload"]["armed"]) == (
        "HOVERING",
        True,
    )
    assert position["payload"] | {"heading_deg": 0} == {
        "lat": 32.5,
        "lon": 34.5,
        "altitude_m": 30,
        "heading_deg": 0,
        "ground_speed_mps": 0,
        "target": None,
    }


def test_changes_made_at_once_still_have_increasing_timestamps(
    drone: FakeDrone, channel: FakeChannel
) -> None:
    for charge in range(20):
        drone.set_battery(charge)

    stamps = [m["ts"] for m in channel.messages()]

    assert stamps == sorted(set(stamps))


def test_a_value_the_contract_forbids_fails_the_call_and_sends_nothing(
    drone: FakeDrone, channel: FakeChannel, radio: DroneRadio
) -> None:
    before = len(channel.sent)

    with pytest.raises(ValueError, match="less than or equal to 100"):
        drone.set_battery(101)
    with pytest.raises((ValueError, EncodeError)):
        drone.raise_alert("ON_FIRE")

    assert len(channel.sent) == before
    radio.check()  # the caller's mistake: the radio goes on
    drone.set_battery(50)


# --- how it answers -----------------------------------------------------------------------


def test_an_unscripted_command_is_acked_under_its_correlation_id(
    drone: FakeDrone, channel: FakeChannel
) -> None:
    command = _arm()

    channel.deliver(command)
    received = drone.wait_for_command("ARM")

    (ack,) = channel.messages("ACK")  # already out when the wait returns
    assert ack["payload"] == {"command_msg_id": command.msg_id, "command_type": "ARM"}
    assert ack["correlation_id"] == received.correlation_id == CORRELATION_ID


def test_a_command_scripted_with_a_nack_is_refused_with_its_reason(
    drone: FakeDrone, channel: FakeChannel
) -> None:
    drone.on_command("ARM", reply=Nack("BATTERY_TOO_LOW", detail="too low"))

    channel.deliver(_arm())
    drone.wait_for_command("ARM")

    (nack,) = channel.messages("NACK")
    assert (nack["payload"]["reason"], nack["payload"]["detail"]) == ("BATTERY_TOO_LOW", "too low")
    assert channel.messages("ACK") == []


def test_an_unknown_nack_reason_fails_where_it_is_scripted() -> None:
    with pytest.raises(ValueError, match="NOT_A_REASON"):
        Nack("NOT_A_REASON")


def test_a_command_scripted_with_no_reply_is_answered_only_when_the_test_decides(
    drone: FakeDrone, channel: FakeChannel
) -> None:
    drone.on_command("ARM", reply=NoReply())
    channel.deliver(_arm())
    received = drone.wait_for_command("ARM")
    assert channel.messages("ACK") + channel.messages("NACK") == []

    drone.reply(received, Ack())

    assert len(channel.messages("ACK")) == 1


def test_a_delayed_reply_is_sent_later_by_the_radio_itself(
    drone: FakeDrone, channel: FakeChannel
) -> None:
    drone.on_command("ARM", reply=Ack(delay_s=0.05))

    channel.deliver(_arm())
    drone.wait_for_command("ARM")

    assert len(channel.wait_for_messages("ACK", 1)) == 1
    assert any(w is not None and 0 < w <= 0.05 for w in channel.waits)  # it blocked until due


def test_a_redelivered_command_gets_the_same_answer_and_is_received_once(
    drone: FakeDrone, channel: FakeChannel
) -> None:
    command = _arm()
    channel.deliver(command)
    drone.wait_for_command("ARM")
    drone.on_command("ARM", reply=Nack("INVALID_STATE"))

    channel.deliver(command)

    channel.wait_for_messages("ACK", 2)
    assert channel.messages("NACK") == []


def test_each_drone_of_a_radio_gets_only_its_own_commands(
    radio: DroneRadio, channel: FakeChannel
) -> None:
    first, second = _drone(radio, "e1-d901"), _drone(radio, "e1-d902")
    first.power_on()
    second.power_on()

    channel.deliver(_arm("e1-d902"))
    second.wait_for_command("ARM")

    assert channel.bound == ["e1-d901", "e1-d902"]
    assert [m["drone_id"] for m in channel.messages("ACK")] == ["e1-d902"]
    with pytest.raises(WaitTimeout, match="e1-d901 to receive ARM"):
        first.wait_for_command("ARM", timeout=0.01)


# --- heartbeats and the thread ------------------------------------------------------------


def test_heartbeats_go_on_by_themselves_until_the_drone_is_powered_off(
    radio: DroneRadio, channel: FakeChannel
) -> None:
    fake = _drone(radio, period=0.01)
    fake.power_on()
    channel.wait_for_messages("HEARTBEAT", 4)

    fake.power_off()
    after = len(channel.messages("HEARTBEAT"))
    # Several periods pass on the radio's own schedule.
    later = threading.Event()
    radio.call(lambda: radio.after(0.05, later.set))
    assert later.wait(TIMEOUT)

    assert len(channel.messages("HEARTBEAT")) == after
    assert channel.bound == []


def test_the_contracts_heartbeat_period_is_the_default() -> None:
    assert HEARTBEAT_PERIOD_S == 1.0


def test_the_radio_blocks_until_its_next_job_and_without_limit_when_it_has_none(
    channel: FakeChannel, radio: DroneRadio
) -> None:
    radio.call(lambda: None)
    assert channel.waits[0] is None

    _drone(radio, period=30).power_on()
    radio.call(lambda: None)

    assert channel.waits[-1] is not None
    assert 29 < channel.waits[-1] <= 30
    assert len(channel.waits) <= 4, "it woke without a reason: it is polling"


def test_a_job_that_fell_behind_runs_once_and_keeps_its_grid(channel: FakeChannel) -> None:
    now = [100.0]
    radio = DroneRadio(channel, timeout=TIMEOUT, redact=str, clock=lambda: now[0])
    radio.start()
    runs: list[float] = []
    radio.call(lambda: radio.every(1.0, lambda: runs.append(now[0])))

    now[0] = 105.5  # five slots were missed
    radio.call(lambda: None)
    radio.call(lambda: None)  # the loop has been round once more
    radio.stop()

    assert runs == [105.5]
    assert channel.waits[-1] == pytest.approx(0.5)  # the next slot is 106.0


def test_stop_ends_the_thread_and_closes_the_channel_and_may_be_repeated(
    channel: FakeChannel, radio: DroneRadio, drone: FakeDrone
) -> None:
    radio.stop()
    radio.stop()

    assert not radio.running
    assert channel.closed.is_set()
    with pytest.raises(RadioError, match="stopped"):
        drone.set_battery(1)


def _lose_the_connection() -> None:
    raise ConnectionError("gone")


# --- failures are never silent ------------------------------------------------------------


def test_a_failure_while_sending_a_heartbeat_ends_waits_and_fails_later_calls_and_stop(
    channel: FakeChannel, radio: DroneRadio
) -> None:
    fake = _drone(radio, period=0.01)
    fake.power_on()
    channel.broken = ConnectionError("lost amqp://u:hunter2@broker")

    # A wait already blocked, or begun after: it ends with the cause, not with a timeout.
    with pytest.raises(MailboxBrokenError, match="radio failed: ConnectionError") as ended:
        fake.wait_for_command("ARM")
    assert "hunter2" not in str(ended.value)

    with pytest.raises(RadioError, match="lost amqp"):
        fake.set_battery(1)
    with pytest.raises(RadioError, match="radio failed"):
        radio.stop()  # what a test that called nothing more would hit at teardown
    assert channel.closed.is_set()


def test_a_command_that_breaks_the_contract_fails_the_radio(
    channel: FakeChannel, radio: DroneRadio, drone: FakeDrone
) -> None:
    def bad_delivery() -> None:
        raise ValueError("not a valid command")

    channel.wake(bad_delivery)

    with pytest.raises(MailboxBrokenError, match="not a valid command"):
        drone.wait_for_command("ARM")
    with pytest.raises(RadioError):
        radio.stop()


def test_a_radio_that_cannot_open_fails_at_once_and_leaves_no_thread(channel: FakeChannel) -> None:
    channel.refuses_to_open = ConnectionError("refused")
    radio = DroneRadio(channel, timeout=TIMEOUT, redact=str)

    with pytest.raises(RadioError, match="refused"):
        radio.start()
    with pytest.raises(RadioError):
        radio.stop()

    assert not radio.running


def test_a_fleet_opens_its_radio_with_the_first_drone_and_its_close_reports_a_failure() -> None:
    channels: list[FakeChannel] = []

    def make_radio() -> DroneRadio:
        channels.append(FakeChannel())
        return DroneRadio(channels[-1], timeout=TIMEOUT, redact=str)

    fleet = FakeFleet(make_radio, lambda registered, radio: _drone(radio, registered.id))
    assert channels == []

    fakes = [
        fleet.power_on(Drone(id=name, name="n", home=GeoPoint(lat=1, lon=2), state=None), 50)
        for name in ("e1-d901", "e1-d902")
    ]
    (channel,) = channels  # one connection for both
    channel.wake(_lose_the_connection)
    with pytest.raises(MailboxBrokenError):
        fakes[0].wait_for_command("ARM")

    with pytest.raises(RadioError, match="gone"):
        fleet.close()
    with pytest.raises(RuntimeError, match="closed"):
        fleet.power_on(Mock(), 50)


def test_a_fleet_without_drones_closes_without_a_broker() -> None:
    make_radio = Mock()

    FakeFleet(make_radio, Mock()).close()

    make_radio.assert_not_called()
