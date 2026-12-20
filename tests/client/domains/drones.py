from collections.abc import Mapping

from tests.client.base import ApiBase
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
    def register(
        self,
        drone_id: str,
        name: str,
        home: GeoPoint,
        *,
        body: Mapping[str, object] | None = None,
    ) -> Drone:
        """``body``, when given, is merged over the one built from the arguments: a
        validation test's invalid field (``{"home": {"lat": 0, "lon": 180}}``)."""
        sent = {"id": drone_id, "name": name, "home": home.model_dump(), **(body or {})}
        return Drone.model_validate(self._post(CREATE_DRONE, sent, expect=201))

    def list(
        self, *, limit: int | None = None, cursor: str | None = None, automatic: bool = False
    ) -> DronePage:
        """``automatic`` marks the read as the app's own (a resync after a reconnect), which
        does not count as the caller's activity."""
        query = _query(limit=limit, cursor=cursor)
        headers = {AUTOMATIC_HEADER: "1"} if automatic else None
        return DronePage.model_validate(self._get(LIST_DRONES, query=query, headers=headers))

    def telemetry(
        self,
        drone_id: str,
        *,
        kind: str | None = None,
        since: str | None = None,
        until: str | None = None,
        limit: int | None = None,
        cursor: str | None = None,
    ) -> TelemetryPage:
        """One page of the drone's stored telemetry, newest first. ``kind`` is the message
        type (``POSITION``); ``since`` and ``until`` are RFC 3339 times, sent as given."""
        query = _query(type=kind, since=since, until=until, limit=limit, cursor=cursor)
        page = self._get(LIST_TELEMETRY, query=query, drone_id=drone_id)
        return TelemetryPage.model_validate(page)

    def get(self, drone_id: str) -> Drone:
        return Drone.model_validate(self._get(GET_DRONE, drone_id=drone_id))

    def remove(self, drone_id: str) -> None:
        self._delete(DELETE_DRONE, drone_id=drone_id)

    def send(
        self,
        drone_id: str,
        command_type: str,
        payload: Mapping[str, object] | None = None,
        *,
        idempotency_key: str | None = None,
    ) -> Command:
        """Returns once the broker has confirmed the command; the drone's reply comes later.
        A repeat with the same ``idempotency_key`` returns the first command."""
        body: dict[str, object] = {"type": command_type}
        if payload is not None:
            body["payload"] = dict(payload)
        headers = None if idempotency_key is None else {"Idempotency-Key": idempotency_key}
        answer = self._post(SEND_COMMAND, body, expect=202, headers=headers, drone_id=drone_id)
        return Command.model_validate(answer)

    def fly_to(self, drone_id: str, target: GeoPoint, altitude_m: float) -> tuple[Command, ...]:
        """ARM, TAKEOFF and GOTO, broker-confirmed, in that order. Costs three commands of
        the minute's limit."""
        body = {**target.model_dump(), "altitude_m": altitude_m}
        answer = self._post(FLY_TO, body, expect=202, drone_id=drone_id)
        return tuple(Command.model_validate(item) for item in answer["commands"])

    def commands(self, drone_id: str) -> tuple[Command, ...]:
        """The drone's commands, newest first."""
        page = self._get(LIST_DRONE_COMMANDS, drone_id=drone_id)
        return tuple(Command.model_validate(item) for item in page["items"])


def _query(**values: str | int | None) -> dict[str, str | int]:
    """The query parameters that were given."""
    return {name: value for name, value in values.items() if value is not None}
