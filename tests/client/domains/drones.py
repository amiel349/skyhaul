from collections.abc import Mapping
from typing import Any

from tests.client.answer import Request
from tests.client.base import ApiBase, nothing, operation
from tests.client.models import Command, Drone, DronePage, GeoPoint, TelemetryPage
from tests.client.routes import (
    CREATE_DRONE,
    DELETE_DRONE,
    FLY_TO,
    GET_DRONE,
    LIST_DRONE_COMMANDS,
    LIST_DRONES,
    LIST_TELEMETRY,
    SEND_COMMAND,
)

AUTOMATIC_HEADER = "X-Skyhaul-Automatic"


class DronesApi(ApiBase):
    @operation
    def register(
        self,
        drone_id: str,
        name: str,
        home: GeoPoint,
        *,
        body: Mapping[str, object] | None = None,
    ) -> Request[Drone]:
        """``body``, when given, is merged over the one built from the arguments: a
        validation test's invalid field (``{"home": {"lat": 0, "lon": 180}}``)."""
        sent = {"id": drone_id, "name": name, "home": home.model_dump(), **(body or {})}
        return Request(CREATE_DRONE, Drone.model_validate, frozenset({201}), body=sent)

    @operation
    def list(
        self, *, limit: int | None = None, cursor: str | None = None, automatic: bool = False
    ) -> Request[DronePage]:
        """``automatic`` marks the read as the app's own (a resync after a reconnect), which
        does not count as the caller's activity."""
        query = _query(limit=limit, cursor=cursor)
        headers = {AUTOMATIC_HEADER: "1"} if automatic else None
        return Request(LIST_DRONES, DronePage.model_validate, query=query, headers=headers)

    @operation
    def telemetry(
        self,
        drone_id: str,
        *,
        kind: str | None = None,
        since: str | None = None,
        until: str | None = None,
        limit: int | None = None,
        cursor: str | None = None,
    ) -> Request[TelemetryPage]:
        """One page of the drone's stored telemetry, newest first. ``kind`` is the message
        type (``POSITION``); ``since`` and ``until`` are RFC 3339 times, sent as given."""
        query = _query(type=kind, since=since, until=until, limit=limit, cursor=cursor)
        return Request(
            LIST_TELEMETRY,
            TelemetryPage.model_validate,
            params={"drone_id": drone_id},
            query=query,
        )

    @operation
    def get(self, drone_id: str) -> Request[Drone]:
        return Request(GET_DRONE, Drone.model_validate, params={"drone_id": drone_id})

    @operation
    def remove(self, drone_id: str) -> Request[None]:
        return Request(DELETE_DRONE, nothing, frozenset({204}), params={"drone_id": drone_id})

    @operation
    def send(
        self,
        drone_id: str,
        command_type: str,
        payload: Mapping[str, object] | None = None,
        *,
        idempotency_key: str | None = None,
    ) -> Request[Command]:
        """Returns once the broker has confirmed the command; the drone's reply comes later.
        A repeat with the same ``idempotency_key`` returns the first command."""
        body: dict[str, object] = {"type": command_type}
        if payload is not None:
            body["payload"] = dict(payload)
        headers = None if idempotency_key is None else {"Idempotency-Key": idempotency_key}
        return Request(
            SEND_COMMAND,
            Command.model_validate,
            frozenset({202}),
            params={"drone_id": drone_id},
            body=body,
            headers=headers,
        )

    @operation
    def fly_to(
        self, drone_id: str, target: GeoPoint, altitude_m: float
    ) -> Request[tuple[Command, ...]]:
        """ARM, TAKEOFF and GOTO, broker-confirmed, in that order. Costs three commands of
        the minute's limit."""
        body: dict[str, object] = {**target.model_dump(), "altitude_m": altitude_m}
        return Request(FLY_TO, _sent, frozenset({202}), params={"drone_id": drone_id}, body=body)

    @operation
    def commands(self, drone_id: str) -> Request[tuple[Command, ...]]:
        """The drone's commands, newest first."""
        return Request(LIST_DRONE_COMMANDS, _listed, params={"drone_id": drone_id})


def _sent(body: Any) -> tuple[Command, ...]:
    return tuple(Command.model_validate(item) for item in body["commands"])


def _listed(page: Any) -> tuple[Command, ...]:
    return tuple(Command.model_validate(item) for item in page["items"])


def _query(**values: str | int | None) -> dict[str, str | int]:
    """The query parameters that were given."""
    return {name: value for name, value in values.items() if value is not None}
