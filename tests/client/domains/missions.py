from collections.abc import Sequence

from tests.client.base import ApiBase
from tests.client.models import Mission, MissionDispatch, MissionEvent, Waypoint
from tests.client.routes import (
    ABORT_MISSION,
    CANCEL_MISSION,
    CREATE_MISSION,
    GET_MISSION,
    LIST_MISSION_EVENTS,
    LIST_MISSIONS,
    REMOVE_MISSION,
)


class MissionsApi(ApiBase):
    def create(self, drone_id: str, waypoints: Sequence[Waypoint], *, start: bool) -> Mission:
        """With ``start`` it is launched too: DISPATCHING here, ACTIVE once the drone says."""
        body = {
            "drone_id": drone_id,
            "waypoints": [waypoint.model_dump() for waypoint in waypoints],
            "start": start,
        }
        answer = self._post(CREATE_MISSION, body, expect=201)
        return MissionDispatch.model_validate(answer).mission

    def get(self, mission_id: str) -> Mission:
        return Mission.model_validate(self._get(GET_MISSION, mission_id=mission_id))

    def list(self, *, drone_id: str) -> tuple[Mission, ...]:
        """The drone's missions, newest first. Always filtered to one drone."""
        page = self._get(LIST_MISSIONS, query={"drone_id": drone_id, "limit": 200})
        return tuple(Mission.model_validate(item) for item in page["items"])

    def cancel(self, mission_id: str) -> Mission:
        """A PLANNED mission becomes CANCELLED at once: a finished mission without a flight."""
        return Mission.model_validate(self._post(CANCEL_MISSION, expect=200, mission_id=mission_id))

    def abort(
        self, mission_id: str, action: str = "RETURN_HOME", *, target: Waypoint | None = None
    ) -> Mission:
        """Sends the abort command with a destination for GOTO."""
        body: dict[str, object] = {"action": action}
        if target is not None:
            body["target"] = target.model_dump()
        answer = self._post(ABORT_MISSION, body, expect=202, mission_id=mission_id)
        return MissionDispatch.model_validate(answer).mission

    def events(self, mission_id: str, *, limit: int = 200) -> tuple[MissionEvent, ...]:
        """The mission's history, oldest first, at most ``limit`` events."""
        page = self._get(LIST_MISSION_EVENTS, query={"limit": limit}, mission_id=mission_id)
        return tuple(MissionEvent.model_validate(item) for item in page["items"])

    def remove(self, mission_id: str) -> None:
        """Soft delete. Already removed counts as done, so a fixture can always clean up."""
        self._delete(REMOVE_MISSION, expect=(204, 404), mission_id=mission_id)

    def read_removed(self, mission_id: str) -> None:
        """Asks for a removed mission, which the server answers with 404 (``ApiError`` for any
        other answer)."""
        self._get(GET_MISSION, expect=404, mission_id=mission_id)
