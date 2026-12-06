"""A mission's life as a dispatcher lives it: planned and kept, renamed, launched from the
Missions page, refused deletion while it flies, and deleted once it is over.

Each step starts from a fixture, so an early failure hides nothing after it. The Missions
page lists other tests' missions too: every test narrows it to its own drone.
"""

from __future__ import annotations

from typing import NamedTuple

import pytest
from playwright.sync_api import expect

from tests.infra.api.models import GeoPoint, Mission, MissionState, Waypoint
from tests.infra.drones.factory import DroneFactory, DroneReserve
from tests.infra.skyhaul import Skyhaul

NORTH_DEGREES = 0.004
"""About 450 m: far enough that the mission is still flying while the test looks at it."""
LOW_ALTITUDE_M = 8
"""Low, so the climb and the landing take seconds."""
NEW_NAME = "Harbour run"


class Flown(NamedTuple):
    drone_id: str
    mission: Mission


@pytest.mark.real_sim  # two of its tests fly a simulated drone
class TestMissionLifecycle:
    @pytest.fixture(scope="class")
    @classmethod
    def reserve(cls, suite_drones: DroneFactory) -> DroneReserve:
        return suite_drones.reserve(2)

    @pytest.fixture
    def planned(self, skyhaul: Skyhaul, reserve: DroneReserve) -> Flown:
        """A mission that was saved and never launched, for a simulated drone of its own."""
        courier = reserve.take()
        route = [_waypoint(courier.home)]
        return Flown(
            courier.id, skyhaul.dispatcher.api.missions.create(courier.id, route, start=False)
        )

    @pytest.fixture
    def aborted(self, skyhaul: Skyhaul, reserve: DroneReserve) -> Flown:
        """A mission that flew, was aborted with the drone sent home, and is over."""
        courier = reserve.take()
        api = skyhaul.dispatcher.api.missions
        mission = api.create(courier.id, [_waypoint(courier.home)], start=True)
        skyhaul.missions.wait_for(mission.id, MissionState.ACTIVE)
        api.abort(mission.id)
        return Flown(courier.id, skyhaul.missions.wait_for(mission.id, MissionState.ABORTED))

    def test_plan_saved_without_launching_stays_planned_and_can_be_renamed(
        self, skyhaul: Skyhaul
    ) -> None:
        courier = skyhaul.drones.fake()
        target = GeoPoint(lat=round(courier.home.lat + NORTH_DEGREES, 6), lon=courier.home.lon)
        dispatcher = skyhaul.dispatcher
        fleet_page = dispatcher.ui.fleet.open()
        fleet_page.fleet_list.row(courier.id).select()
        fleet_page.show_missions()
        fleet_page.missions.planner.enter_route([target])

        fleet_page.missions.planner.save_plan()

        detail = fleet_page.missions.detail
        expect(detail.state.locators.text).to_have_text("PLANNED")
        detail.rename(NEW_NAME)
        expect(detail.locators.title).to_have_text(NEW_NAME)
        (mission,) = dispatcher.api.missions.list(drone_id=courier.id)
        assert (mission.state, mission.name) == (MissionState.PLANNED, NEW_NAME)

    def test_planned_mission_launched_from_the_missions_page_goes_live_and_is_not_deletable(
        self, skyhaul: Skyhaul, planned: Flown
    ) -> None:
        dispatcher = skyhaul.dispatcher
        missions_page = dispatcher.ui.missions.open()
        missions_page.filter_by_drone(planned.drone_id)
        row = missions_page.row(planned.mission.id)

        row.launch()

        skyhaul.missions.wait_for(planned.mission.id, MissionState.ACTIVE)
        expect(row.locators.state).to_have_text("ACTIVE")
        expect(row.locators.why_not_deletable).to_be_visible()
        expect(row.locators.delete_button).to_have_attribute("aria-disabled", "true")
        assert dispatcher.api.missions.get(planned.mission.id).state is MissionState.ACTIVE

    def test_finished_mission_deleted_after_confirmation_is_gone_after_a_reload_and_soft_deleted(
        self, skyhaul: Skyhaul, aborted: Flown
    ) -> None:
        dispatcher = skyhaul.dispatcher
        missions_page = dispatcher.ui.missions.open()
        missions_page.filter_by_drone(aborted.drone_id)
        row = missions_page.row(aborted.mission.id)
        expect(row.locators.root).to_be_visible()

        row.delete()

        expect(row.locators.root).to_have_count(0)
        missions_page.reload()
        missions_page.filter_by_drone(aborted.drone_id)
        expect(missions_page.table.locators.empty).to_be_visible()  # loaded, and nothing left
        dispatcher.api.missions.read_removed(aborted.mission.id)  # 404, as for a stranger
        # Soft: the row is still there, only marked.
        stored = skyhaul.db.postgres.mission(aborted.mission.id)
        assert stored is not None
        assert (stored.state, stored.deleted) == (MissionState.ABORTED, True)


def _waypoint(home: GeoPoint) -> Waypoint:
    return Waypoint(lat=home.lat + NORTH_DEGREES, lon=home.lon, altitude_m=LOW_ALTITUDE_M)
