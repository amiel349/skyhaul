"""``GET``, ``POST`` and ``DELETE /sandbox``: a visitor's own simulation (ADR 0019).

All three need ``sandbox:use`` (visitors only) and answer 404 ``not_found`` while sandboxes
are off. The body of ``POST`` is checked here, positions against the demo area, before
anything reaches the manager: no visitor value goes to the simulator unvalidated.
"""

from __future__ import annotations

from typing import Any, Final

from flask import Response, current_app, jsonify
from flask_smorest import Blueprint
from marshmallow import RAISE, Schema, ValidationError, fields, validate, validates_schema

from skyhaul_api.auth.guard import principal
from skyhaul_api.auth.permissions import Permission, require, sandbox_only
from skyhaul_api.drones.routes import GeoPointSchema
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
from skyhaul_api.sandbox import SANDBOX_KEY
from skyhaul_api.sandbox.area import DemoArea
from skyhaul_api.sandbox.manager import SandboxManager, StartOptions, sandbox_json
from skyhaul_api.validation import load_body

blp = Blueprint("sandbox", __name__)

SANDBOX_USE: Final = {"x-permission": Permission.SANDBOX_USE.value}
MAX_DRONES: Final = 10


class JsonBoolean(fields.Field[bool]):
    """``true`` or ``false`` only (marshmallow's Boolean also takes 1, "yes", ...)."""

    def _deserialize(self, value: Any, attr: str | None, data: Any, **kwargs: Any) -> bool:
        if value is True or value is False:
            return bool(value)
        raise ValidationError("Not a valid boolean.")


class JsonInteger(fields.Integer):
    """An integer only: no string, float or boolean."""

    def _deserialize(self, value: Any, attr: str | None, data: Any, **kwargs: Any) -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValidationError("Not a valid integer.")
        return value


class SandboxStartSchema(Schema):
    class Meta:
        unknown = RAISE

    drone_count = JsonInteger(load_default=5, validate=validate.Range(1, MAX_DRONES))
    positions = fields.List(
        fields.Nested(GeoPointSchema), validate=validate.Length(min=1, max=MAX_DRONES)
    )
    patrols = JsonBoolean(load_default=False)

    def __init__(self, area: DemoArea) -> None:
        super().__init__()
        self.area = area

    @validates_schema
    def _positions_fit(self, data: dict[str, Any], **_kwargs: Any) -> None:
        positions = data.get("positions")
        if positions is None:
            return
        if len(positions) != data["drone_count"]:
            raise ValidationError("Must have one point per drone.", "positions")
        if not all(self.area.contains(point) for point in positions):
            raise ValidationError("Every point must be inside the demo area.", "positions")


@blp.route("/sandbox", methods=["GET"])
@blp.doc(
    operationId="getSandbox",
    summary="The caller's current sandbox",
    description=(
        "The visitor's most recent sandbox, in any state (a STOPPED or FAILED one until they "
        "start the next). 404 when they never started one. Like every authenticated visitor "
        "request it counts as activity and moves idle_expires_at (recorded at most every "
        "30 s). 404 not_found when sandboxes are off (SANDBOX_ENABLED=false). ADR 0019."
    ),
    parameters=[REQUEST_ID_PARAMETER],
    responses=error_doc(*PROTECTED_ERRORS, 404),
    **SANDBOX_USE,
)
@blp.response(200, schema_ref("Sandbox"), description="OK", headers=REQUEST_ID_HEADERS)
@require(Permission.SANDBOX_USE)
@sandbox_only
def get_sandbox() -> Response:
    manager = _manager()
    sandbox = manager.latest(principal().user.id)
    if sandbox is None:
        raise _not_found()
    return jsonify(sandbox_json(sandbox, manager.idle_s))


@blp.route("/sandbox", methods=["POST"])
@blp.doc(
    operationId="startSandbox",
    summary="Start a new simulation (and end the current one)",
    description=(
        "Inserts the sandbox as STARTING with a new namespace and answers at once; the drones "
        "are spawned in the background and sandbox.updated reports RUNNING or FAILED. A "
        "RUNNING sandbox of the caller is stopped first (New simulation); its namespace is "
        "never reused and the caller's sockets are disconnected so they rejoin the new room. "
        "409 sandbox_active while one is STARTING or STOPPING. 422 when positions does not "
        "have drone_count points or a point is outside contracts/geo/demo-area.v1.json. 429 "
        "sandbox_daily_limit (10 per client ip per day) or rate_limited (5 per hour per "
        "user). 503 sandbox_capacity when the drones of all sandboxes would exceed "
        "SANDBOX_MAX_DRONES_TOTAL (40). 404 not_found when sandboxes are off "
        "(SANDBOX_ENABLED=false). ADR 0019."
    ),
    parameters=[REQUEST_ID_PARAMETER],
    requestBody=json_body("SandboxStart"),
    responses=error_doc(*PROTECTED_ERRORS, *BODY_ERRORS, 404, 409, 503),
    **SANDBOX_USE,
)
@blp.response(
    202,
    schema_ref("Sandbox"),
    description="Accepted: the new sandbox, STARTING",
    headers=REQUEST_ID_HEADERS,
)
@require(Permission.SANDBOX_USE)
@sandbox_only
def start_sandbox() -> Response:
    manager = _manager()
    body = load_body(SandboxStartSchema(manager.area))
    options = StartOptions(body["drone_count"], body.get("positions"), body["patrols"])
    sandbox = manager.start(principal().user.id, options)
    response = jsonify(sandbox_json(sandbox, manager.idle_s))
    response.status_code = 202
    return response


@blp.route("/sandbox", methods=["DELETE"])
@blp.doc(
    operationId="stopSandbox",
    summary="Stop the current simulation (idempotent)",
    description=(
        "Moves a STARTING, RUNNING or STOPPING sandbox to STOPPING and answers at once; "
        "sandbox.updated reports STOPPED. A stop during a start wins. 204 when the caller has "
        "no sandbox in those states. 404 not_found when sandboxes are off "
        "(SANDBOX_ENABLED=false). ADR 0019."
    ),
    parameters=[REQUEST_ID_PARAMETER],
    responses={"204": {"description": "Nothing to stop"}, **error_doc(*PROTECTED_ERRORS, 404)},
    **SANDBOX_USE,
)
@blp.response(
    202,
    schema_ref("Sandbox"),
    description="Accepted: the sandbox, STOPPING",
    headers=REQUEST_ID_HEADERS,
)
@require(Permission.SANDBOX_USE)
@sandbox_only
def stop_sandbox() -> Response:
    manager = _manager()
    sandbox = manager.stop(principal().user.id)
    if sandbox is None:
        return Response(status=204)
    response = jsonify(sandbox_json(sandbox, manager.idle_s))
    response.status_code = 202
    return response


def _manager() -> SandboxManager:
    """The manager, or 404 while sandboxes are off (the path then looks unknown)."""
    manager: SandboxManager | None = current_app.extensions.get(SANDBOX_KEY)
    if manager is None or not current_app.extensions["skyhaul.config"].sandbox_enabled:
        raise _not_found()
    return manager


def _not_found() -> ApiError:
    return ApiError(404, "not_found", "The resource does not exist.")
