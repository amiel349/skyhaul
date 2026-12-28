"""All fleet tables (docs/architecture/m2-design.md, section 3). Single organization.

``drones``, ``missions``, ``alerts`` and ``commands`` carry a ``namespace`` (ADR 0019): the
drone id prefix, computed by Postgres from ``drone_id``, so no code (and no request body)
ever sets it. The API filters visitor queries by it in ``skyhaul_api.tenancy``.

Enum values equal the OpenAPI contract enums of the same name. Changing a model needs a new
Alembic revision; ``alembic check`` in CI fails on drift.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any, ClassVar

from skyhaul_contracts.topology import DRONE_ID_RE
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Computed,
    DateTime,
    Enum,
    ForeignKey,
    Identity,
    Index,
    LargeBinary,
    MetaData,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import CITEXT, INET, JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# Stable constraint names, so migrations can refer to them.
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

DRONE_ID_SQL_PATTERN = f"^{DRONE_ID_RE.pattern}$"
# A simulator namespace (ADR 0009); drone ids are ``<namespace>-dNNN``.
NAMESPACE_SQL_PATTERN = "^[a-z0-9]{1,16}$"
# A sandbox namespace (ADR 0019): ``sb`` plus 10 lowercase base32 characters.
SANDBOX_NAMESPACE_SQL_PATTERN = "^sb[a-z2-7]{10}$"


class Role(StrEnum):
    ADMIN = "admin"
    DISPATCHER = "dispatcher"
    VIEWER = "viewer"
    # A public-demo user scoped to their sandbox namespace (ADR 0019). Never assigned by an
    # admin: the user schemas take the staff roles only.
    VISITOR = "visitor"


class CommandStatus(StrEnum):
    PENDING = "PENDING"
    SENT = "SENT"
    ACKED = "ACKED"
    NACKED = "NACKED"
    TIMED_OUT = "TIMED_OUT"
    FAILED = "FAILED"


class MissionState(StrEnum):
    """The contract's ``MissionLifecycleState``."""

    PLANNED = "PLANNED"
    DISPATCHING = "DISPATCHING"
    ACTIVE = "ACTIVE"
    COMPLETED = "COMPLETED"
    ABORTED = "ABORTED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class AlertCode(StrEnum):
    """The contract's ``FleetAlertCode``: the drone AlertCode plus the derived LINK_LOST and
    MISSION_FAILED, which no drone sends."""

    LOW_BATTERY = "LOW_BATTERY"
    CRITICAL_BATTERY = "CRITICAL_BATTERY"
    GEOFENCE_BREACH = "GEOFENCE_BREACH"
    LINK_RESTORED = "LINK_RESTORED"
    LINK_LOST = "LINK_LOST"
    MISSION_FAILED = "MISSION_FAILED"


class AlertSeverity(StrEnum):
    INFO = "INFO"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"


class AlertSource(StrEnum):
    DRONE = "DRONE"
    DERIVED = "DERIVED"


class SandboxState(StrEnum):
    """The contract's ``SandboxState`` (ADR 0019)."""

    STARTING = "STARTING"
    RUNNING = "RUNNING"
    STOPPING = "STOPPING"
    STOPPED = "STOPPED"
    FAILED = "FAILED"


LIVE_SANDBOX_STATES: frozenset[SandboxState] = frozenset(
    {SandboxState.STARTING, SandboxState.RUNNING, SandboxState.STOPPING}
)
"""Non-terminal: at most one per user (``uq_sandboxes_live_user``), counted for capacity."""


class SandboxError(StrEnum):
    """The contract's ``SandboxError``: a fixed code, never simulator text."""

    HEARTBEAT_TIMEOUT = "heartbeat_timeout"
    SIMULATOR_ERROR = "simulator_error"
    OPERATION_TIMEOUT = "operation_timeout"
    IDLE_EXPIRED = "idle_expired"
    SIMULATOR_LOST = "simulator_lost"


FAILED_SANDBOX_ERRORS: frozenset[SandboxError] = frozenset(
    {SandboxError.HEARTBEAT_TIMEOUT, SandboxError.SIMULATOR_ERROR, SandboxError.OPERATION_TIMEOUT}
)
"""A stop that carries one of these ends FAILED; any other stop ends STOPPED."""


