"""Waiting for missions. The simulator flies them in real time, so what a mission becomes is a
slow operation."""

from __future__ import annotations

from tests.infra.api.domains.missions import MissionsApi
from tests.infra.api.models import Mission, MissionState
from tests.infra.waiting import Waiter


class MissionWaits:
    def __init__(self, api: MissionsApi, waiter: Waiter, *, timeout: float) -> None:
        self._api = api
        self._waiter = waiter
        self._timeout = timeout

    def wait_for(self, mission_id: str, state: MissionState) -> Mission:
        return self._waiter.wait_until(
            lambda: self._api.get(mission_id),
            lambda mission: mission.state is state,
            description=f"mission {mission_id} to be {state}",
            timeout=self._timeout,
        )
