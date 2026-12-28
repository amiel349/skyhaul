"""The Logs page's reads (ADR 0024): the command log and the mission event log, newest first,
admin only (``logs:read``).

Both read through ``skyhaul_api.tenancy``: staff see every namespace outside the sandboxes
plus their own sandbox, so a filter value of another namespace matches nothing. Events of a
removed mission are never listed (ADR 0023). Command payloads are left out of the list;
``GET /commands/{command_id}`` returns them.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Final

from flask import Response, jsonify
from flask_smorest import Blueprint
from skyhaul_contracts import CommandType
from skyhaul_fleet_core.models import Command, CommandStatus, Mission, MissionEvent
from sqlalchemy import Row, Select
from sqlalchemy.orm import defer

from skyhaul_api.auth.guard import principal
from skyhaul_api.auth.permissions import Permission, require
from skyhaul_api.database import db
from skyhaul_api.openapi import (
    PROTECTED_ERRORS,
    REQUEST_ID_HEADERS,
    REQUEST_ID_PARAMETER,
    error_doc,
    schema_ref,
)
from skyhaul_api.pagination import paginate, paginate_rows
from skyhaul_api.tenancy import Principal, scoped_live_mission_events, scoped_select
from skyhaul_api.validation import choice_arg, drone_id_arg, page_args, time_arg, uuid_arg

blp = Blueprint("logs", __name__)

LOGS_READ = {"x-permission": Permission.LOGS_READ.value}

COMMAND_TYPES: Final = [t.value for t in CommandType]
COMMAND_STATUSES: Final = [s.value for s in CommandStatus]
# The contract's MissionEventKind: what the API and the ingestor write.
EVENT_KINDS: Final = ["created", "state_changed", "command", "status", "renamed"]

SCOPE: Final = (
    "Only the caller's namespaces (ADR 0019): every namespace outside the sandboxes, plus "
    "the caller's own sandbox; a filter value of another namespace matches nothing."
)


def duration_ms(created_at: datetime, replied_at: datetime | None) -> int | None:
    """Milliseconds from the request to the drone's reply, never below 0 (the reply time is
    the ingestor's clock, the request time the database's)."""
    if replied_at is None:
        return None
    return max(0, round((replied_at - created_at).total_seconds() * 1000))


def command_log_query(caller: Principal) -> Select[Command]:
    """The caller's commands without the payload column: the log never shows it, and a
    START_MISSION payload carries every waypoint."""
    return scoped_select(Command, caller).options(defer(Command.payload, raiseload=True))


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def command_log_json(command: Command) -> dict[str, Any]:
    """The contract's ``CommandLogEntry``: the command without its payload."""
    return {
        "id": str(command.id),
        "drone_id": command.drone_id,
        "namespace": command.namespace,
        "mission_id": str(command.mission_id) if command.mission_id else None,
        "type": command.type,
        "status": command.status.value,
        "correlation_id": str(command.correlation_id),
        "nack_reason": command.nack_reason,
        "nack_detail": command.nack_detail,
        "late": bool(command.late),
        "requested_by": str(command.requested_by),
        "created_at": command.created_at.isoformat(),
        "sent_at": _iso(command.sent_at),
        "replied_at": _iso(command.replied_at),
        "duration_ms": duration_ms(command.created_at, command.replied_at),
    }


def event_log_json(row: Row[*tuple[Any, ...]]) -> dict[str, Any]:
    """The contract's ``MissionEventLogEntry``, from a ``scoped_live_mission_events`` row."""
    return {
        "id": row.id,
        "mission_id": str(row.mission_id),
        "mission_name": row.mission_name,
        "drone_id": row.drone_id,
        "namespace": row.namespace,
        "ts": row.ts.isoformat(),
        "kind": row.kind,
        "data": row.data,
    }


@blp.route("/commands", methods=["GET"])
@blp.doc(
    operationId="listCommandLog",
    summary="Command log, newest first",
    description=(
        "Every command the caller may see, newest first by created_at; since and until bound "
        f"created_at. {SCOPE} The payload is left out (ADR 0024)."
    ),
    parameters=[
        REQUEST_ID_PARAMETER,
        "DroneIdQuery",
        "CommandTypeQuery",
        "CommandStatusQuery",
        "Since",
        "Until",
        "Limit",
        "Cursor",
    ],
    responses=error_doc(*PROTECTED_ERRORS),
    **LOGS_READ,
)
@blp.response(200, schema_ref("CommandLogPage"), description="OK", headers=REQUEST_ID_HEADERS)
@require(Permission.LOGS_READ)
def list_command_log() -> Response:
    limit, cursor = page_args()
    statement = command_log_query(principal())
    if (drone_id := drone_id_arg()) is not None:
        statement = statement.where(Command.drone_id == drone_id)
    if (kind := choice_arg("type", COMMAND_TYPES)) is not None:
        statement = statement.where(Command.type == kind)
    if (status := choice_arg("status", COMMAND_STATUSES)) is not None:
        statement = statement.where(Command.status == CommandStatus(status))
    if (since := time_arg("since")) is not None:
        statement = statement.where(Command.created_at >= since)
    if (until := time_arg("until")) is not None:
        statement = statement.where(Command.created_at < until)
    page = paginate(
        db(),
        statement,
        ts_column=Command.created_at,
        id_column=Command.id,
        id_type=uuid.UUID,
        limit=limit,
        cursor=cursor,
    )
    return jsonify(items=[command_log_json(c) for c in page.items], next_cursor=page.next_cursor)


@blp.route("/mission-events", methods=["GET"])
@blp.doc(
    operationId="listMissionEventLog",
    summary="Mission event log, newest first",
    description=(
        "Every mission event the caller may see, newest first by ts; since and until bound ts. "
        f"{SCOPE} Events of removed missions are never listed (ADR 0023)."
    ),
    parameters=[
        REQUEST_ID_PARAMETER,
        "MissionIdQuery",
        "DroneIdQuery",
        "MissionEventKindQuery",
        "Since",
        "Until",
        "Limit",
        "Cursor",
    ],
    responses=error_doc(*PROTECTED_ERRORS),
    **LOGS_READ,
)
@blp.response(200, schema_ref("MissionEventLogPage"), description="OK", headers=REQUEST_ID_HEADERS)
@require(Permission.LOGS_READ)
def list_mission_event_log() -> Response:
    limit, cursor = page_args()
    statement = scoped_live_mission_events(principal())
    if (mission_id := uuid_arg("mission_id")) is not None:
        statement = statement.where(MissionEvent.mission_id == mission_id)
    if (drone_id := drone_id_arg()) is not None:
        statement = statement.where(Mission.drone_id == drone_id)
    if (kind := choice_arg("kind", EVENT_KINDS)) is not None:
        statement = statement.where(MissionEvent.kind == kind)
    if (since := time_arg("since")) is not None:
        statement = statement.where(MissionEvent.ts >= since)
    if (until := time_arg("until")) is not None:
        statement = statement.where(MissionEvent.ts < until)
    page = paginate_rows(
        db(),
        statement,
        ts_column=MissionEvent.ts,
        id_column=MissionEvent.id,
        id_type=int,
        limit=limit,
        cursor=cursor,
    )
    return jsonify(items=[event_log_json(r) for r in page.items], next_cursor=page.next_cursor)