def _enum(cls: type[StrEnum], name: str) -> Enum:
    return Enum(cls, name=name, values_callable=lambda members: [m.value for m in members])


def _created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


def _namespace(drone_id_column: str) -> Mapped[str]:
    """The drone id prefix, generated (stored) by Postgres: never written by code."""
    return mapped_column(Computed(f"split_part({drone_id_column}, '-', 1)", persisted=True))


def _namespace_rules(table: str) -> tuple[CheckConstraint, Index]:
    return (
        CheckConstraint(f"namespace ~ '{NAMESPACE_SQL_PATTERN}'", name="namespace"),
        Index(f"ix_{table}_namespace", "namespace"),
    )


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    type_annotation_map: ClassVar[dict[Any, Any]] = {
        uuid.UUID: UUID(as_uuid=True),
        datetime: DateTime(timezone=True),
        str: Text(),
        dict[str, Any]: JSONB(),
    }


class User(Base):
    """A staff user, or a visitor of the public demo (ADR 0019): a visitor has a synthetic
    ``@visitor.invalid`` address and no password, and is the only kind of user that is ever
    deleted (migration 0009 enforces both)."""

    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "password_hash IS NOT NULL OR role = 'visitor'", name="password_or_visitor"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(CITEXT(), unique=True)
    password_hash: Mapped[str | None]
    role: Mapped[Role] = mapped_column(_enum(Role, "user_role"))
    is_active: Mapped[bool] = mapped_column(server_default=text("true"))
    created_at: Mapped[datetime] = _created_at()


class Drone(Base):
    """A registered drone. The id is global and never reused: delete is soft (``deleted_at``)."""

    __tablename__ = "drones"
    __table_args__ = (
        CheckConstraint(f"id ~ '{DRONE_ID_SQL_PATTERN}'", name="drone_id"),
        *_namespace_rules("drones"),
    )

    id: Mapped[str] = mapped_column(primary_key=True)
    namespace: Mapped[str] = _namespace("id")
    name: Mapped[str]
    home_lat: Mapped[float]
    home_lon: Mapped[float]
    created_at: Mapped[datetime] = _created_at()
    deleted_at: Mapped[datetime | None]


class Mission(Base):
    __tablename__ = "missions"
    __table_args__ = (
        # One live mission per drone.
        Index(
            "uq_missions_live_drone",
            "drone_id",
            unique=True,
            postgresql_where=text("state IN ('DISPATCHING', 'ACTIVE')"),
        ),
        Index("ix_missions_state_created_at", "state", text("created_at DESC")),
        UniqueConstraint("created_by", "idempotency_key"),
        *_namespace_rules("missions"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    drone_id: Mapped[str] = mapped_column(ForeignKey("drones.id"))
    namespace: Mapped[str] = _namespace("drone_id")
    state: Mapped[MissionState] = mapped_column(_enum(MissionState, "mission_state"))
    waypoints: Mapped[list[dict[str, Any]]] = mapped_column(JSONB())
    correlation_id: Mapped[uuid.UUID]
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = _created_at()
    started_at: Mapped[datetime | None]
    ended_at: Mapped[datetime | None]
    failure_reason: Mapped[str | None]
    # Progress from the drone's latest MISSION_STATUS; null until the first one.
    waypoint_index: Mapped[int | None]
    progress_pct: Mapped[float | None]
    idempotency_key: Mapped[str | None]
    # Optional label up to NAME_MAX characters; the UI shows a computed title when null.
    name: Mapped[str | None]
    # Removal is soft, only for PLANNED and finished missions: a removed row is never
    # returned or pushed (ADR 0023). Never live, so the live-drone index ignores it.
    deleted_at: Mapped[datetime | None]
    deleted_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))


class MissionEvent(Base):
    __tablename__ = "mission_events"
    __table_args__ = (Index("ix_mission_events_mission_id_ts", "mission_id", "ts"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    mission_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("missions.id"))
    ts: Mapped[datetime]
    kind: Mapped[str]
    data: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))


