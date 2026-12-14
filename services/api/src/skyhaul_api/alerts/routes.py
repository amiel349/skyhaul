"""Alerts: drone ALERT messages and the derived LINK_LOST and MISSION_FAILED, listed newest
first, their acknowledgement (who and when; idempotent) and their removal for everyone (soft,
ADR 0020).

Every read goes through ``scoped_live_alerts()``, so a removed alert, or one of another
namespace, is never listed, acked or counted. Only the removal routes look at removed rows,
and they too only within the caller's namespace (``skyhaul_api.tenancy``): scope first, then
the removed check, filter, cap and ``expected``.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, Final

from flask import Response, jsonify, request
from flask_smorest import Blueprint
from marshmallow import (
    RAISE,
    Schema,
    ValidationError,
    fields,
    validate,
    validates_schema,
)
from skyhaul_contracts.topology import DRONE_ID_RE
from skyhaul_fleet_core.missions import ALERT_REMOVED, ALERT_UPDATED, alert_json
from skyhaul_fleet_core.models import Alert, AlertSeverity
from sqlalchemy import Select, func

from skyhaul_api import events
from skyhaul_api.audit.service import record
from skyhaul_api.auth.guard import principal
from skyhaul_api.auth.permissions import Permission, require
from skyhaul_api.database import db
from skyhaul_api.errors import ApiError
from skyhaul_api.openapi import (
    BODY_ERRORS,
    PROTECTED_ERRORS,
    REQUEST_ID_HEADERS,
    REQUEST_ID_PARAMETER,
    error_doc,
    json_body,
    schema_ref,
)
from skyhaul_api.pagination import paginate
from skyhaul_api.tenancy import (
    Principal,
    find_scoped,
    is_staff,
    not_found,
    scoped_live_alerts,
    scoped_update,
)
from skyhaul_api.validation import bool_arg, load_body, page_args

blp = Blueprint("alerts", __name__)

ALERT_READ = {"x-permission": Permission.ALERT_READ.value}
ALERT_ACK = {"x-permission": Permission.ALERT_ACK.value}
ALERT_REMOVE = {"x-permission": Permission.ALERT_REMOVE.value}

BULK_CAP: Final = 500
SEVERITIES: Final = [s.value for s in AlertSeverity]


class AlertFilterSchema(Schema):
    """The contract's ``AlertFilter``: the ``GET /alerts`` filters, as a body."""

    class Meta:
        unknown = RAISE

    drone_id = fields.String(
        validate=validate.Regexp(rf"^{DRONE_ID_RE.pattern}\Z", error="Not a drone id.")
    )
    severity = fields.String(validate=validate.OneOf(SEVERITIES))
    open = fields.Boolean(truthy={True}, falsy={False})


class AlertRemoveSchema(Schema):
    """The contract's ``AlertRemoveRequest``."""

    class Meta:
        unknown = RAISE

    filter = fields.Nested(AlertFilterSchema, required=True)
    all = fields.Boolean(truthy={True}, falsy=set())  # const true
    dry_run = fields.Boolean(truthy={True}, falsy={False}, load_default=False)
    expected = fields.Integer(strict=True, validate=validate.Range(min=0, max=BULK_CAP))

    @validates_schema
    def _all_means_an_empty_filter(self, data: dict[str, Any], **_kwargs: Any) -> None:
        if data.get("all") and data["filter"]:
            raise ValidationError("all: true needs an empty filter.", "all")
        if not data.get("all") and not data["filter"]:
            raise ValidationError("An empty filter needs all: true.", "filter")


def filtered[T](
    statement: Select[T],
    *,
    drone_id: str | None = None,
    severity: str | None = None,
    open: bool | None = None,  # the contract's field name
) -> Select[T]:
    """``statement`` narrowed by every given filter (ANDed); an absent one matches anything."""
    if open is not None:
        statement = statement.where(
            Alert.cleared_at.is_(None) if open else Alert.cleared_at.is_not(None)
        )
    if drone_id is not None:
        statement = statement.where(Alert.drone_id == drone_id)
    if severity is not None:
        statement = statement.where(Alert.severity == AlertSeverity(severity))
    return statement


