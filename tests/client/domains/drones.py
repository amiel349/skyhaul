from collections.abc import Mapping

from tests.client.base import ApiBase
from tests.client.models import (
    Command,
    CommandPage,
    Drone,
    DronePage,
    FlyToDispatch,
    GeoPoint,
    TelemetryPage,
)
from tests.client.response import ApiResponse, NoContent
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
    def register(
        self,
        drone_id: str,
        name: str,
        home: GeoPoint,
        *,
        body: Mapping[str, object] | None = None,
    ) -> ApiResponse[Drone]:
        """``body``, when given, is merged over the one built from the arguments: a
        validation test's invalid field (``{"home": {"lat": 0, "lon": 180}}``)."""
        sent = {"id": drone_id, "name": name, "home": home.model_dump(), **(body or {})}
        return self._call(CREATE_DRONE, Drone, body=sent)

    def list(
        self, *, limit: int | None = None, cursor: str | None = None, automatic: bool = False
    ) -> ApiResponse[DronePage]:
        """``automatic`` marks the read as the app's own (a resync after a reconnect), which
        does not count as the caller's activity."""
        query = _query(limit=limit, cursor=cursor)
        headers = {AUTOMATIC_HEADER: "1"} if automatic else None
        return self._call(LIST_DRONES, DronePage, query=query, headers=headers)

    def telemetry(
        self,
        drone_id: str,
        *,
        kind: str | None = None,
        since: str | None = None,
        until: str | None = None,
        limit: int | None = None,
        cursor: str | None = None,
    ) -> ApiResponse[TelemetryPage]:
        """One page of the drone's stored telemetry, newest first. ``kind`` is the message
        type (``POSITION``); ``since`` and ``until`` are RFC 3339 times, sent as given."""
        query = _query(type=kind, since=since, until=until, limit=limit, cursor=cursor)
        return self._call(LIST_TELEMETRY, TelemetryPage, query=query, drone_id=drone_id)

    def get(self, drone_id: str) -> ApiResponse[Drone]:
        return self._call(GET_DRONE, Drone, drone_id=drone_id)

    def remove(self, drone_id: str) -> ApiResponse[NoContent]:
        return self._call(DELETE_DRONE, NoContent, drone_id=drone_id)

    def send(
        self,
        drone_id: str,
        command_type: str,
        payload: Mapping[str, object] | None = None,
        *,
        idempotency_key: str | None = None,
    ) -> ApiResponse[Command]:
        """Returns once the broker has confirmed the command; the drone's reply comes later.
        A repeat with the same ``idempotency_key`` returns the first command."""
        body: dict[str, object] = {"type": command_type}
        if payload is not None:
            body["payload"] = dict(payload)
        headers = None if idempotency_key is None else {"Idempotency-Key": idempotency_key}
        return self._call(SEND_COMMAND, Command, body=body, headers=headers, drone_id=drone_id)

    def fly_to(
        self, drone_id: str, target: GeoPoint, altitude_m: float
    ) -> ApiResponse[FlyToDispatch]:
        """ARM, TAKEOFF and GOTO, broker-confirmed, in that order. Costs three commands of
        the minute's limit."""
        body: dict[str, object] = {**target.model_dump(), "altitude_m": altitude_m}
        return self._call(FLY_TO, FlyToDispatch, body=body, drone_id=drone_id)

    def commands(self, drone_id: str) -> ApiResponse[CommandPage]:
        """The drone's commands, newest first."""
        return self._call(LIST_DRONE_COMMANDS, CommandPage, drone_id=drone_id)


def _query(**values: str | int | None) -> dict[str, str | int]:
    """The query parameters that were given."""
    return {name: value for name, value in values.items() if value is not None}
