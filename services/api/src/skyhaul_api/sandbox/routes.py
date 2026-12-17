"""``GET``, ``POST`` and ``DELETE /sandbox`` and ``POST /sandbox/faults``: the caller's own
simulation (ADR 0019).

All four need ``sandbox:use`` (visitors and, since #111, admins) and answer 404 ``not_found``
while sandboxes are off. Each acts on the sandbox the caller owns, found by user id, never on
another user's. The owner's sandbox is also the only one whose drones they can see.

The body of ``POST /sandbox`` is checked here, positions against the demo area, before
anything reaches the manager: no caller value goes to the simulator unvalidated. A fault
passes only the drone (found in the caller's scope, then checked against their own RUNNING
sandbox) and the action, which picks one fixed simulator body.
"""

from __future__ import annotations

from typing import Any, Final

from flask import Response, current_app, jsonify
from flask_smorest import Blueprint
from marshmallow import RAISE, Schema, ValidationError, fields, validate, validates_schema
from skyhaul_contracts.topology import DRONE_ID_RE
from skyhaul_fleet_core.models import Role

from skyhaul_api.audit.service import record
from skyhaul_api.auth.guard import principal
from skyhaul_api.auth.permissions import Permission, require, sandbox_only
from skyhaul_api.client_ip import client_ip
from skyhaul_api.database import db
from skyhaul_api.drones.routes import GeoPointSchema, live_drone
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
from skyhaul_api.sandbox.challenge import TOKEN_MAX, Challenge
from skyhaul_api.sandbox.control import FaultAction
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
    challenge_token = fields.String(validate=validate.Length(1, TOKEN_MAX))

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
        "The caller's own most recent sandbox, in any state (a STOPPED or FAILED one until "
        "they start the next); never another user's, for an admin either. 404 when they never "
        "started one. Like every authenticated request of a sandbox:use holder (visitor or "
        "admin) it counts as activity and moves idle_expires_at (recorded at most every "
        "30 s), unless it carries X-Skyhaul-Automatic: 1. 404 not_found when sandboxes are "
        "off (SANDBOX_ENABLED=false). ADR 0019."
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


@blp.route("/sandbox/challenge", methods=["GET"])
@blp.doc(
    operationId="getSandboxChallenge",
    summary="The human check a visitor's start needs",
    description=(
        "The public Cloudflare Turnstile site key the web runs before it starts a visitor's "
        "sandbox; the token it gets goes in POST /sandbox as challenge_token. 404 not_found "
        "when the check is off (no TURNSTILE_SITE_KEY: local, CI and E2E) or sandboxes are "
        "off. Staff get it too but are never checked. Issue #314."
    ),
    parameters=[REQUEST_ID_PARAMETER],
    responses=error_doc(*PROTECTED_ERRORS, 404),
    **SANDBOX_USE,
)
@blp.response(200, schema_ref("SandboxChallenge"), description="OK", headers=REQUEST_ID_HEADERS)
@require(Permission.SANDBOX_USE)
@sandbox_only
def get_sandbox_challenge() -> Response:
    challenge = _challenge()
    if challenge is None:
        raise ApiError(404, "not_found", "The resource does not exist.")
    return jsonify({"site_key": challenge.site_key})