def severity_arg() -> str | None:
    raw = request.args.get("severity")
    if raw is not None and raw not in SEVERITIES:
        raise ApiError(400, "bad_request", f"severity must be one of {', '.join(SEVERITIES)}.")
    return raw


@blp.route("/alerts", methods=["GET"])
@blp.doc(
    operationId="listAlerts",
    summary="List alerts, newest first",
    description="Removed alerts are never listed (ADR 0020).",
    parameters=[
        REQUEST_ID_PARAMETER,
        "OpenQuery",
        "DroneIdQuery",
        "AlertSeverityQuery",
        "Limit",
        "Cursor",
    ],
    responses=error_doc(*PROTECTED_ERRORS),
    **ALERT_READ,
)
@blp.response(200, schema_ref("AlertPage"), description="OK", headers=REQUEST_ID_HEADERS)
@require(Permission.ALERT_READ)
def list_alerts() -> Response:
    limit, cursor = page_args()
    statement = filtered(
        scoped_live_alerts(principal()),
        drone_id=request.args.get("drone_id"),
        severity=severity_arg(),
        open=bool_arg("open"),
    )
    page = paginate(
        db(),
        statement,
        ts_column=Alert.raised_at,
        id_column=Alert.id,
        id_type=uuid.UUID,
        limit=limit,
        cursor=cursor,
    )
    return jsonify(items=[alert_json(a) for a in page.items], next_cursor=page.next_cursor)


@blp.route("/alerts/<uuid:alert_id>/ack", methods=["POST"])
@blp.doc(
    operationId="ackAlert",
    summary="Acknowledge an alert (idempotent)",
    description="A removed alert is 404 (ADR 0020).",
    parameters=[REQUEST_ID_PARAMETER],
    responses=error_doc(*PROTECTED_ERRORS, 404),
    **ALERT_ACK,
)
@blp.response(200, schema_ref("Alert"), description="OK", headers=REQUEST_ID_HEADERS)
@require(Permission.ALERT_ACK)
def ack_alert(alert_id: uuid.UUID) -> Response:
    session = db()
    caller = principal()
    alert = session.scalar(scoped_live_alerts(caller).where(Alert.id == alert_id).with_for_update())
    if alert is None:
        raise not_found(Alert)
    if alert.acknowledged_at is None:
        user_id = caller.user.id
        alert.acknowledged_by = user_id
        alert.acknowledged_at = datetime.now(UTC)
        record(
            session,
            action="alert.ack",
            outcome="success",
            actor=user_id,
            target_type="alert",
            target_id=str(alert.id),
            data={"drone_id": alert.drone_id, "code": alert.code.value},
        )
        session.commit()
        events.push(ALERT_UPDATED, alert_json(alert))
    return jsonify(alert_json(alert))


@blp.route("/alerts/<uuid:alert_id>", methods=["DELETE"])
@blp.doc(
    operationId="removeAlert",
    summary="Remove an alert for everyone (soft delete; idempotent)",
    description=(
        "The alert is never returned again and alert.removed is sent once. Removing an alert "
        "that is already removed is the same 204, with no second audit entry or event. 404 "
        "means no alert with this id ever existed (ADR 0020)."
    ),
    parameters=[REQUEST_ID_PARAMETER],
    responses=error_doc(*PROTECTED_ERRORS, 404),
    **ALERT_REMOVE,
)
@blp.response(204, description="Removed, or already removed")
@require(Permission.ALERT_REMOVE)
def remove_alert(alert_id: uuid.UUID) -> Response:
    session = db()
    caller = principal()
    user_id = caller.user.id
    # The row lock and READ COMMITTED's re-check give the row to exactly one caller: only
    # that caller writes the audit entry and sends the event.
    removed = session.execute(
        scoped_update(Alert, caller)
        .where(Alert.id == alert_id, Alert.deleted_at.is_(None))
        .values(deleted_at=func.now(), deleted_by=user_id)
        .returning(Alert.drone_id, Alert.code, Alert.namespace)
        .execution_options(synchronize_session=False)
    ).first()
    if removed is None:
        # Removed rows count here, but only the caller's: another namespace's is 404.
        if find_scoped(session, Alert, alert_id, caller) is None:
            raise not_found(Alert)
        return Response(status=204)
    record(
        session,
        action="alert.remove",
        outcome="success",
        actor=user_id,
        target_type="alert",
        target_id=str(alert_id),
        data={"drone_id": removed.drone_id, "code": removed.code.value},
    )
    session.commit()
    push_removed([(alert_id, removed.namespace)])
    return Response(status=204)


