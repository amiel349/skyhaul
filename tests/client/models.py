"""The parts of the API's responses that tests read (contracts/openapi/fleet-api.v1.json).

Extra fields are ignored: the response shapes are proven by the contract tests, not here.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Final

from pydantic import BaseModel, ConfigDict, SecretStr


class StaffRole(StrEnum):
    ADMIN = "admin"
    DISPATCHER = "dispatcher"
    VIEWER = "viewer"


class CommandStatus(StrEnum):
    PENDING = "PENDING"
    SENT = "SENT"
    ACKED = "ACKED"
    NACKED = "NACKED"
    TIMED_OUT = "TIMED_OUT"
    FAILED = "FAILED"


FINAL_COMMAND_STATUSES: Final = frozenset(
    {CommandStatus.ACKED, CommandStatus.NACKED, CommandStatus.TIMED_OUT, CommandStatus.FAILED}
)


class MissionState(StrEnum):
    PLANNED = "PLANNED"
    DISPATCHING = "DISPATCHING"
    ACTIVE = "ACTIVE"
    COMPLETED = "COMPLETED"
    ABORTED = "ABORTED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class SandboxState(StrEnum):
    STARTING = "STARTING"
    RUNNING = "RUNNING"
    STOPPING = "STOPPING"
    STOPPED = "STOPPED"
    FAILED = "FAILED"


class ApiModel(BaseModel):
    # A validation error must not quote the response: a login response holds a token.
    model_config = ConfigDict(frozen=True, extra="ignore", hide_input_in_errors=True)


class Health(ApiModel):
    """``/healthz``: nothing but its status (the contract allows no other field)."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    status: str


