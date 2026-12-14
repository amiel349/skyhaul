from collections.abc import Sequence

from tests.infra.api.base import ApiBase
from tests.infra.api.models import Mission, MissionDispatch, MissionEvent, Waypoint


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

    def cancel(self, mission_id: str) -> Mission:
        """A PLANNED mission becomes CANCELLED at once: a finished mission without a flight."""
        return Mission.model_validate(self._post(f"/missions/{mission_id}/cancel", expect=200))

    def abort(
        self, mission_id: str, action: str = "RETURN_HOME", *, target: Waypoint | None = None
    ) -> Mission:
        """Sends the abort command with a destination for GOTO."""
        body: dict[str, object] = {"action": action}
        if target is not None:
            body["target"] = target.model_dump()
        answer = self._post(f"/missions/{mission_id}/abort", body, expect=202)
        return MissionDispatch.model_validate(answer).mission

    def events(self, mission_id: str, *, limit: int = 200) -> tuple[MissionEvent, ...]:
        """The mission's history, oldest first, at most ``limit`` events."""
        page = self._get(f"/missions/{mission_id}/events?limit={limit}")
        return tuple(MissionEvent.model_validate(item) for item in page["items"])

    def remove(self, mission_id: str) -> None:
        """Soft delete. Already removed counts as done, so a fixture can always clean up."""
        self._delete(f"/missions/{mission_id}", expect=(204, 404))

    def read_removed(self, mission_id: str) -> None:
        """Asks for a removed mission, which the server answers with 404 (``ApiError`` for any
        other answer)."""
        self._get(f"/missions/{mission_id}", expect=404)
