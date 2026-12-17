"""The batch buffer and its flush: one DB transaction, then Redis, then ``basic_ack``.

The transaction stores telemetry, applies ACK and NACK replies to their commands and
MISSION_STATUS to missions (forward-only CAS updates, in arrival order), and inserts drone
alerts once per msg_id, then clears the battery alerts a BATTERY message shows recovered
(``battery.py``). Redis then gets the latest state (with the cruise speed of each SET_SPEED
the transaction moved to ACKED) and the ``command.updated``,
``mission.updated``, ``alert.raised`` and ``alert.updated`` events.
Nothing is acked before the commit. A failed flush keeps the batch for the next attempt;
the insert skips stored msg_ids and the Redis writes are idempotent, so a retry is safe.
"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final

from skyhaul_fleet_core.clock import Clock, SystemClock
from skyhaul_fleet_core.commands import COMMAND_UPDATED, command_json
from skyhaul_fleet_core.missions import (
    ALERT_RAISED,
    ALERT_UPDATED,
    MISSION_UPDATED,
    alert_json,
    mission_json,
    raise_mission_failed,
)
from skyhaul_fleet_core.models import Alert, Mission
from sqlalchemy.orm import Session, sessionmaker

from skyhaul_ingestor import store
from skyhaul_ingestor.battery import BATTERY_CODES, Key, OpenBatteryAlerts
from skyhaul_ingestor.handlers import Handled, MissionUpdate, Reply, StateUpdate, cruise_update
from skyhaul_ingestor.logs import log_command_updates
from skyhaul_ingestor.registry import RegistryCache
from skyhaul_ingestor.state import StateWriter

FLUSH_INTERVAL_S: Final = 0.2
FLUSH_MAX_MESSAGES: Final = 500

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Pending:
    tag: int
    drone_id: str
    handled: Handled


@dataclass
class Batch:
    items: list[Pending] = field(default_factory=list)
    started_at: float = 0.0
    # Events of committed changes not yet published; kept if the Redis step fails, because
    # the retried transaction finds the commands already moved and returns none again.
    events: list[dict[str, Any]] = field(default_factory=list)
    # The same for the cruise speeds of committed SET_SPEED ACKs (drone id, state update).
    speeds: list[tuple[str, StateUpdate]] = field(default_factory=list)

    def add(self, item: Pending, now: float) -> None:
        if not self.items:
            self.started_at = now
        self.items.append(item)

    def due(self, now: float) -> bool:
        if not self.items:
            return False
        full = len(self.items) >= FLUSH_MAX_MESSAGES
        return full or now - self.started_at >= FLUSH_INTERVAL_S


class Flusher:
    def __init__(
        self,
        sessions: sessionmaker[Session],
        registry: RegistryCache,
        state: StateWriter,
        counters: Counter[str],
        clock: Clock | None = None,
        on_heartbeats: Callable[[set[str]], None] | None = None,
    ) -> None:
        self._sessions = sessions
        self._registry = registry
        self._state = state
        self._counters = counters
        self._clock = clock or SystemClock()
        # Registered drones that sent a HEARTBEAT in the flushed batch (the link watchdog).
        self._on_heartbeats = on_heartbeats
        self._battery = OpenBatteryAlerts()

    def flush(self, batch: Batch, ack: Callable[[int], None]) -> None:
        """Write and ack ``batch``, then empty it. Raises (and keeps it) if a step fails."""
        drone_ids = {item.drone_id for item in batch.items}
        with self._sessions.begin() as session:
            known = self._registry.registered(
                drone_ids, lambda misses: store.registered_ids(session, misses)
            )
            rows = {
                row["msg_id"]: row
                for item in batch.items
                if item.drone_id in known and (row := item.handled.row) is not None
            }
            inserted = store.insert_telemetry(session, list(rows.values()))
            applied = Counter[str]()
            events, alerts, speeds = self._apply(session, batch, known, applied)
            cleared, open_battery = self._clear_battery(session, batch, known, alerts)
        # Only once committed: a failed flush is retried with the same events and open set.
        log_command_updates(log, events)
        batch.events.extend(events + cleared)
        batch.speeds.extend(speeds)
        self._battery.replace(open_battery)
        updates = [
            (item.drone_id, state)
            for item in batch.items
            if item.drone_id in known and (state := item.handled.state) is not None
        ]
        self._state.write(updates + batch.speeds, self._clock.utcnow())
        self._state.publish(batch.events)
        batch.events.clear()
        batch.speeds.clear()
        ack(batch.items[-1].tag)
        if self._on_heartbeats is not None:
            heard = {i.drone_id for i in batch.items if i.handled.heartbeat and i.drone_id in known}
            self._on_heartbeats(heard)
        unregistered = sum(1 for item in batch.items if item.drone_id not in known)
        replies = sum(1 for item in batch.items if item.handled.reply is not None)
        self._counters.update(
            replies_applied=applied["replies"],
            replies_ignored=replies - applied["replies"],
            mission_status_ignored=applied["mission_status_ignored"],
            alerts_raised=applied["alerts"],
            acked=len(batch.items),
            stored=inserted,
            duplicates=len(rows) - inserted,
            unregistered_drone_messages=unregistered,
        )
        batch.items.clear()

    def _apply(
        self, session: Session, batch: Batch, known: set[str], applied: Counter[str]
    ) -> tuple[list[dict[str, Any]], list[Alert], list[tuple[str, StateUpdate]]]:
        """Apply replies, mission statuses and alerts in arrival order, with one event per
        change. Unknown, duplicate, mismatched or out-of-order messages change nothing.
        Returns the events, the new alerts and the cruise speeds of applied SET_SPEED ACKs."""
        events: list[dict[str, Any]] = []
        speeds: list[tuple[str, StateUpdate]] = []
        for item in batch.items:
            if item.drone_id not in known:
                continue
            handled = item.handled
            if handled.reply is not None:
                events += self._apply_reply(session, handled.reply, applied, speeds)
            if handled.mission is not None:
                events += self._apply_mission(session, handled.mission, applied)
        alerts = store.insert_alerts(
            session,
            [alert for i in batch.items if i.drone_id in known and (alert := i.handled.alert)],
        )
        applied["alerts"] += len(alerts)
        events += [{"event": ALERT_RAISED, "data": alert_json(a)} for a in alerts]
        return events, alerts, speeds

    def _clear_battery(
        self, session: Session, batch: Batch, known: set[str], alerts: list[Alert]
    ) -> tuple[list[dict[str, Any]], dict[Key, datetime]]:
        """Clear the battery alerts this batch shows recovered. Queries only when an open
        one has a recovered reading, plus once to seed after a start. Returns the
        ``alert.updated`` events and the open set to keep after the commit."""
        raised = [((a.drone_id, a.code), a.raised_at) for a in alerts if a.code in BATTERY_CODES]
        if not self._battery.seeded:
            raised += store.open_battery_alerts(session)
        readings = [r for i in batch.items if i.drone_id in known and (r := i.handled.battery)]
        clears, open_battery = self._battery.plan(raised, readings)
        events: list[dict[str, Any]] = []
        for clear in clears:
            cleared = store.clear_battery_alerts(session, clear, self._clock.utcnow())
            events += [{"event": ALERT_UPDATED, "data": alert_json(a)} for a in cleared]
        return events, open_battery

    def _apply_reply(
        self,
        session: Session,
        reply: Reply,
        applied: Counter[str],
        speeds: list[tuple[str, StateUpdate]],
    ) -> list[dict[str, Any]]:
        command = store.apply_reply(session, reply)
        if command is None:
            log.info(
                "reply ignored",
                extra={
                    "correlation_id": reply.correlation_id,
                    "command_msg_id": str(reply.command_id),
                    "drone_id": reply.drone_id,
                },
            )
            return []
        applied["replies"] += 1
        events = [{"event": COMMAND_UPDATED, "data": command_json(command)}]
        if (speed := cruise_update(command, reply)) is not None:
            speeds.append((command.drone_id, speed))
        mission = store.apply_start_reply(session, command)
        if mission is not None:
            events.append({"event": MISSION_UPDATED, "data": mission_json(mission)})
            events += self._mission_failed(session, mission, applied)
        return events

    def _mission_failed(
        self, session: Session, mission: Mission, applied: Counter[str]
    ) -> list[dict[str, Any]]:
        """The MISSION_FAILED alert of a mission this batch moved to FAILED (#283)."""
        alerts = raise_mission_failed(session, [mission], self._clock.utcnow())
        applied["alerts"] += len(alerts)
        return [{"event": ALERT_RAISED, "data": alert_json(a)} for a in alerts]

    def _apply_mission(
        self, session: Session, status: MissionUpdate, applied: Counter[str]
    ) -> list[dict[str, Any]]:
        mission_id = status.mission_id
        mission = None if mission_id is None else store.apply_mission_status(session, status)
        if mission is not None:
            updated = {"event": MISSION_UPDATED, "data": mission_json(mission)}
            return [updated, *self._mission_failed(session, mission, applied)]
        if mission_id is None or not store.mission_of_drone(session, mission_id, status.drone_id):
            applied["mission_status_ignored"] += 1
            log.warning(
                "mission status for an unknown mission or another drone ignored",
                extra={"mission_id": str(status.mission_id), "drone_id": status.drone_id},
            )
        return []
