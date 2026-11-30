"""A drone a test plays itself: instant, exact and still end to end.

It speaks to the stack as a real drone does, through the contract's messages on the broker, so
everything behind the interface is the real thing: ingestor, database, Redis, API, Socket.IO
and the page. Only the drone is replaced. It has no physics: nothing happens by itself except
the heartbeat, which it sends for as long as it is on, so the link watchdog sees it alive.

Acting is not observing. Each method returns once the broker has the message; wait for what
the system makes of it with ``expect``, an event listener or the ``Waiter``. As the contract
says, an ACK only means accepted: it changes nothing, so a test that wants the drone to be
armed or flying says so (``set_flight_state``, ``fly_to``).

All of a drone's state belongs to its radio's thread (``radio.py``).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Final

from pydantic import BaseModel
from skyhaul_contracts.codec import Codec
from skyhaul_contracts.message import Message
from skyhaul_contracts.types import (
    AlertCode,
    AlertSeverity,
    CommandType,
    FlightState,
    MessageType,
    MissionState,
    NackReason,
)
from skyhaul_contracts.v1 import (
    AckPayload,
    AlertPayload,
    BatteryPayload,
    HeartbeatPayload,
    MissionStatusPayload,
    NackPayload,
    PositionPayload,
)

from tests.infra.api.models import Drone
from tests.infra.api.models import GeoPoint as Point
from tests.infra.drones.radio import DroneRadio, Job
from tests.infra.drones.replies import Ack, Nack, NoReply, ReceivedCommand, Reply
from tests.infra.events.mailbox import Mailbox

HEARTBEAT_PERIOD_S: Final = 1.0
"""The contract's: HEARTBEAT every second."""
CRUISE_ALTITUDE_M: Final = 15.0
FULL_CHARGE_PCT: Final = 100.0
FLIGHT_S_PER_PCT: Final = 12
"""For ``est_remaining_s`` only: about 20 minutes on a full battery."""
MAX_COMMANDS: Final = 100
_SEVERITY: Final = {
    AlertCode.LOW_BATTERY: AlertSeverity.WARNING,
    AlertCode.CRITICAL_BATTERY: AlertSeverity.CRITICAL,
    AlertCode.GEOFENCE_BREACH: AlertSeverity.WARNING,
    AlertCode.LINK_RESTORED: AlertSeverity.INFO,
}


def _utc_now() -> datetime:
    return datetime.now(UTC)


