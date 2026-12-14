"""The contract's ``Mission``, ``MissionEvent`` and ``Alert`` shapes, shared by the API
(responses) and the ingestor (``mission.updated`` and ``alert.*`` events), the mission and
link timeouts (m2-design section 8), ``live_alerts()``, the one query base that hides
removed alerts, and ``raise_mission_failed``, the derived MISSION_FAILED alert (#283).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import datetime
from typing import Any, Final

from sqlalchemy import Select, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from skyhaul_fleet_core.models import (
    Alert,
    AlertCode,
    AlertSeverity,
    AlertSource,
    Mission,
    MissionEvent,
    MissionState,
)

MISSION_DISPATCH_TIMEOUT_S: Final = 60
"""A DISPATCHING mission without ACTIVE for this long after its launch becomes FAILED."""

LINK_LOSS_AFTER_S: Final = 5
"""A watched drone without a HEARTBEAT for this long gets a derived LINK_LOST alert."""

MISSION_UPDATED: Final = "mission.updated"
MISSION_REMOVED: Final = "mission.removed"
ALERT_RAISED: Final = "alert.raised"
ALERT_UPDATED: Final = "alert.updated"
ALERT_REMOVED: Final = "alert.removed"

FAILURE_REASON_MAX: Final = 256
NAME_MAX: Final = 80
ALERT_MESSAGE_MAX: Final = 256

MISSION_FAILED_KEY: Final = uuid.UUID("5f0b8c47-3c1e-4e0b-9a51-6d1b0f6a2c83")
"""The uuid5 namespace of MISSION_FAILED alert keys: one ``msg_id`` per mission."""


def failure_reason(text: str) -> str:
    """Plain text data within the contract's 256 characters."""
    return text[:FAILURE_REASON_MAX]


def live_alerts() -> Select[Alert]:
    """Alerts that are not removed. Every alert read goes through here; only removal itself
    looks at removed rows (ADR 0020)."""
    return select(Alert).where(Alert.deleted_at.is_(None))


def raise_mission_failed(
    session: Session, missions: Iterable[Mission], raised_at: datetime
) -> list[Alert]:
    """One WARNING MISSION_FAILED alert per FAILED mission, keyed on the mission (its
    ``msg_id`` is a uuid5 of the mission id), so a failure seen twice raises nothing more.
    Returns the new alerts, to push as ``alert.raised``. Not committed."""
    rows = [_mission_failed_row(m, raised_at) for m in missions if m.state is MissionState.FAILED]
    if not rows:
        return []
    statement = (
        insert(Alert)
        .values(rows)
        .on_conflict_do_nothing(index_elements=["msg_id"])
        .returning(Alert)
    )
    return list(session.scalars(statement))


def _mission_failed_row(mission: Mission, raised_at: datetime) -> dict[str, Any]:
    if mission.name:
        title = f"Mission {mission.name}"
    else:
        count = len(mission.waypoints)
        title = f"Mission of {count} {'stop' if count == 1 else 'stops'}"
    reason = mission.failure_reason or "no reason given"
    return {
        "msg_id": uuid.uuid5(MISSION_FAILED_KEY, str(mission.id)),
        "drone_id": mission.drone_id,
        "code": AlertCode.MISSION_FAILED,
        "severity": AlertSeverity.WARNING,
        # Plain text data: the name is the dispatcher's, the reason may be the drone's.
        "message": f"{title} failed: {reason}"[:ALERT_MESSAGE_MAX],
        "value": None,
        "source": AlertSource.DERIVED,
        "raised_at": raised_at,
    }


def live_missions() -> Select[Mission]:
    """Missions that are not removed. Every mission read goes through here; only removal
    itself looks at removed rows (ADR 0023)."""
    return select(Mission).where(Mission.deleted_at.is_(None))


def mission_json(mission: Mission) -> dict[str, Any]:
    return {
        "id": str(mission.id),
        "drone_id": mission.drone_id,
        "name": mission.name,
        "state": mission.state.value,
        "waypoints": mission.waypoints,
        "correlation_id": str(mission.correlation_id),
        "created_by": str(mission.created_by),
        "created_at": _iso(mission.created_at),
        "started_at": _iso(mission.started_at),
        "ended_at": _iso(mission.ended_at),
        "failure_reason": mission.failure_reason,
        "waypoint_index": mission.waypoint_index,
        "progress_pct": mission.progress_pct,
    }


def mission_event_json(event: MissionEvent) -> dict[str, Any]:
    return {
        "id": event.id,
        "mission_id": str(event.mission_id),
        "ts": _iso(event.ts),
        "kind": event.kind,
        "data": event.data,
    }


def alert_json(alert: Alert) -> dict[str, Any]:
    return {
        "id": str(alert.id),
        "drone_id": alert.drone_id,
        "code": alert.code.value,
        "severity": alert.severity.value,
        "message": alert.message,
        "value": alert.value,
        "source": alert.source.value,
        "raised_at": _iso(alert.raised_at),
        "acknowledged_by": str(alert.acknowledged_by) if alert.acknowledged_by else None,
        "acknowledged_at": _iso(alert.acknowledged_at),
        "cleared_at": _iso(alert.cleared_at),
    }


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None
