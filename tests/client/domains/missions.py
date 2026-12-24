from collections.abc import Sequence
from typing import Any

from tests.client.answer import Request
from tests.client.base import ApiBase, operation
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
    @operation
    def create(
        self,
        drone_id: str,
        waypoints: Sequence[Waypoint],
        *,
        start: bool,
        name: str | None = None,
        idempotency_key: str | None = None,
        expected_flight_state: str | None = None,
    ) -> Request[Mission]:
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
        return Request(CREATE_MISSION, _dispatched, frozenset({201}), body=body, headers=headers)

    @operation
    def start(self, mission_id: str) -> Request[Mission]:
        """A PLANNED mission is launched: DISPATCHING here, ACTIVE once the drone says."""
        return Request(
            START_MISSION, _dispatched, frozenset({202}), params={"mission_id": mission_id}
        )

    @operation
    def rename(self, mission_id: str, name: str | None) -> Request[Mission]:
        """``None`` clears the name."""
        return Request(
            UPDATE_MISSION,
            Mission.model_validate,
            params={"mission_id": mission_id},
            body={"name": name},
        )

    @operation
    def get(self, mission_id: str) -> Request[Mission]:
        return Request(GET_MISSION, Mission.model_validate, params={"mission_id": mission_id})

    @operation
    def list(self, *, drone_id: str) -> Request[tuple[Mission, ...]]:
        """The drone's missions, newest first. Always filtered to one drone."""
        query: dict[str, str | int] = {"drone_id": drone_id, "limit": 200}
        return Request(LIST_MISSIONS, _missions, query=query)

    @operation
    def page(
        self, *, drone_id: str | None = None, limit: int | None = None, cursor: str | None = None
    ) -> Request[MissionPage]:
        """One page of the missions the caller can see, newest first. Without ``drone_id`` it
        holds every drone's: only a test that owns the whole view (the isolation walk) asks
        for that, as the tests beside it make missions of their own."""
        given = {"drone_id": drone_id, "limit": limit, "cursor": cursor}
        query = {name: value for name, value in given.items() if value is not None}
        return Request(LIST_MISSIONS, MissionPage.model_validate, query=query)

    @operation
    def cancel(self, mission_id: str) -> Request[Mission]:
        """A PLANNED mission becomes CANCELLED at once: a finished mission without a flight."""
        return Request(CANCEL_MISSION, Mission.model_validate, params={"mission_id": mission_id})

    @operation
    def abort(
        self, mission_id: str, action: str = "RETURN_HOME", *, target: Waypoint | None = None
    ) -> Request[Mission]:
        """Sends the abort command with a destination for GOTO."""
        body: dict[str, object] = {"action": action}
        if target is not None:
            body["target"] = target.model_dump()
        return Request(
            ABORT_MISSION,
            _dispatched,
            frozenset({202}),
            params={"mission_id": mission_id},
            body=body,
        )

    @operation
    def events(self, mission_id: str, *, limit: int = 200) -> Request[tuple[MissionEvent, ...]]:
        """The mission's history, oldest first, at most ``limit`` events."""
        return Request(
            LIST_MISSION_EVENTS,
            _events,
            params={"mission_id": mission_id},
            query={"limit": limit},
        )

    @operation
    def remove(self, mission_id: str, *, missing_ok: bool = True) -> Request[None]:
        """Soft delete. Already removed counts as done, so a fixture can always clean up;
        ``missing_ok=False`` refuses that (a test of the second delete)."""
        success = frozenset({204, 404} if missing_ok else {204})
        return Request(REMOVE_MISSION, _ignored, success, params={"mission_id": mission_id})

    @operation
    def read_removed(self, mission_id: str) -> Request[None]:
        """Asks for a removed mission, which the server answers with 404 (``ApiError`` for any
        other answer)."""
        return Request(GET_MISSION, _ignored, frozenset({404}), params={"mission_id": mission_id})


def _dispatched(body: Any) -> Mission:
    return MissionDispatch.model_validate(body).mission


def _missions(page: Any) -> tuple[Mission, ...]:
    return tuple(Mission.model_validate(item) for item in page["items"])


def _events(page: Any) -> tuple[MissionEvent, ...]:
    return tuple(MissionEvent.model_validate(item) for item in page["items"])


def _ignored(body: Any) -> None:
    return None
