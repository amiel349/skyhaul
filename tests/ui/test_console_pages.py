"""The full pages of the console: reached from the top bar, what the Logs show, a bulk
delete, and what a dispatcher is refused.

The tables list other tests' rows too: each test narrows them to its own drone or mission.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import NamedTuple

import pytest
from playwright.sync_api import expect

from tests.infra.api.models import Mission, MissionState, Waypoint
from tests.infra.api.transport import ApiError
from tests.infra.drones.fake import FakeDrone
from tests.infra.skyhaul import Skyhaul

HOP_DEGREES = 0.0004
"""About 45 m: nothing flies here, the drone is played by the test."""


class History(NamedTuple):
    drone: FakeDrone
    finished: tuple[Mission, Mission]
    """Two missions that were planned and cancelled: over."""
    live: Mission
    """Launched, then aborted with RETURN_HOME: the drone has not reported its end, so it is
    still live."""


class TestConsolePages:
    @pytest.fixture
    def history(self, skyhaul: Skyhaul) -> Iterator[History]:
        """What a dispatcher left behind on one drone: two finished missions and a live one
        with its commands and events. Everything is removed after the test, the live mission
        once the drone has reported its end."""
        courier = skyhaul.drones.fake()
        api = skyhaul.dispatcher.api.missions
        route = [Waypoint(lat=courier.home.lat + HOP_DEGREES, lon=courier.home.lon, altitude_m=8)]
        first, second = (
            api.cancel(api.create(courier.id, route, start=False).id) for _ in range(2)
        )
        live = api.create(courier.id, route, start=True)
        start = courier.wait_for_command("START_MISSION")
        api.abort(live.id)
        courier.wait_for_command("RETURN_HOME")
        yield History(courier, (first, second), live)
        courier.report_mission(start, "ABORTED")
        skyhaul.missions.wait_for(live.id, MissionState.ABORTED)
        for mission in (first, second, live):
            api.remove(mission.id)  # a bulk delete may have removed some already

    def test_admin_reaches_fleet_missions_alerts_and_logs_from_the_top_navigation(
        self, skyhaul: Skyhaul
    ) -> None:
        ui = skyhaul.ui
        ui.fleet.open().nav.open("Fleet")
        expect(ui.drones.locators.heading).to_be_visible()

        ui.drones.nav.open("Missions")
        expect(ui.missions.locators.heading).to_be_visible()

        ui.missions.nav.open("Alerts")
        expect(ui.alerts.locators.heading).to_be_visible()

        ui.alerts.nav.open("Logs")
        expect(ui.logs.locators.heading).to_be_visible()

    def test_logs_list_the_commands_and_mission_events_of_a_mission_newest_first(
        self, skyhaul: Skyhaul, history: History
    ) -> None:
        logs = skyhaul.ui.logs.open()

        logs.commands.filter_by_drone(history.drone.id)
        sent = skyhaul.dispatcher.api.drones.commands(history.drone.id)  # newest first
        assert {"START_MISSION", "RETURN_HOME"} <= {command.type for command in sent}
        types = logs.commands.table.locators.column("type")
        expect(types).to_have_text([command.type for command in sent])

        logs.show_events()
        logs.events.filter_by_mission(history.live.id)
        stored = skyhaul.dispatcher.api.missions.events(history.live.id)  # oldest first
        kinds = logs.events.table.locators.column("kind")
        expect(kinds).to_have_text([event.kind for event in reversed(stored)])

    def test_bulk_delete_removes_the_selected_finished_missions_and_a_live_one_cannot_be_selected(
        self, skyhaul: Skyhaul, history: History
    ) -> None:
        dispatcher = skyhaul.dispatcher
        missions_page = dispatcher.ui.missions.open()
        missions_page.filter_by_drone(history.drone.id)
        for mission in (*history.finished, history.live):
            expect(missions_page.row(mission.id).locators.root).to_be_visible()
        expect(missions_page.table.locators.checkbox(history.live.id)).to_be_disabled()
        for mission in history.finished:
            missions_page.table.select(mission.id)

        missions_page.delete_selected()

        for mission in history.finished:
            expect(missions_page.row(mission.id).locators.root).to_have_count(0)
            dispatcher.api.missions.read_removed(mission.id)
        expect(missions_page.row(history.live.id).locators.root).to_be_visible()
        assert dispatcher.api.missions.get(history.live.id).state is not MissionState.ABORTED

    def test_dispatcher_has_no_logs_link_is_sent_away_from_the_logs_and_the_server_refuses_them(
        self, skyhaul: Skyhaul
    ) -> None:
        dispatcher = skyhaul.dispatcher
        skyhaul.api.commands.read_log()  # the admin may: so the refusal below is about the role
        fleet_page = dispatcher.ui.fleet.open()
        expect(fleet_page.nav.locators.link("Missions")).to_be_visible()  # the bar is drawn
        expect(fleet_page.nav.locators.link("Logs")).to_have_count(0)

        dispatcher.ui.logs.visit()

        expect(fleet_page.locators.fleet_map).to_be_visible()
        expect(dispatcher.ui.logs.locators.heading).to_have_count(0)
        with pytest.raises(ApiError) as refused:
            dispatcher.api.commands.read_log()
        assert refused.value.status == 403
