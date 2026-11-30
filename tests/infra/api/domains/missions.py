from collections.abc import Sequence

from tests.infra.api.base import ApiBase
from tests.infra.api.models import Mission, MissionDispatch, Waypoint


class MissionsApi(ApiBase):
    def create(self, drone_id: str, waypoints: Sequence[Waypoint], *, start: bool) -> Mission:
        """With ``start`` it is launched too: DISPATCHING here, ACTIVE once the drone says."""
        body = {
            "drone_id": drone_id,
            "waypoints": [waypoint.model_dump() for waypoint in waypoints],
            "start": start,
        }
        answer = self._post("/missions", body, expect=201)
        return MissionDispatch.model_validate(answer).mission

    def get(self, mission_id: str) -> Mission:
        return Mission.model_validate(self._get(f"/missions/{mission_id}"))

    def list(self, *, drone_id: str) -> tuple[Mission, ...]:
        """The drone's missions, newest first. Always filtered to one drone."""
        page = self._get(f"/missions?drone_id={drone_id}&limit=200")
        return tuple(Mission.model_validate(item) for item in page["items"])
