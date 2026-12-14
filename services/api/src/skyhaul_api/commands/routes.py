"""Commands: send one to a drone (202 once the broker confirmed it) and read them back.

START_MISSION is refused here (422): missions go only through ``/missions``. The API never
consumes AMQP; the ingestor applies the drone's ACK or NACK.
"""

from __future__ import annotations

import uuid
from functools import cache
from typing import Any, Final

from flask import Response, current_app, jsonify
from flask_smorest import Blueprint
from marshmallow import RAISE, Schema, fields, validate
from psycopg.errors import UniqueViolation
from skyhaul_contracts.codec import Codec
from skyhaul_fleet_core.commands import command_json
from skyhaul_fleet_core.models import Command
from skyhaul_fleet_core.namespaces import SANDBOX_PREFIX
from sqlalchemy.exc import IntegrityError

from skyhaul_api.auth.guard import principal
from skyhaul_api.auth.permissions import Permission, require
from skyhaul_api.commands import service
from skyhaul_api.commands.publisher import CommandPublisher, Outcome
from skyhaul_api.database import db
from skyhaul_api.drones.routes import live_drone, live_states
from skyhaul_api.errors import ApiError
from skyhaul_api.logs import request_id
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
from skyhaul_api.sandbox.area import DemoArea, load_area
from skyhaul_api.tenancy import get_scoped_or_404, scoped_select
from skyhaul_api.validation import idempotency_key, load_body, page_args

blp = Blueprint("commands", __name__)

PUBLISHER_KEY: Final = "skyhaul.publisher"
CODEC_KEY: Final = "skyhaul.codec"

# The contract's DirectCommandType: every command type except START_MISSION.
DIRECT_TYPES: Final = ("ARM", "TAKEOFF", "GOTO", "RETURN_HOME", "LAND", "SET_SPEED")

FLEET_READ = {"x-permission": Permission.FLEET_READ.value}
COMMAND_SEND = {"x-permission": Permission.COMMAND_SEND.value}


class CommandRequestSchema(Schema):
    class Meta:
        unknown = RAISE

    type = fields.String(required=True, validate=validate.OneOf(DIRECT_TYPES))
    payload = fields.Dict(keys=fields.String(), load_default=dict)


@blp.route("/drones/<string:drone_id>/commands", methods=["POST"])
@blp.doc(
    operationId="sendCommand",
    summary="Send a command. 202 means broker-confirmed; the reply arrives as command.updated.",
    parameters=[REQUEST_ID_PARAMETER, "IdempotencyKey"],
    requestBody=json_body("CommandRequest"),
    responses=error_doc(*PROTECTED_ERRORS, *BODY_ERRORS, 404, 409, 503),
    **COMMAND_SEND,
)
@blp.response(
    202,
    schema_ref("Command"),
    description="Accepted and broker-confirmed (status SENT), or an Idempotency-Key replay",
    headers=REQUEST_ID_HEADERS,
)
@require(Permission.COMMAND_SEND)
def send_command(drone_id: str) -> Response:
    drone = live_drone(drone_id)
    body = load_body(CommandRequestSchema())
    key = idempotency_key()
    caller = principal()
    user_id = caller.user.id
    session = db()
    codec: Codec = current_app.extensions[CODEC_KEY]
    if "abort_mission" in body["payload"]:
        # Only a mission's abort ends a mission with a GOTO (#272): it is recorded there.
        raise service.invalid({"payload.abort_mission": ["Abort the mission instead."]})
    message, wire = service.build_message(
        codec, body["type"], drone.id, body["payload"], request_id()
    )
    if key is not None and (existing := service.find_by_key(session, caller, key)) is not None:
        return _accepted(service.replay(existing, message))
    try:
        command = service.store(session, message, user_id=user_id, idempotency_key=key)
    except IntegrityError as exc:
        # A concurrent request with the same key won the insert.
        session.rollback()
        if key is None or not isinstance(exc.orig, UniqueViolation):
            raise
        existing = service.find_by_key(session, caller, key)
        if existing is None:
            # The key is the user's, but its command is in a namespace the caller no longer
            # sees (a visitor's earlier sandbox): a reuse, never a 500.
            raise service.key_reused() from None
        return _accepted(service.replay(existing, message))

    publisher: CommandPublisher = current_app.extensions[PUBLISHER_KEY]
    outcome = service.publish(publisher, message, wire)
    return _accepted(service.finish(session, command, outcome))


class FlyToSchema(Schema):
    """A Go to for a landed drone (#273). The contract checks the ranges (TAKEOFF and GOTO)."""

    class Meta:
        unknown = RAISE

    lat = fields.Float(required=True, allow_nan=False)
    lon = fields.Float(required=True, allow_nan=False)
    altitude_m = fields.Float(required=True, allow_nan=False)
    speed_mps = fields.Float(allow_nan=False)


@cache
def _demo_area() -> DemoArea:
    return load_area()


