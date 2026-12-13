"""``POST /feedback`` (any signed-in user), ``GET /feedback`` and ``DELETE /feedback/{id}``
(admin only): what users of the demo think (issue 230).

A row keeps the rating, the message, the sender's role and the context the app attaches. It
never keeps the user id, email, IP address or token: the limits (``skyhaul_api.ratelimit``)
count senders in Redis, not in the row. The reaper deletes rows after
``skyhaul_api.feedback.store.RETENTION``.
"""

from __future__ import annotations

import uuid
from typing import Any, Final

from flask import Response, jsonify
from flask_smorest import Blueprint
from marshmallow import RAISE, Schema, ValidationError, fields, pre_load, validate, validates_schema
from skyhaul_fleet_core.models import COPILOT_MODES, FEEDBACK_MESSAGE_MAX, Feedback, SandboxState
from sqlalchemy import delete, select

from skyhaul_api.auth.guard import principal
from skyhaul_api.auth.permissions import ANY_USER, Permission, require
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
from skyhaul_api.validation import load_body, page_args

blp = Blueprint("feedback", __name__)

CONTEXT_MAX: Final = 64


class _Integer(fields.Integer):
    """An integer only: no string, float or boolean."""

    def _deserialize(self, value: Any, attr: str | None, data: Any, **kwargs: Any) -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValidationError("Not a valid integer.")
        return value


class _Text(fields.String):
    """A string Postgres can store: a NUL character is refused here with a 422, not by the
    database with a 500 (whose log would then hold the text)."""

    def _deserialize(self, value: Any, attr: str | None, data: Any, **kwargs: Any) -> str:
        text = super()._deserialize(value, attr, data, **kwargs)
        if "\x00" in text:
            raise ValidationError("Must not contain a NUL character.")
        return text


class FeedbackContextSchema(Schema):
    class Meta:
        unknown = RAISE

    route = _Text(validate=validate.Length(1, CONTEXT_MAX))
    app_version = _Text(validate=validate.Length(1, CONTEXT_MAX))
    copilot_mode = fields.String(validate=validate.OneOf(COPILOT_MODES))
    sandbox_state = fields.String(validate=validate.OneOf([s.value for s in SandboxState]))


class FeedbackCreateSchema(Schema):
    class Meta:
        unknown = RAISE

    rating = _Integer(allow_none=True, load_default=None, validate=validate.Range(1, 5))
    message = _Text(
        allow_none=True, load_default=None, validate=validate.Length(max=FEEDBACK_MESSAGE_MAX)
    )
    context = fields.Nested(FeedbackContextSchema, load_default=dict)

    @pre_load
    def _trim(self, data: Any, **_kwargs: Any) -> Any:
        """Spaces around the message are dropped; an all-space message counts as none."""
        if isinstance(data, dict) and isinstance(data.get("message"), str):
            trimmed = data["message"].strip()
            return {**data, "message": trimmed or None}
        return data

    @validates_schema
    def _not_empty(self, data: dict[str, Any], **_kwargs: Any) -> None:
        if data.get("rating") is None and data.get("message") is None:
            raise ValidationError("Give a rating, a message or both.", "message")


def feedback_json(row: Feedback) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "created_at": row.created_at.isoformat(),
        "rating": row.rating,
        "message": row.message,
        "role": row.role,
        "context": {
            "route": row.route,
            "app_version": row.app_version,
            "copilot_mode": row.copilot_mode,
            "sandbox_state": row.sandbox_state,
        },
    }


@blp.route("/feedback", methods=["POST"])
@blp.doc(
    operationId="sendFeedback",
    summary="Send feedback about the demo",
    description=(
        "Any signed-in role. A rating (1-5), a message (up to 1000 characters, trimmed) or "
        "both; context is what the app attaches. The row keeps the sender's role but no user "
        "id, email, IP address or token, and is deleted after 90 days. 429 rate_limited over "
        "3 per hour per user or 10 per day per client ip. Issue 230."
    ),
    parameters=[REQUEST_ID_PARAMETER],
    requestBody=json_body("FeedbackCreate"),
    responses=error_doc(*PROTECTED_ERRORS, *BODY_ERRORS),
    **{"x-permission": ANY_USER},
)
@blp.response(201, schema_ref("Feedback"), description="Stored", headers=REQUEST_ID_HEADERS)
@require()
def send_feedback() -> Response:
    body = load_body(FeedbackCreateSchema())
    context = body["context"]
    row = Feedback(
        rating=body["rating"],
        message=body["message"],
        role=principal().user.role.value,
        route=context.get("route"),
        app_version=context.get("app_version"),
        copilot_mode=context.get("copilot_mode"),
        sandbox_state=context.get("sandbox_state"),
    )
    session = db()
    session.add(row)
    session.commit()
    session.refresh(row)
    response = jsonify(feedback_json(row))
    response.status_code = 201
    return response


@blp.route("/feedback", methods=["GET"])
@blp.doc(
    operationId="listFeedback",
    summary="Feedback, newest first",
    parameters=[REQUEST_ID_PARAMETER, "Limit", "Cursor"],
    responses=error_doc(*PROTECTED_ERRORS),
    **{"x-permission": Permission.FEEDBACK_READ.value},
)
@blp.response(200, schema_ref("FeedbackPage"), description="OK", headers=REQUEST_ID_HEADERS)
@require(Permission.FEEDBACK_READ)
def list_feedback() -> Response:
    limit, cursor = page_args()
    page = paginate(
        db(),
        select(Feedback),
        ts_column=Feedback.created_at,
        id_column=Feedback.id,
        id_type=uuid.UUID,
        limit=limit,
        cursor=cursor,
    )
    return jsonify(items=[feedback_json(f) for f in page.items], next_cursor=page.next_cursor)


@blp.route("/feedback/<uuid:feedback_id>", methods=["DELETE"])
@blp.doc(
    operationId="deleteFeedback",
    summary="Delete one feedback",
    description="Deleted for good. 404 when it does not exist (any more).",
    parameters=[REQUEST_ID_PARAMETER],
    responses=error_doc(*PROTECTED_ERRORS, 404),
    **{"x-permission": Permission.FEEDBACK_DELETE.value},
)
@blp.response(204, description="Deleted")
@require(Permission.FEEDBACK_DELETE)
def delete_feedback(feedback_id: uuid.UUID) -> Response:
    session = db()
    result = session.execute(delete(Feedback).where(Feedback.id == feedback_id))
    session.commit()
    if not getattr(result, "rowcount", 0):
        raise ApiError(404, "not_found", "No such feedback.")
    return Response(status=204)