class ReadinessChecks(ApiModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    db: bool
    redis: bool
    publisher: bool


class Readiness(ApiModel):
    """``/readyz``: ``ready`` or ``not_ready``, and which dependency answered."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    status: str
    checks: ReadinessChecks


class User(ApiModel):
    id: str
    email: str
    role: str
    is_active: bool


class UserPage(ApiModel):
    items: tuple[User, ...]
    next_cursor: str | None


class AuditRecord(ApiModel):
    """One audit log entry. ``data`` never holds a secret (the contract says so; the tests
    check it)."""

    id: int
    actor_user_id: str | None
    action: str
    target_type: str | None
    target_id: str | None
    outcome: str
    data: dict[str, object]


class AuditPage(ApiModel):
    """One page of the audit log, newest first."""

    items: tuple[AuditRecord, ...]
    next_cursor: str | None


class SessionResult(ApiModel):
    """What a sign-in, a visitor's start and a refresh answer with. No other field is allowed:
    the refresh token travels only in its cookie."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    access_token: SecretStr
    token_type: str
    expires_in: int
    user: User
    csrf_token: SecretStr


class GeoPoint(ApiModel):
    lat: float
    lon: float


class DroneState(ApiModel):
    flight_state: str | None
    armed: bool | None
    battery_pct: float | None = None
    position: GeoPoint | None = None
    est_remaining_s: float | None


class Drone(ApiModel):
    id: str
    name: str
    home: GeoPoint
    state: DroneState | None


class DronePage(ApiModel):
    items: tuple[Drone, ...]
    next_cursor: str | None


class TelemetryRecord(ApiModel):
    msg_id: str
    drone_id: str
    type: str
    ts: datetime
    received_at: datetime
    correlation_id: str | None
    payload: dict[str, object]


class TelemetryPage(ApiModel):
    """One page of a drone's stored telemetry, newest first."""

    items: tuple[TelemetryRecord, ...]
    next_cursor: str | None


class Command(ApiModel):
    id: str
    drone_id: str
    type: str
    status: CommandStatus
    nack_reason: str | None
    correlation_id: str
    requested_by: str
    mission_id: str | None


class CommandPage(ApiModel):
    items: tuple[Command, ...]
    next_cursor: str | None


class FlyToDispatch(ApiModel):
    """The commands one fly-to sent, in order: ARM, TAKEOFF, GOTO."""

    commands: tuple[Command, ...]


class Waypoint(ApiModel):
    lat: float
    lon: float
    altitude_m: float


class Mission(ApiModel):
    id: str
    drone_id: str
    state: MissionState
    waypoints: tuple[Waypoint, ...]
    progress_pct: float | None
    failure_reason: str | None
    created_by: str
    created_at: datetime
    correlation_id: str
    name: str | None = None


class MissionEvent(ApiModel):
    """One entry of a mission's history. The Logs page addresses its rows by ``id``."""

    id: int
    ts: datetime
    """When the event happened, as its writer stamped it. The history is ordered by it, then by
    ``id``."""
    kind: str
    data: dict[str, object]
    """What changed, by kind (a ``renamed`` event: ``{"name": ...}``)."""


class MissionEventPage(ApiModel):
    items: tuple[MissionEvent, ...]
    next_cursor: str | None


class MissionDispatch(ApiModel):
    """What creating, starting or aborting a mission answers with."""

    mission: Mission


class MissionPage(ApiModel):
    """One page of missions, newest first."""

    items: tuple[Mission, ...]
    next_cursor: str | None


class Alert(ApiModel):
    id: str
    drone_id: str
    code: str
    severity: str
    message: str
    value: float | None
    source: str
    acknowledged_by: str | None
    acknowledged_at: str | None
    cleared_at: str | None


class AlertPage(ApiModel):
    """One page of alerts, newest first."""

    items: tuple[Alert, ...]
    next_cursor: str | None


class AlertRemoval(ApiModel):
    """How many alerts one bulk removal took, and whether more matched than its cap."""

    removed: int
    capped: bool


class AlertCount(ApiModel):
    """A bulk removal's dry run: how many alerts it would take, and whether more matched."""

    matched: int
    capped: bool


class SandboxChallenge(ApiModel):
    site_key: str


class Sandbox(ApiModel):
    """A visitor's own simulation. The server names its namespace; no test ever does."""

    namespace: str
    state: SandboxState
    drone_count: int
    drone_ids: tuple[str, ...]
    patrols: bool
    idle_expires_at: datetime | None
    """RUNNING only: when the run stops unless its owner makes a request first."""
    error: str | None
    """Why the run ended when its owner did not end it (``heartbeat_timeout``)."""


class CommandLogEntry(ApiModel):
    """One command in the command log (ADR 0024): no payload. Any field the contract does not
    name fails the parse, as the contract allows none."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    id: str
    drone_id: str
    namespace: str
    mission_id: str | None
    type: str
    status: CommandStatus
    correlation_id: str
    nack_reason: str | None
    nack_detail: str | None
    late: bool
    requested_by: str
    created_at: datetime
    sent_at: datetime | None
    replied_at: datetime | None
    duration_ms: int | None


class CommandLogPage(ApiModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    items: tuple[CommandLogEntry, ...]
    next_cursor: str | None


class MissionEventLogEntry(ApiModel):
    """One mission event in the mission event log (ADR 0024), with its mission's name, drone
    and namespace. Any field the contract does not name fails the parse."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    id: int
    mission_id: str
    mission_name: str | None
    drone_id: str
    namespace: str
    ts: datetime
    kind: str
    data: dict[str, object]


class MissionEventLogPage(ApiModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    items: tuple[MissionEventLogEntry, ...]
    next_cursor: str | None


class FeedbackContext(ApiModel):
    """Where the app was when the feedback was sent. Nothing else is accepted (the contract
    allows no other field), so a field that identified the sender would fail the parse."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    route: str | None
    app_version: str | None
    copilot_mode: str | None
    sandbox_state: str | None


class Feedback(ApiModel):
    """One stored feedback (issue 230): what the sender gave and their role, nothing more. As
    in the contract, any other field (a user id, an email) fails the parse."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    id: str
    created_at: datetime
    rating: int | None
    message: str | None
    role: str
    context: FeedbackContext


class FeedbackPage(ApiModel):
    items: tuple[Feedback, ...]
    next_cursor: str | None
