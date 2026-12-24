"""Missions flown by the real simulator, across the deployed stack: what the server and the
drone do. What the page shows of a mission is ``tests/e2e/ui/test_missions.py``."""

from __future__ import annotations

from http import HTTPStatus

import pytest

from tests.client.models import (
    FINAL_COMMAND_STATUSES,
    CommandStatus,
    Drone,
    GeoPoint,
    MissionState,
    Waypoint,
)
from tests.infra.drones.factory import DroneFactory, DroneReserve
from tests.infra.skyhaul import Skyhaul
from tests.infra.utils.geo import distance_m

FAR_DEGREES = 0.004
"""About 450 m: inside the geofence, and far enough that the mission is still flying when it
is aborted."""
HOP_DEGREES = 0.0004
"""About 45 m: a few seconds of flight."""
LOW_ALTITUDE_M = 8
"""Low, so the climb and the landing take seconds."""
ABORT_BEYOND_M = 40
"""Far enough from home that being back there can only come from flying back."""
REDIRECT_DEGREES = -0.0012
"""About 130 m south of home, away from the original route north."""
ARRIVAL_RADIUS_M = 3
"""Tolerance for the reported position at the end of the redirect."""


def north_of_home(drone: Drone, degrees: float) -> Waypoint:
    return Waypoint(lat=drone.home.lat + degrees, lon=drone.home.lon, altitude_m=LOW_ALTITUDE_M)


def is_hovering_at(drone: Drone, target: Waypoint) -> bool:
    state = drone.state
    return (
        state is not None
        and state.flight_state == "HOVERING"
        and state.position is not None
        and distance_m(state.position, GeoPoint(lat=target.lat, lon=target.lon)) <= ARRIVAL_RADIUS_M
    )


@pytest.mark.real_sim
class TestMissionFlights:
    @pytest.fixture(scope="class")
    @classmethod
    def reserve(cls, suite_drones: DroneFactory) -> DroneReserve:
        return suite_drones.reserve(3)

    def test_launched_mission_flown_to_its_last_waypoint_is_completed(
        self, skyhaul: Skyhaul, reserve: DroneReserve
    ) -> None:
        courier = reserve.take()
        end = north_of_home(courier, HOP_DEGREES)

        mission = skyhaul.dispatcher.api.missions.create(courier.id, [end], start=True).data.mission

        completed = skyhaul.missions.wait_for(mission.id, MissionState.COMPLETED)
        assert completed.progress_pct == 100

    def test_mission_aborted_with_return_home_ends_aborted_and_the_drone_lands_at_home(
        self, skyhaul: Skyhaul, reserve: DroneReserve
    ) -> None:
        courier = reserve.take()
        api = skyhaul.dispatcher.api
        away = north_of_home(courier, FAR_DEGREES)
        mission = api.missions.create(courier.id, [away], start=True).data.mission
        skyhaul.missions.wait_for(mission.id, MissionState.ACTIVE)
        skyhaul.drones.wait_until_away_from_home(courier, ABORT_BEYOND_M)

        assert api.missions.abort(mission.id, "RETURN_HOME").status_code == HTTPStatus.ACCEPTED

        skyhaul.missions.wait_for(mission.id, MissionState.ABORTED)
        # The drone's reply to the abort command can arrive after its final mission status.
        returned = skyhaul.waiter.wait_until(
            lambda: api.drones.commands(courier.id).data.items[0],
            lambda command: command.status in FINAL_COMMAND_STATUSES,
            description=f"the drone's reply to the abort of mission {mission.id}",
        )
        assert (returned.type, returned.status) == ("RETURN_HOME", CommandStatus.ACKED)
        skyhaul.drones.wait_until_landed_at_home(courier)

    def test_mission_aborted_with_go_to_ends_aborted_and_the_drone_flies_to_the_new_point(
        self, skyhaul: Skyhaul, reserve: DroneReserve
    ) -> None:
        courier = reserve.take()
        api = skyhaul.dispatcher.api
        away = north_of_home(courier, FAR_DEGREES)
        elsewhere = north_of_home(courier, REDIRECT_DEGREES)
        mission = api.missions.create(courier.id, [away], start=True).data.mission
        skyhaul.missions.wait_for(mission.id, MissionState.ACTIVE)
        skyhaul.drones.wait_until_away_from_home(courier, ABORT_BEYOND_M)

        response = api.missions.abort(mission.id, "GOTO", target=elsewhere)
        assert response.status_code == HTTPStatus.ACCEPTED

        skyhaul.missions.wait_for(mission.id, MissionState.ABORTED)
        skyhaul.drones.wait_for_flight(
            lambda: api.drones.get(courier.id).data,
            lambda current: is_hovering_at(current, elsewhere),
            description=f"{courier.id} to hover at the target of the mission redirect",
        )
