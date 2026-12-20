from collections.abc import Sequence

from tests.client.base import ApiBase
from tests.client.models import Mission, MissionDispatch, MissionEvent, MissionPage, Waypoint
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
    ) -> Mission:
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
        answer = self._post(CREATE_MISSION, body, expect=201, headers=headers)
        return MissionDispatch.model_validate(answer).mission

    def start(self, mission_id: str) -> Mission:
        """A PLANNED mission is launched: DISPATCHING here, ACTIVE once the drone says."""
        answer = self._post(START_MISSION, expect=202, mission_id=mission_id)
        return MissionDispatch.model_validate(answer).mission

    def rename(self, mission_id: str, name: str | None) -> Mission:
        """``None`` clears the name."""
        answer = self._patch(UPDATE_MISSION, {"name": name}, mission_id=mission_id)
        return Mission.model_validate(answer)

    def get(self, mission_id: str) -> Mission:
        return Mission.model_validate(self._get(GET_MISSION, mission_id=mission_id))

    def list(self, *, drone_id: str) -> tuple[Mission, ...]:
        """The drone's missions, newest first. Always filtered to one drone."""
        page = self._get(LIST_MISSIONS, query={"drone_id": drone_id, "limit": 200})
        return tuple(Mission.model_validate(item) for item in page["items"])

    def page(
        self, *, drone_id: str | None = None, limit: int | None = None, cursor: str | None = None
    ) -> MissionPage:
        """One page of the missions the caller can see, newest first. Without ``drone_id`` it
        holds every drone's: only a test that owns the whole view (the isolation walk) asks
        for that, as the tests beside it make missions of their own."""
        given = {"drone_id": drone_id, "limit": limit, "cursor": cursor}
        query = {name: value for name, value in given.items() if value is not None}
        return MissionPage.model_validate(self._get(LIST_MISSIONS, query=query))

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

    def remove(self, mission_id: str, *, missing_ok: bool = True) -> None:
        """Soft delete. Already removed counts as done, so a fixture can always clean up;
        ``missing_ok=False`` refuses that (a test of the second delete)."""
        expect = (204, 404) if missing_ok else 204
        self._delete(REMOVE_MISSION, expect=expect, mission_id=mission_id)

    def read_removed(self, mission_id: str) -> None:
        """Asks for a removed mission, which the server answers with 404 (``ApiError`` for any
        other answer)."""
        self._get(GET_MISSION, expect=404, mission_id=mission_id)