@blp.route("/drones/<string:drone_id>/fly-to", methods=["POST"])
@blp.doc(
    operationId="flyTo",
    summary="Arm, take off to altitude_m and Go to the point: ARM, TAKEOFF and GOTO in order",
    description=(
        "For a LANDED drone only (409 drone_not_landed otherwise: send Go to). The three "
        "commands are sent in order with one correlation id, as a mission launch is, and the "
        "drone takes them in order: from LANDED, a refusal of one makes the next ones refused "
        "too, each with its own reason. A sandbox drone's target must be inside the demo area, "
        "checked before anything is sent. If the broker confirms only some of them, the 503 "
        "names those in X-Confirmed-Command-Ids, and X-Dispatch-Uncertain says whether the "
        "others may still arrive. Costs three commands of the rate limit."
    ),
    parameters=[REQUEST_ID_PARAMETER],
    requestBody=json_body("FlyTo"),
    responses=error_doc(*PROTECTED_ERRORS, *BODY_ERRORS, 404, 409, 503),
    **COMMAND_SEND,
)
@blp.response(
    202,
    schema_ref("FlyToDispatch"),
    description="All three broker-confirmed (status SENT); the replies arrive as command.updated",
    headers=REQUEST_ID_HEADERS,
)
@require(Permission.COMMAND_SEND)
def fly_to(drone_id: str) -> Response:
    drone = live_drone(drone_id)
    body = load_body(FlyToSchema())
    target = {"lat": body["lat"], "lon": body["lon"]}
    if drone.id.startswith(SANDBOX_PREFIX) and not _demo_area().contains(target):
        # Refused here, or the drone would arm and take off for a GOTO it then refuses.
        raise service.invalid(
            {"lat": ["Outside the demo area."], "lon": ["Outside the demo area."]}
        )
    goto: dict[str, Any] = {**target, "altitude_m": body["altitude_m"]}
    if "speed_mps" in body:
        goto["speed_mps"] = body["speed_mps"]
    codec: Codec = current_app.extensions[CODEC_KEY]
    correlation = request_id()
    try:
        built = [
            service.build_message(codec, kind, drone.id, payload, correlation)
            for kind, payload in (
                ("ARM", {}),
                ("TAKEOFF", {"altitude_m": body["altitude_m"]}),
                ("GOTO", goto),
            )
        ]
    except ApiError as exc:
        # The contract names payload.<field>; this body has the fields at the top.
        fields = {k.removeprefix("payload."): v for k, v in (exc.fields or {}).items()}
        raise service.invalid(fields) from None
    state = live_states([drone.id])[0]
    if state is None or state.get("flight_state") != "LANDED":
        # Off the ground ARM and TAKEOFF are refused but GOTO is not: it would fly while the
        # first command shows as refused. A flying drone takes a plain Go to.
        raise ApiError(409, "drone_not_landed", "Fly-to is for a landed drone: send Go to.")
    session = db()
    user_id = principal().user.id
    stored = [service.store(session, m, user_id=user_id, idempotency_key=None) for m, _ in built]
    publisher: CommandPublisher = current_app.extensions[PUBLISHER_KEY]
    outcomes = service.publish_all(publisher, built)
    sent = [service.settle(session, c, o) for c, o in zip(stored, outcomes, strict=True)]
    if any(o is not Outcome.CONFIRMED for o in outcomes):
        confirmed = [c for c, o in zip(sent, outcomes, strict=True) if o is Outcome.CONFIRMED]
        uncertain = any(o in (Outcome.EXPIRED, Outcome.UNREACHABLE) for o in outcomes)
        raise ApiError(
            503,
            "command_not_sent",
            "The broker did not confirm every fly-to command.",
            headers={
                "X-Confirmed-Command-Ids": ",".join(str(c.id) for c in confirmed),
                "X-Dispatch-Uncertain": "true" if uncertain else "false",
            },
        )
    response = jsonify({"commands": [command_json(c) for c in sent]})
    response.status_code = 202
    return response


@blp.route("/drones/<string:drone_id>/commands", methods=["GET"])
@blp.doc(
    operationId="listDroneCommands",
    summary="Commands sent to a drone, newest first",
    parameters=[REQUEST_ID_PARAMETER, "Limit", "Cursor"],
    responses=error_doc(*PROTECTED_ERRORS, 404),
    **FLEET_READ,
)
@blp.response(200, schema_ref("CommandPage"), description="OK", headers=REQUEST_ID_HEADERS)
@require(Permission.FLEET_READ)
def list_drone_commands(drone_id: str) -> Response:
    drone = live_drone(drone_id)
    limit, cursor = page_args()
    page = paginate(
        db(),
        scoped_select(Command, principal()).where(Command.drone_id == drone.id),
        ts_column=Command.created_at,
        id_column=Command.id,
        id_type=uuid.UUID,
        limit=limit,
        cursor=cursor,
    )
    return jsonify(items=[command_json(c) for c in page.items], next_cursor=page.next_cursor)


@blp.route("/commands/<uuid:command_id>", methods=["GET"])
@blp.doc(
    operationId="getCommand",
    summary="One command",
    parameters=[REQUEST_ID_PARAMETER],
    responses=error_doc(*PROTECTED_ERRORS, 404),
    **FLEET_READ,
)
@blp.response(200, schema_ref("Command"), description="OK", headers=REQUEST_ID_HEADERS)
@require(Permission.FLEET_READ)
def get_command(command_id: uuid.UUID) -> Response:
    command = get_scoped_or_404(db(), Command, command_id, principal())
    return jsonify(command_json(command))


def _accepted(command: Command) -> Response:
    response = jsonify(command_json(command))
    response.status_code = 202
    return response
