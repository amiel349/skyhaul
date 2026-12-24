from collections.abc import Sequence

from tests.client.base import ApiBase
from tests.client.models import (
    Mission,
    MissionDispatch,
    MissionEventPage,
    MissionPage,
    Waypoint,
)
from tests.client.response import ApiResponse, NoContent
from tests.client.routes import (
    ABORT_MISSION,
    CANCEL_MISSION,
    CREATE_MISSION,
    GET_MISSION,
    LIST_MISSION_EVENTS,
    LIST_MISSIONS,
    REMOVE_MISSION,
    START_MISSION,
    UPDATE_MISSION,
)


class MissionsApi(ApiBase):
    def create(
        self,
        drone_id: str,
        waypoints: Sequence[Waypoint],
        *,
        start: bool,
        name: str | None = None,
        idempotency_key: str | None = None,
        expected_flight_state: str | None = None,
    ) -> ApiResponse[MissionDispatch]:
        """With ``start`` it is launched too: DISPATCHING here, ACTIVE once the drone says. A
        repeat with the same ``idempotency_key`` returns the first mission. With
        ``expected_flight_state`` (``LANDED`` or ``ARMED``) it launches only if the drone is
        still in that state, with the sequence for it (409 ``flight_state_changed`` if not)."""
        body: dict[str, object] = {
            "drone_id": drone_id,
            "waypoints": [waypoint.model_dump() for waypoint in waypoints],
            "start": start,
        }
        if name is not None:
            body["name"] = name
        if expected_flight_state is not None:
            body["expected_flight_state"] = expected_flight_state
        headers = None if idempotency_key is None else {"Idempotency-Key": idempotency_key}
        return self._call(CREATE_MISSION, MissionDispatch, body=body, headers=headers)

    def start(self, mission_id: str) -> ApiResponse[MissionDispatch]:
        """A PLANNED mission is launched: DISPATCHING here, ACTIVE once the drone says."""
        return self._call(START_MISSION, MissionDispatch, mission_id=mission_id)

    def rename(self, mission_id: str, name: str | None) -> ApiResponse[Mission]:
        """``None`` clears the name."""
        return self._call(UPDATE_MISSION, Mission, body={"name": name}, mission_id=mission_id)

    def get(self, mission_id: str) -> ApiResponse[Mission]:
        return self._call(GET_MISSION, Mission, mission_id=mission_id)

    def list(
        self, *, drone_id: str | None = None, limit: int = 200, cursor: str | None = None
    ) -> ApiResponse[MissionPage]:
        """One page, newest first. Pass ``drone_id``: without it the page holds every drone's
        missions, those of the tests that run beside this one too."""
        given = {"drone_id": drone_id, "limit": limit, "cursor": cursor}
        query = {name: value for name, value in given.items() if value is not None}
        return self._call(LIST_MISSIONS, MissionPage, query=query)

    def cancel(self, mission_id: str) -> ApiResponse[Mission]:
        """A PLANNED mission becomes CANCELLED at once: a finished mission without a flight."""
        return self._call(CANCEL_MISSION, Mission, mission_id=mission_id)

    def abort(
        self, mission_id: str, action: str = "RETURN_HOME", *, target: Waypoint | None = None
    ) -> ApiResponse[MissionDispatch]:
        """``target`` is where a GOTO sends the drone."""
        body: dict[str, object] = {"action": action}
        if target is not None:
            body["target"] = target.model_dump()
        return self._call(ABORT_MISSION, MissionDispatch, body=body, mission_id=mission_id)

    def events(self, mission_id: str, *, limit: int = 200) -> ApiResponse[MissionEventPage]:
        """The mission's history, oldest first."""
        query = {"limit": limit}
        return self._call(LIST_MISSION_EVENTS, MissionEventPage, query=query, mission_id=mission_id)

    def remove(self, mission_id: str) -> ApiResponse[NoContent]:
        """A soft delete; 404 once it is removed."""
        return self._call(REMOVE_MISSION, NoContent, mission_id=mission_id)
