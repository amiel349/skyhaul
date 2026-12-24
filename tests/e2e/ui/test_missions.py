"""Missions on the page: planned, launched, aborted and deleted. That a real flight completes,
and where an aborted one takes the drone, is ``tests/e2e/api/test_missions.py``."""

from __future__ import annotations

from http import HTTPStatus
from typing import NamedTuple

import pytest
from playwright.sync_api import expect

from tests.client.models import (
    GeoPoint,
    Mission,
    MissionState,
    Waypoint,
)
from tests.e2e.ui.infra.facade import UiSkyhaul
from tests.infra.drones.fake import FakeDrone
from tests.infra.drones.replies import ReceivedCommand

NORTH_DEGREES = 0.004
"""About 450 m: inside the geofence, and far enough that a real mission is still flying while
the test looks at it."""
LOW_ALTITUDE_M = 8
"""Low, so the climb and the landing take seconds."""


class Flying(NamedTuple):
    drone: FakeDrone
    start: ReceivedCommand
    mission: Mission


class Finished(NamedTuple):
    drone: FakeDrone
    mission: Mission


def waypoint_north_of(home: GeoPoint) -> Waypoint:
    return Waypoint(lat=home.lat + NORTH_DEGREES, lon=home.lon, altitude_m=LOW_ALTITUDE_M)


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
        (mission,) = dispatcher.api.missions.list(drone_id=courier.id).data.items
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
        launched = skyhaul.dispatcher.api.missions.create(
            courier.id, [waypoint_north_of(courier.home)], start=True
        )
        mission = launched.data.mission
        start = courier.wait_for_command("START_MISSION")
        courier.report_mission(start, "ACTIVE")
        return Flying(courier, start, skyhaul.missions.wait_for(mission.id, MissionState.ACTIVE))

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
        assert dispatcher.api.missions.get(mission.id).data.state is MissionState.ABORTED

    @pytest.fixture
    def aborted(self, skyhaul: UiSkyhaul) -> Finished:
        """A mission that was launched, aborted and reported ABORTED by its drone."""
        courier = skyhaul.drones.fake()
        api = skyhaul.dispatcher.api.missions
        launched = api.create(courier.id, [waypoint_north_of(courier.home)], start=True)
        mission = launched.data.mission
        start = courier.wait_for_command("START_MISSION")
        assert api.abort(mission.id).status_code == HTTPStatus.ACCEPTED
        courier.report_mission(start, "ABORTED")
        return Finished(courier, skyhaul.missions.wait_for(mission.id, MissionState.ABORTED))

    def test_finished_mission_deleted_after_confirmation_is_gone_after_a_reload_and_soft_deleted(
        self, skyhaul: UiSkyhaul, aborted: Finished
    ) -> None:
        dispatcher = skyhaul.dispatcher
        missions_page = dispatcher.ui.missions.open()
        missions_page.filter_by_drone(aborted.drone.id)
        row = missions_page.row(aborted.mission.id)
        expect(row.locators.root).to_be_visible()

        row.delete()

        expect(row.locators.root).to_have_count(0)
        missions_page.reload()
        missions_page.filter_by_drone(aborted.drone.id)
        expect(missions_page.table.locators.empty).to_be_visible()  # loaded, and nothing left
        assert dispatcher.api.missions.get(aborted.mission.id).status_code == HTTPStatus.NOT_FOUND
        # Soft: the row is still there, only marked.
        stored = skyhaul.db.postgres.mission(aborted.mission.id)
        assert stored is not None
        assert (stored.state, stored.deleted) == (MissionState.ABORTED, True)
