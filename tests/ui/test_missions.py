"""Missions on the page: planned, launched, followed and aborted. That a real flight completes,
and that an aborted one brings the drone home, is ``tests/api/test_missions.py``."""

from __future__ import annotations

from typing import NamedTuple

import pytest
from playwright.sync_api import expect

from tests.client.models import (
    Drone,
    GeoPoint,
    Mission,
    MissionState,
    Waypoint,
)
from tests.infra.drones.fake import FakeDrone
from tests.infra.drones.replies import ReceivedCommand
from tests.infra.utils.geo import distance_m
from tests.ui.infra.facade import UiSkyhaul

NORTH_DEGREES = 0.004
"""About 450 m: inside the geofence, and far enough that a real mission is still flying while
the test looks at it."""
LOW_ALTITUDE_M = 8
"""Low, so the climb and the landing take seconds."""
REDIRECT_SOUTH_DEGREES = 0.0012
"""About 130 m south of home, away from the original route north."""
ARRIVAL_RADIUS_M = 3
"""Tolerance for the reported position at the end of the redirect."""
ABORT_BEYOND_M = 40
"""Far enough from home that being back there can only come from flying back."""


class Flying(NamedTuple):
    drone: FakeDrone
    start: ReceivedCommand
    mission: Mission


class RedirectFlight(NamedTuple):
    drone: Drone
    mission_id: str
    target: Waypoint


def has_arrived(drone: Drone, target: GeoPoint) -> bool:
    state = drone.state
    return (
        state is not None
        and state.flight_state == "HOVERING"
        and state.position is not None
        and distance_m(state.position, target) <= ARRIVAL_RADIUS_M
    )


class TestMissions:
    def test_mission_planned_on_the_page_and_launched_reaches_the_drone_and_becomes_active(
        self, skyhaul: UiSkyhaul
    ) -> None:
        courier = skyhaul.drones.fake()
        target = GeoPoint(lat=round(courier.home.lat + NORTH_DEGREES, 6), lon=courier.home.lon)
        dispatcher = skyhaul.dispatcher
        fleet_page = dispatcher.ui.fleet.open()
        fleet_page.fleet_list.row(courier.id).select()
        fleet_page.show_missions()

        fleet_page.missions.planner.enter_route([target])
        fleet_page.missions.planner.save_and_launch()
        start = courier.wait_for_command("START_MISSION")
        courier.report_mission(start, "ACTIVE")

        detail = fleet_page.missions.detail
        expect(detail.state.locators.text).to_have_attribute("data-state", "ACTIVE")
        expect(detail.locators.progress).to_have_text("0%")
        (mission,) = dispatcher.api.missions.list(drone_id=courier.id)
        assert (mission.state, mission.created_by) == (MissionState.ACTIVE, dispatcher.user.id)
        assert [(w.lat, w.lon) for w in mission.waypoints] == [(target.lat, target.lon)]
        # And the drone was sent that mission, along that route.
        assert start.payload["mission_id"] == mission.id
        assert [(w["lat"], w["lon"]) for w in start.payload["waypoints"]] == [
            (target.lat, target.lon)
        ]

    @pytest.fixture
    def flying(self, skyhaul: UiSkyhaul) -> Flying:
        """An ACTIVE mission, reported by its fake drone from the air."""
        courier = skyhaul.drones.fake()
        courier.fly_to(courier.home)
        away = Waypoint(
            lat=courier.home.lat + NORTH_DEGREES, lon=courier.home.lon, altitude_m=LOW_ALTITUDE_M
        )
        mission = skyhaul.dispatcher.api.missions.create(courier.id, [away], start=True)
        start = courier.wait_for_command("START_MISSION")
        courier.report_mission(start, "ACTIVE")
        return Flying(courier, start, skyhaul.missions.wait_for(mission.id, MissionState.ACTIVE))

    def test_mission_the_drone_completes_is_shown_completed_on_the_open_page(
        self, skyhaul: UiSkyhaul, flying: Flying
    ) -> None:
        courier, start, mission = flying
        fleet_page = skyhaul.dispatcher.ui.fleet.open()
        fleet_page.show_missions()
        fleet_page.missions.row(mission.id).open()
        detail = fleet_page.missions.detail
        expect(detail.state.locators.text).to_have_attribute("data-state", "ACTIVE")

        courier.report_mission(start, "COMPLETED", waypoints_reached=1)

        expect(detail.state.locators.text).to_have_attribute("data-state", "COMPLETED")
        expect(detail.locators.progress).to_have_text("100%")

    def test_mission_aborted_from_the_page_sends_the_drone_home_and_is_shown_aborted(
        self, skyhaul: UiSkyhaul, flying: Flying
    ) -> None:
        courier, start, mission = flying
        dispatcher = skyhaul.dispatcher
        fleet_page = dispatcher.ui.fleet.open()
        fleet_page.show_missions()
        fleet_page.missions.row(mission.id).open()
        detail = fleet_page.missions.detail

        detail.abort_and_return_home()
        courier.wait_for_command("RETURN_HOME")
        courier.report_mission(start, "ABORTED")

        expect(detail.state.locators.text).to_have_attribute("data-state", "ABORTED")
        assert dispatcher.api.missions.get(mission.id).state is MissionState.ABORTED

    @pytest.fixture
    @classmethod
    def redirect_flight(cls, skyhaul: UiSkyhaul) -> RedirectFlight:
        courier = skyhaul.drones.launch()
        away = Waypoint(
            lat=courier.home.lat + NORTH_DEGREES,
            lon=courier.home.lon,
            altitude_m=LOW_ALTITUDE_M,
        )
        target = Waypoint(
            lat=round(courier.home.lat - REDIRECT_SOUTH_DEGREES, 6),
            lon=round(courier.home.lon, 6),
            altitude_m=LOW_ALTITUDE_M,
        )
        mission = skyhaul.dispatcher.api.missions.create(courier.id, [away], start=True)
        skyhaul.missions.wait_for(mission.id, MissionState.ACTIVE)
        return RedirectFlight(courier, mission.id, target)

    @pytest.mark.real_sim
    def test_aborting_with_go_to_ends_the_mission_and_redirects_the_drone(
        self, skyhaul: UiSkyhaul, redirect_flight: RedirectFlight
    ) -> None:
        courier, mission_id, target = redirect_flight
        dispatcher = skyhaul.dispatcher
        fleet_page = dispatcher.ui.fleet.open()
        fleet_page.show_missions()
        fleet_page.missions.row(mission_id).open()
        skyhaul.drones.wait_until_away_from_home(courier, ABORT_BEYOND_M)
        detail = fleet_page.missions.detail

        detail.abort_and_go_to(target)

        expect(detail.state.locators.text).to_have_attribute("data-state", "ABORTED")
        expect(fleet_page.map.locators.active_goto).to_be_visible()
        assert dispatcher.api.missions.get(mission_id).state is MissionState.ABORTED
        point = GeoPoint(lat=target.lat, lon=target.lon)
        skyhaul.drones.wait_for_flight(
            lambda: dispatcher.api.drones.get(courier.id),
            lambda current: has_arrived(current, point),
            description=f"{courier.id} to hover at the target of the mission redirect",
        )
        expect(fleet_page.map.locators.active_goto).not_to_be_visible()