@blp.route("/sandbox", methods=["POST"])
@blp.doc(
    operationId="startSandbox",
    summary="Start a new simulation (and end the current one)",
    description=(
        "Inserts the sandbox as STARTING with a new namespace and answers at once; the drones "
        "are spawned in the background and sandbox.updated reports RUNNING or FAILED. A "
        "RUNNING sandbox of the caller is stopped first (New simulation); its namespace is "
        "never reused and a visitor's sockets are disconnected so they rejoin the new room "
        "(an admin's are moved into it). An admin's sandbox has the same caps, "
        "but no hourly or daily start allowance. "
        "409 sandbox_active while one is STARTING or STOPPING. 422 when positions does not "
        "have drone_count points or a point is outside contracts/geo/demo-area.v1.json. 429 "
        "sandbox_daily_limit (10 per client ip per day) or rate_limited (5 per hour per "
        "user). 503 sandbox_capacity when the drones of all sandboxes would exceed "
        "SANDBOX_MAX_DRONES_TOTAL (40). 404 not_found when sandboxes are off "
        "(SANDBOX_ENABLED=false). With the human check on (GET /sandbox/challenge is 200), a "
        "visitor's start needs challenge_token: 403 challenge_failed when it is missing or "
        "Cloudflare rejects it, 503 challenge_unavailable when Cloudflare cannot be asked; "
        "nothing starts either way; after 10 refused checks a minute from one address, 429 "
        "rate_limited. Staff are not checked. ADR 0019, issue #314."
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
    challenge = _challenge()
    if challenge is not None and principal().role is Role.VISITOR:
        challenge.verify(body.get("challenge_token"), client_ip())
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
        "Moves the caller's own STARTING, RUNNING or STOPPING sandbox to STOPPING and answers "
        "at once; sandbox.updated reports STOPPED. A stop during a start wins. Never another "
        "user's sandbox, for an admin either. 204 when the caller has no sandbox in those "
        "states. 404 not_found when sandboxes are off "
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


class SandboxFaultSchema(Schema):
    """``SandboxFault``: a drone and an action, nothing else (no duration, factor or count)."""

    class Meta:
        unknown = RAISE

    drone_id = fields.String(
        required=True,
        validate=validate.Regexp(rf"^{DRONE_ID_RE.pattern}\Z", error="Not a drone id."),
    )
    action = fields.Enum(FaultAction, required=True)


@blp.route("/sandbox/faults", methods=["POST"])
@blp.doc(
    operationId="injectSandboxFault",
    summary="Break one of your drones on purpose (fixed fault actions)",
    description=(
        "The drone must belong to the caller's own RUNNING sandbox, else 404 (for an admin "
        "too). Each action is a fixed "
        "simulator fault chosen by the server; no value from the request reaches the "
        "simulator. The effect shows up as telemetry, alerts and NACKs. 422 for an unknown "
        "action. Rate limit 6/min per sandbox (rate_limited). Audited as sandbox.fault with "
        "the action only. 404 not_found when sandboxes are off. ADR 0019."
    ),
    parameters=[REQUEST_ID_PARAMETER],
    requestBody=json_body("SandboxFault"),
    responses=error_doc(*PROTECTED_ERRORS, 404, *BODY_ERRORS),
    **SANDBOX_USE,
)
@blp.response(202, description="Accepted: the simulator took the fault", headers=REQUEST_ID_HEADERS)
@require(Permission.SANDBOX_USE)
@sandbox_only
def inject_sandbox_fault() -> Response:
    manager = _manager()
    body = load_body(SandboxFaultSchema())
    action: FaultAction = body["action"]
    # Another sandbox's drone is 404 here for everyone; an admin also sees the fleet outside
    # the sandboxes, so the manager's own-RUNNING-sandbox check is what limits them (#111).
    drone = live_drone(body["drone_id"])
    user_id = principal().user.id
    manager.inject_fault(user_id, drone.id, action)
    session = db()
    record(
        session,
        action="sandbox.fault",
        outcome="success",
        actor=user_id,
        target_type="drone",
        target_id=drone.id,
        data={"action": action.value},
    )
    session.commit()
    return Response(status=202)


def _manager() -> SandboxManager:
    """The manager, or 404 while sandboxes are off (the path then looks unknown)."""
    manager: SandboxManager | None = current_app.extensions.get(SANDBOX_KEY)
    if manager is None or not current_app.extensions["skyhaul.config"].sandbox_enabled:
        raise _not_found()
    return manager


def _not_found() -> ApiError:
    return ApiError(404, "not_found", "The resource does not exist.")


def _challenge() -> Challenge | None:
    config = current_app.extensions["skyhaul.config"]
    if not config.turnstile_secret_key:
        return None
    return Challenge(
        config.turnstile_site_key, config.turnstile_secret_key, config.turnstile_verify_url
    )
