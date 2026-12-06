"""A mission's life as a dispatcher lives it: planned and kept, renamed, launched from the
Missions page, not deletable while it is live, and deleted once it is over.

The drone is played by the test (a fake): flying is proven in ``test_missions.py``. Each step
starts from a fixture, so an early failure hides nothing after it. The Missions page lists
other tests' missions too: every test narrows it to its own drone.
"""

from __future__ import annotations

from typing import NamedTuple

import pytest
from playwright.sync_api import expect

from tests.infra.api.models import GeoPoint, Mission, MissionState, Waypoint
from tests.infra.drones.fake import FakeDrone
from tests.infra.skyhaul import Skyhaul

NORTH_DEGREES = 0.004
"""About 450 m: inside the geofence."""
LOW_ALTITUDE_M = 8
NEW_NAME = "Harbour run"


class Planned(NamedTuple):
    drone: FakeDrone
    mission: Mission


class TestMissionLifecycle:
    @pytest.fixture
    def planned(self, skyhaul: Skyhaul) -> Planned:
        """A mission that was saved and never launched, for a fake drone of its own."""
        courier = skyhaul.drones.fake()
        mission = skyhaul.dispatcher.api.missions.create(
            courier.id, [_waypoint(courier.home)], start=False
        )
        return Planned(courier, mission)

    @pytest.fixture
    def aborted(self, skyhaul: Skyhaul) -> Planned:
        """A mission that was launched, aborted and reported ABORTED by its drone."""
        courier = skyhaul.drones.fake()
        api = skyhaul.dispatcher.api.missions
        mission = api.create(courier.id, [_waypoint(courier.home)], start=True)
        start = courier.wait_for_command("START_MISSION")
        api.abort(mission.id)
        courier.report_mission(start, "ABORTED")
        return Planned(courier, skyhaul.missions.wait_for(mission.id, MissionState.ABORTED))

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

    def test_mission_launched_from_the_missions_page_goes_live_and_survives_a_delete_click(
        self, skyhaul: Skyhaul, planned: Planned
    ) -> None:
        dispatcher = skyhaul.dispatcher
        missions_page = dispatcher.ui.missions.open()
        missions_page.filter_by_drone(planned.drone.id)
        row = missions_page.row(planned.mission.id)

        row.start_mission()
        start = planned.drone.wait_for_command("START_MISSION")
        planned.drone.report_mission(start, "ACTIVE")
        expect(row.locators.state).to_have_text("ACTIVE")
        row.press_delete()

        expect(row.locators.root).to_be_visible()
        assert dispatcher.api.missions.get(planned.mission.id).state is MissionState.ACTIVE

    def test_finished_mission_deleted_after_confirmation_is_gone_after_a_reload_and_soft_deleted(
        self, skyhaul: Skyhaul, aborted: Planned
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
        dispatcher.api.missions.read_removed(aborted.mission.id)  # 404, as for a stranger
        # Soft: the row is still there, only marked.
        stored = skyhaul.db.postgres.mission(aborted.mission.id)
        assert stored is not None
        assert (stored.state, stored.deleted) == (MissionState.ABORTED, True)


def _waypoint(home: GeoPoint) -> Waypoint:
    return Waypoint(lat=home.lat + NORTH_DEGREES, lon=home.lon, altitude_m=LOW_ALTITUDE_M)
