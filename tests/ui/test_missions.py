"""Missions, flown by the real simulator."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from tests.infra.api.models import (
    FINAL_COMMAND_STATUSES,
    CommandStatus,
    GeoPoint,
    MissionState,
    Waypoint,
)
from tests.infra.drones.factory import DroneFactory, DroneReserve
from tests.infra.skyhaul import Skyhaul

NORTH_DEGREES = 0.004
"""About 450 m: inside the geofence, and far enough that the mission is still flying while
the test looks at it."""


class TestMissions:
    @pytest.fixture(scope="class")
    @classmethod
    def reserve(cls, suite_drones: DroneFactory) -> DroneReserve:
        return suite_drones.reserve(2)

    def test_mission_planned_on_the_page_and_launched_becomes_active(
        self, skyhaul: Skyhaul, reserve: DroneReserve
    ) -> None:
        courier = reserve.take()
        target = GeoPoint(lat=round(courier.home.lat + NORTH_DEGREES, 6), lon=courier.home.lon)
        dispatcher = skyhaul.dispatcher
        fleet_page = dispatcher.ui.fleet.open()
        fleet_page.fleet_list.row(courier.id).select()
        fleet_page.show_missions()

        fleet_page.missions.planner.enter_route([target])
        fleet_page.missions.planner.save_and_launch()

        detail = fleet_page.missions.detail
        expect(detail.state.locators.text).to_have_text("ACTIVE")
        expect(detail.locators.progress).to_have_text("0%")
        (mission,) = dispatcher.api.missions.list(drone_id=courier.id)
        assert (mission.state, mission.created_by) == (MissionState.ACTIVE, dispatcher.user.id)
        assert [(w.lat, w.lon) for w in mission.waypoints] == [(target.lat, target.lon)]

    def test_active_mission_aborted_with_return_home_ends_aborted(
        self, skyhaul: Skyhaul, reserve: DroneReserve
    ) -> None:
        courier = reserve.take()
        dispatcher = skyhaul.dispatcher
        away = Waypoint(lat=courier.home.lat + NORTH_DEGREES, lon=courier.home.lon, altitude_m=30)
        mission = dispatcher.api.missions.create(courier.id, [away], start=True)
        skyhaul.waiter.wait_until(
            lambda: dispatcher.api.missions.get(mission.id),
            lambda current: current.state is MissionState.ACTIVE,
            description=f"mission {mission.id} to be ACTIVE",
        )
        fleet_page = dispatcher.ui.fleet.open()
        fleet_page.show_missions()
        fleet_page.missions.open_mission(mission.id)

        fleet_page.missions.detail.abort_and_return_home()

        expect(fleet_page.missions.detail.state.locators.text).to_have_text("ABORTED")
        assert dispatcher.api.missions.get(mission.id).state is MissionState.ABORTED
        # The drone's reply to the abort command can arrive after its final mission status.
        returned = skyhaul.waiter.wait_until(
            lambda: dispatcher.api.drones.commands(courier.id)[0],
            lambda command: command.status in FINAL_COMMAND_STATUSES,
            description=f"the drone's reply to the abort of mission {mission.id}",
        )
        assert (returned.type, returned.status) == ("RETURN_HOME", CommandStatus.ACKED)