class FakeDrone:
    def __init__(
        self,
        drone: Drone,
        radio: DroneRadio,
        codec: Codec,
        *,
        redact: Callable[[str], str],
        command_timeout: float,
        clock: Callable[[], datetime] = _utc_now,
        heartbeat_period_s: float = HEARTBEAT_PERIOD_S,
    ) -> None:
        """``drone`` is the registered drone this plays. ``command_timeout`` is how long
        ``wait_for_command`` waits."""
        self.drone = drone
        self._radio = radio
        self._codec = codec
        self._command_timeout = command_timeout
        self._clock = clock
        self._heartbeat_period_s = heartbeat_period_s
        self._commands: Mailbox[ReceivedCommand] = Mailbox(
            capacity=MAX_COMMANDS, redact=redact, summarize=ReceivedCommand.summary
        )
        self._scripts: dict[CommandType, Reply] = {}
        self._seen: dict[str, tuple[ReceivedCommand, Reply]] = {}
        self._flight_state = FlightState.LANDED
        self._heartbeat: Job | None = None
        self._powered_at = clock()
        self._last_ts = datetime.min.replace(tzinfo=UTC)

    @property
    def id(self) -> str:
        return self.drone.id

    @property
    def name(self) -> str:
        return self.drone.name

    @property
    def home(self) -> Point:
        return self.drone.home

    # -- what the drone does ---------------------------------------------------------------

    def power_on(self, *, battery_pct: float = FULL_CHARGE_PCT) -> None:
        """Landed, listening for its commands, and sending a heartbeat from now on."""

        def on() -> None:
            self._radio.tune_in(self)  # first: it listens before the system hears of it
            self._send_heartbeat()
            self._send_battery(battery_pct)
            self._heartbeat = self._radio.every(self._heartbeat_period_s, self._send_heartbeat)

        self._radio.call(on)

    def power_off(self) -> None:
        """No more heartbeats and no more commands. The system notices the silence by
        itself (``LINK_LOST``)."""

        def off() -> None:
            if self._heartbeat is not None:
                self._heartbeat.cancel()
                self._heartbeat = None
            self._radio.tune_out(self)

        self._radio.call(off)

    def set_battery(self, charge_pct: float) -> None:
        self._radio.call(lambda: self._send_battery(charge_pct))

    def set_flight_state(self, state: FlightState | str) -> None:
        """Said at once in a heartbeat, and in every one after it. Armed unless landed."""

        def change() -> None:
            self._flight_state = FlightState(state)
            self._send_heartbeat()

        self._radio.call(change)

    def fly_to(self, point: Point, *, altitude_m: float = CRUISE_ALTITUDE_M) -> None:
        """No physics: the drone is at ``point`` at once, hovering there."""

        def arrive() -> None:
            self._flight_state = FlightState.HOVERING
            self._send_heartbeat()
            self._send(
                MessageType.POSITION,
                PositionPayload(
                    lat=float(point.lat),
                    lon=float(point.lon),
                    altitude_m=float(altitude_m),
                    heading_deg=0.0,
                    ground_speed_mps=0.0,
                    target=None,
                ),
            )

        self._radio.call(arrive)

    def raise_alert(
        self,
        code: AlertCode | str,
        *,
        severity: AlertSeverity | str | None = None,
        message: str | None = None,
        value: float | None = None,
    ) -> None:
        """Any alert, whatever the drone's state. The severity follows the code unless
        given."""
        alert = AlertCode(code)
        payload = AlertPayload(
            code=alert,
            severity=_SEVERITY[alert] if severity is None else AlertSeverity(severity),
            message=message or f"fake drone: {alert.value}",
            value=None if value is None else float(value),
        )
        self._radio.call(lambda: self._send(MessageType.ALERT, payload))

    def report_mission(
        self,
        start: ReceivedCommand,
        state: MissionState | str,
        *,
        waypoints_reached: int = 0,
    ) -> None:
        """What the drone says about the mission ``start`` (the ``START_MISSION`` it
        received) asked for. Progress follows the waypoints reached."""
        if start.type != CommandType.START_MISSION.value:
            raise ValueError(f"a mission is reported from its START_MISSION, not {start.type}")
        total = len(start.payload["waypoints"])
        payload = MissionStatusPayload(
            mission_id=start.payload["mission_id"],
            state=MissionState(state),
            waypoint_index=waypoints_reached,
            waypoints_total=total,
            progress_pct=100.0 * waypoints_reached / total,
        )
        self._radio.call(
            lambda: self._send(MessageType.MISSION_STATUS, payload, start.correlation_id)
        )

    # -- commands --------------------------------------------------------------------------

    def on_command(self, command_type: CommandType | str, *, reply: Reply) -> None:
        """How every ``command_type`` from now on is answered. Unscripted commands are
        ACKed."""
        scripted = CommandType(command_type)
        self._radio.call(lambda: self._scripts.__setitem__(scripted, reply))

    def wait_for_command(
        self, command_type: CommandType | str, *, timeout: float | None = None
    ) -> ReceivedCommand:
        """The first ``command_type`` this drone received, already or within the event
        timeout. By then an immediate reply has been sent."""
        wanted = CommandType(command_type).value
        return self._commands.wait_for(
            lambda command: command.type == wanted,
            description=f"{self.id} to receive {wanted}",
            timeout=self._command_timeout if timeout is None else timeout,
        )

    def reply(self, command: ReceivedCommand, reply: Ack | Nack) -> None:
        """Answer a command now, for one scripted with ``NoReply``: an answer that comes
        when the test decides."""
        self._radio.call(lambda: self._answer(command, reply))

    # -- on the radio's thread -------------------------------------------------------------

    def receive(self, message: Message[BaseModel]) -> None:
        command = ReceivedCommand(
            message.type.value,
            message.msg_id,
            message.correlation_id,
            message.payload.model_dump(mode="json", exclude_defaults=True),
        )
        if seen := self._seen.get(command.msg_id):
            # Delivery is at least once (ADR 0006): the same answer again, applied once.
            self._answer(*seen)
            return
        reply = self._scripts.get(CommandType(command.type), Ack())
        self._seen[command.msg_id] = (command, reply)
        self._answer(command, reply)
        # After the answer: whoever waits for the command knows an immediate one is out.
        self._commands.put(command)

    def radio_failed(self, problem: str) -> None:
        self._commands.fail(problem)

    def _answer(self, command: ReceivedCommand, reply: Reply) -> None:
        if isinstance(reply, NoReply):
            return
        if reply.delay_s > 0:
            self._radio.after(reply.delay_s, lambda: self._send_reply(command, reply))
        else:
            self._send_reply(command, reply)

    def _send_reply(self, command: ReceivedCommand, reply: Ack | Nack) -> None:
        command_type = CommandType(command.type)
        if isinstance(reply, Nack):
            refusal = NackPayload(
                command_msg_id=command.msg_id,
                command_type=command_type.value,
                reason=NackReason(reply.reason),
                detail=reply.detail,
            )
            self._send(MessageType.NACK, refusal, command.correlation_id)
        else:
            accepted = AckPayload(command_msg_id=command.msg_id, command_type=command_type)
            self._send(MessageType.ACK, accepted, command.correlation_id)

    def _send_heartbeat(self) -> None:
        self._send(
            MessageType.HEARTBEAT,
            HeartbeatPayload(
                flight_state=self._flight_state,
                armed=self._flight_state is not FlightState.LANDED,
                uptime_s=max(0, int((self._clock() - self._powered_at).total_seconds())),
            ),
        )

    def _send_battery(self, charge_pct: float) -> None:
        self._send(
            MessageType.BATTERY,
            BatteryPayload(
                charge_pct=float(charge_pct),
                est_remaining_s=max(0, int(charge_pct * FLIGHT_S_PER_PCT)),
            ),
        )

    def _send(
        self, kind: MessageType, payload: BaseModel, correlation_id: str | None = None
    ) -> None:
        message = self._codec.new(kind, self.id, payload, correlation_id, ts=self._next_ts())
        self._radio.send(message)

    def _next_ts(self) -> datetime:
        """Later than the last one by at least the wire's millisecond: the ingestor keeps
        the newer of two states, so two changes in one millisecond would lose the second."""
        self._last_ts = max(self._clock(), self._last_ts + timedelta(milliseconds=1))
        return self._last_ts