class Command(Base):
    """One command message. ``id`` is the envelope ``msg_id``."""

    __tablename__ = "commands"
    __table_args__ = (
        UniqueConstraint("requested_by", "idempotency_key"),
        # The sweeper scans only commands waiting for a reply or for the broker confirm.
        Index("ix_commands_sent_at_sent", "sent_at", postgresql_where=text("status = 'SENT'")),
        Index(
            "ix_commands_created_at_pending",
            "created_at",
            postgresql_where=text("status = 'PENDING'"),
        ),
        *_namespace_rules("commands"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    drone_id: Mapped[str] = mapped_column(ForeignKey("drones.id"))
    namespace: Mapped[str] = _namespace("drone_id")
    mission_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("missions.id"))
    type: Mapped[str]
    payload: Mapped[dict[str, Any]]
    correlation_id: Mapped[uuid.UUID]
    status: Mapped[CommandStatus] = mapped_column(_enum(CommandStatus, "command_status"))
    nack_reason: Mapped[str | None]
    nack_detail: Mapped[str | None]
    late: Mapped[bool] = mapped_column(server_default=text("false"))
    requested_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    idempotency_key: Mapped[str | None]
    created_at: Mapped[datetime] = _created_at()
    sent_at: Mapped[datetime | None]
    replied_at: Mapped[datetime | None]


class Alert(Base):
    __tablename__ = "alerts"
    __table_args__ = (
        # One open derived state alert (LINK_LOST) per drone and code. An alert derived from
        # one event (MISSION_FAILED) has a msg_id of its own and is not limited here.
        Index(
            "uq_alerts_open_derived",
            "drone_id",
            "code",
            unique=True,
            postgresql_where=text("source = 'DERIVED' AND msg_id IS NULL AND cleared_at IS NULL"),
        ),
        # Lists and bulk removal read live rows only (ADR 0020).
        Index(
            "ix_alerts_live_cleared_at_raised_at",
            "cleared_at",
            text("raised_at DESC"),
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index(
            "ix_alerts_live_drone_id_raised_at",
            "drone_id",
            text("raised_at DESC"),
            text("id DESC"),
            postgresql_where=text("deleted_at IS NULL"),
        ),
        *_namespace_rules("alerts"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    drone_id: Mapped[str] = mapped_column(ForeignKey("drones.id"))
    namespace: Mapped[str] = _namespace("drone_id")
    code: Mapped[AlertCode] = mapped_column(_enum(AlertCode, "alert_code"))
    severity: Mapped[AlertSeverity] = mapped_column(_enum(AlertSeverity, "alert_severity"))
    message: Mapped[str]
    value: Mapped[float | None]
    source: Mapped[AlertSource] = mapped_column(_enum(AlertSource, "alert_source"))
    msg_id: Mapped[uuid.UUID | None] = mapped_column(unique=True)
    raised_at: Mapped[datetime]
    acknowledged_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    acknowledged_at: Mapped[datetime | None]
    cleared_at: Mapped[datetime | None]
    # Removal is shared and soft: a removed row is never returned or pushed (ADR 0020).
    deleted_at: Mapped[datetime | None]
    deleted_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))


class Telemetry(Base):
    """Stored telemetry (ADR 0012). No foreign key: the ingestor filters unregistered drones
    and retention deletes in bulk."""

    __tablename__ = "telemetry"
    __table_args__ = (
        Index("ix_telemetry_drone_id_type_ts", "drone_id", "type", text("ts DESC")),
        # Retention deletes by ts alone; without this every batch scans the table.
        Index("ix_telemetry_ts", "ts"),
    )

    msg_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    drone_id: Mapped[str]
    type: Mapped[str]
    ts: Mapped[datetime]
    received_at: Mapped[datetime] = mapped_column(server_default=func.now())
    # Null for drone-initiated telemetry (HEARTBEAT, BATTERY, ALERT) per the contracts.
    correlation_id: Mapped[uuid.UUID | None]
    payload: Mapped[dict[str, Any]]


class AuditEntry(Base):
    """Insert-only audit trail. ``data`` never holds secrets or addresses. ``ip`` is cleared
    after 90 days by ``audit_log_clear_old_ips()`` (migration 0014), the only change any
    service may cause to a row."""

    __tablename__ = "audit_log"
    __table_args__ = (
        Index("ix_audit_log_ts", text("ts DESC")),
        # The rows whose ip is still to be cleared, for that function (migration 0014).
        Index("ix_audit_log_ip_ts", "ts", postgresql_where=text("ip IS NOT NULL")),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    # Null for a failed login with an unknown email, and once a visitor actor is pruned.
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    action: Mapped[str]
    target_type: Mapped[str | None]
    target_id: Mapped[str | None]
    outcome: Mapped[str]
    ip: Mapped[str | None] = mapped_column(INET())
    ts: Mapped[datetime] = mapped_column(server_default=func.now())
    data: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))


class Sandbox(Base):
    """A visitor's simulation (ADR 0019). State changes only by conditional update
    (``skyhaul_fleet_core.transitions.SANDBOX_TRANSITIONS``). The row is written before any
    simulator call, so no sandbox namespace exists in the simulator without a row."""

    __tablename__ = "sandboxes"
    __table_args__ = (
        # One non-terminal sandbox per user.
        Index(
            "uq_sandboxes_live_user",
            "user_id",
            unique=True,
            postgresql_where=text("state IN ('STARTING', 'RUNNING', 'STOPPING')"),
        ),
        Index("ix_sandboxes_state_last_activity_at", "state", "last_activity_at"),
        Index("ix_sandboxes_user_id_created_at", "user_id", text("created_at DESC")),
        CheckConstraint(f"namespace ~ '{SANDBOX_NAMESPACE_SQL_PATTERN}'", name="namespace"),
        CheckConstraint("drone_count BETWEEN 1 AND 10", name="drone_count"),
        CheckConstraint(
            "error IS NULL OR error IN ("
            + ", ".join(f"'{code.value}'" for code in SandboxError)
            + ")",
            name="error",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    # A visitor's terminal sandboxes go with the user when it is pruned.
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    namespace: Mapped[str] = mapped_column(unique=True)
    state: Mapped[SandboxState] = mapped_column(_enum(SandboxState, "sandbox_state"))
    drone_count: Mapped[int]
    # ``positions`` (one point per drone, resolved at start) and ``patrols``.
    options: Mapped[dict[str, Any]]
    created_at: Mapped[datetime] = _created_at()
    last_activity_at: Mapped[datetime] = _created_at()
    state_changed_at: Mapped[datetime] = _created_at()
    error: Mapped[str | None]


class RefreshToken(Base):
    """One refresh token of a session family (ADR 0018). Only hashes are stored."""

    __tablename__ = "refresh_tokens"
    __table_args__ = (
        Index("ix_refresh_tokens_family_id", "family_id"),
        Index("ix_refresh_tokens_user_id", "user_id"),
        Index("ix_refresh_tokens_expires_at", "expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    family_id: Mapped[uuid.UUID]
    token_hash: Mapped[bytes] = mapped_column(LargeBinary(), unique=True)
    csrf_hash: Mapped[bytes] = mapped_column(LargeBinary())
    issued_at: Mapped[datetime]
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None]
    revoked_at: Mapped[datetime | None]
    replaced_by: Mapped[uuid.UUID | None]


FEEDBACK_MESSAGE_MAX = 1000
COPILOT_MODES = ("simple", "gemini")


class Feedback(Base):
    """What a user of the demo thought (issue 230). It holds no user id, email, IP or token:
    the row outlives a pruned visitor and holds no personal data of ours, apart from what a
    sender types into the message. The reaper deletes rows older than 90 days."""

    __tablename__ = "feedback"
    __table_args__ = (
        Index("ix_feedback_created_at", text("created_at DESC")),
        CheckConstraint("rating IS NULL OR rating BETWEEN 1 AND 5", name="rating"),
        CheckConstraint(
            f"message IS NULL OR char_length(message) BETWEEN 1 AND {FEEDBACK_MESSAGE_MAX}",
            name="message",
        ),
        CheckConstraint("rating IS NOT NULL OR message IS NOT NULL", name="not_empty"),
        CheckConstraint(
            "copilot_mode IS NULL OR copilot_mode IN ("
            + ", ".join(f"'{mode}'" for mode in COPILOT_MODES)
            + ")",
            name="copilot_mode",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    created_at: Mapped[datetime] = _created_at()
    rating: Mapped[int | None]
    message: Mapped[str | None]
    # Context the app attaches, and the sender's role as the server knows it.
    role: Mapped[str]
    route: Mapped[str | None]
    app_version: Mapped[str | None]
    copilot_mode: Mapped[str | None]
    sandbox_state: Mapped[str | None]
