from collections.abc import Mapping

from tests.client.base import ApiBase
from tests.client.models import Command, Drone, GeoPoint
from tests.client.routes import (
    CREATE_DRONE,
    DELETE_DRONE,
    FLY_TO,
    GET_DRONE,
    LIST_DRONE_COMMANDS,
    SEND_COMMAND,
)


class DronesApi(ApiBase):
    def register(self, drone_id: str, name: str, home: GeoPoint) -> Drone:
        body = {"id": drone_id, "name": name, "home": home.model_dump()}
        return Drone.model_validate(self._post(CREATE_DRONE, body, expect=201))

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