def removed_events(removed: list[tuple[uuid.UUID, str]]) -> list[dict[str, Any]]:
    """One ``alert.removed`` payload per namespace, ids in the given order: the socket
    fan-out routes the event by its ``namespace`` (ADR 0019, 0020)."""
    by_namespace: dict[str, list[str]] = {}
    for alert_id, namespace in removed:
        by_namespace.setdefault(namespace, []).append(str(alert_id))
    return [{"ids": ids, "namespace": ns} for ns, ids in by_namespace.items()]


def push_removed(removed: list[tuple[uuid.UUID, str]]) -> None:
    for data in removed_events(removed):
        events.push(ALERT_REMOVED, data)


def removal_candidates(caller: Principal, criteria: dict[str, Any]) -> Select[uuid.UUID]:
    """Ids of the caller's live alerts matching ``criteria``, newest first (the list order),
    one more than the cap so ``capped_ids`` can tell whether more matched."""
    return (
        filtered(scoped_live_alerts(caller).with_only_columns(Alert.id), **criteria)
        .order_by(Alert.raised_at.desc(), Alert.id.desc())
        .limit(BULK_CAP + 1)
    )


def capped_ids(ids: list[uuid.UUID]) -> tuple[list[uuid.UUID], bool]:
    """The first ``BULK_CAP`` of ``ids`` (selected with one extra), and whether more matched."""
    return ids[:BULK_CAP], len(ids) > BULK_CAP


@blp.route("/alerts/remove", methods=["POST"])
@blp.doc(
    operationId="removeAlerts",
    summary="Remove every alert matching a filter, at most 500 per call, or count them (dry_run)",
    description=(
        "Rate limit: 20 calls per minute per user, dry runs included. One audit entry "
        "(alert.remove_bulk) and one alert.removed event per call that removed at least one "
        "alert (ADR 0020)."
    ),
    parameters=[REQUEST_ID_PARAMETER],
    requestBody=json_body("AlertRemoveRequest"),
    responses=error_doc(*PROTECTED_ERRORS, *BODY_ERRORS, 409),
    **ALERT_REMOVE,
)
@blp.response(
    200,
    {"oneOf": [schema_ref("AlertRemoveResult"), schema_ref("AlertRemovePreview")]},
    description="AlertRemoveResult, or AlertRemovePreview when dry_run is true",
    headers=REQUEST_ID_HEADERS,
)
@require(Permission.ALERT_REMOVE)
def remove_alerts() -> Response:
    body = load_body(AlertRemoveSchema())
    criteria: dict[str, Any] = body["filter"]
    session = db()
    caller = principal()
    candidates = removal_candidates(caller, criteria)
    if body["dry_run"]:
        matched, capped = capped_ids(list(session.scalars(candidates)))
        return jsonify(matched=len(matched), capped=capped)

    # Locked, so an alert inserted or changed after this select is never removed here.
    ids, capped = capped_ids(list(session.scalars(candidates.with_for_update())))
    expected = body.get("expected")
    if expected is not None and len(ids) != expected:
        session.rollback()
        raise ApiError(
            409,
            "alerts_changed",
            "The matching alerts changed since the removal was confirmed. Nothing was removed.",
        )
    if not ids:
        return jsonify(removed=0, capped=False)
    user_id = caller.user.id
    removed = session.execute(
        scoped_update(Alert, caller)
        .where(Alert.id.in_(ids))
        .values(deleted_at=func.now(), deleted_by=user_id)
        .returning(Alert.id, Alert.namespace)
        .execution_options(synchronize_session=False)
    )
    namespaces: dict[uuid.UUID, str] = {row.id: row.namespace for row in removed}
    data: dict[str, Any] = {"count": len(ids), "capped": capped}
    data["filter"] = criteria or {"all": True}
    if not is_staff(caller.role):
        data["namespace"] = caller.namespace
    record(session, action="alert.remove_bulk", outcome="success", actor=user_id, data=data)
    session.commit()
    push_removed([(i, namespaces[i]) for i in ids if i in namespaces])
    return jsonify(removed=len(ids), capped=capped)
