from tests.infra.api.base import ApiBase
from tests.infra.api.models import Command, Drone, GeoPoint


class DronesApi(ApiBase):
    def register(self, drone_id: str, name: str, home: GeoPoint) -> Drone:
        body = {"id": drone_id, "name": name, "home": home.model_dump()}
        return Drone.model_validate(self._post("/drones", body, expect=201))

    def get(self, drone_id: str) -> Drone:
        return Drone.model_validate(self._get(f"/drones/{drone_id}"))

    def remove(self, drone_id: str) -> None:
        self._delete(f"/drones/{drone_id}")

    def send(self, drone_id: str, command_type: str) -> Command:
        """Returns once the broker has confirmed the command; the drone's reply comes later."""
        answer = self._post(f"/drones/{drone_id}/commands", {"type": command_type}, expect=202)
        return Command.model_validate(answer)
