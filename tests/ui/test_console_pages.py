"""The full pages of the console: reached from the top bar, what the Logs show, a bulk
delete, and the guard on the Logs page.

The tables list other tests' rows too: each test narrows them to its own drone or mission.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import NamedTuple

import pytest
from playwright.sync_api import expect

from tests.infra.api.models import (
    FINAL_COMMAND_STATUSES,
    Command,
    Mission,
    MissionEvent,
    MissionState,
    Waypoint,
)
from tests.infra.drones.fake import FakeDrone
from tests.infra.skyhaul import Skyhaul

HOP_DEGREES = 0.0004
"""About 45 m: nothing flies here, the drone is played by the test."""
LOW_ALTITUDE_M = 8


class History(NamedTuple):
    drone: FakeDrone
    finished: tuple[Mission, Mission]
    """Two missions that were planned and cancelled: over."""
    live: Mission
    """Launched, then aborted with RETURN_HOME: the drone has not reported its end, so it is
    still live."""


class Logged(NamedTuple):
    """What the server stored for ``History``, once it has stopped changing."""

    history: History
    commands: tuple[Command, ...]
    """The drone's commands, newest first."""
    events: tuple[MissionEvent, ...]
    """The live mission's events, newest first."""


class TestConsolePages:
    @pytest.fixture
    def history(self, skyhaul: Skyhaul) -> Iterator[History]:
        """What a dispatcher left behind on one drone: two finished missions and a live one.
        Removed after the test, the live one once the drone has reported its end. Only quick
        API calls run before the yield; the waits are in ``logged``."""
        courier = skyhaul.drones.fake()
        api = skyhaul.dispatcher.api.missions
        route = [
            Waypoint(
                lat=courier.home.lat + HOP_DEGREES, lon=courier.home.lon, altitude_m=LOW_ALTITUDE_M
            )
        ]
        first, second = (
            api.cancel(api.create(courier.id, route, start=False).id) for _ in range(2)
        )
        live = api.create(courier.id, route, start=True)
        api.abort(live.id)
        yield History(courier, (first, second), live)
        courier.report_mission(courier.wait_for_command("START_MISSION"), "ABORTED")
        skyhaul.missions.wait_for(live.id, MissionState.ABORTED)
        for mission in (first, second, live):
            api.remove(mission.id)  # a bulk delete may have removed some already

    @pytest.fixture
    def logged(self, skyhaul: Skyhaul, history: History) -> Logged:
        """Waits until the drone has answered every command and the ingestor has stored what
        followed, so the Logs page is compared with a settled server."""
        api = skyhaul.dispatcher.api
        commands = skyhaul.waiter.wait_until(
            lambda: api.drones.commands(history.drone.id),
            lambda sent: (
                {"START_MISSION", "RETURN_HOME"} <= {c.type for c in sent}
                and all(c.status in FINAL_COMMAND_STATUSES for c in sent)
            ),
            description=f"the drone's replies to the commands of {history.live.id}",
        )
        events = api.missions.events(history.live.id)  # oldest first
        return Logged(history, commands, tuple(reversed(events)))

    def test_admin_reaches_fleet_missions_alerts_and_logs_from_the_top_navigation(
        self, skyhaul: Skyhaul
    ) -> None:
        skyhaul.fleet_page.open()

        drones_page = skyhaul.drones_page.open(via_ui=True)
        expect(drones_page.locators.heading).to_be_visible()

        missions_page = skyhaul.missions_page.open(via_ui=True)
        expect(missions_page.locators.heading).to_be_visible()

        alerts_page = skyhaul.alerts_page.open(via_ui=True)
        expect(alerts_page.locators.heading).to_be_visible()

        logs_page = skyhaul.logs_page.open(via_ui=True)
        expect(logs_page.locators.heading).to_be_visible()

    def test_logs_list_the_drones_commands_newest_first(
        self, skyhaul: Skyhaul, logged: Logged
    ) -> None:
        logs_page = skyhaul.logs_page.open()

        logs_page.commands.filter_by_drone(logged.history.drone.id)

        table = logs_page.commands.table.locators
        expect(table.rows).to_have_count(len(logged.commands))
        for position, command in enumerate(logged.commands):
            expect(table.row_at(position, command.id)).to_be_visible()

    def test_logs_list_the_missions_events_newest_first(
        self, skyhaul: Skyhaul, logged: Logged
    ) -> None:
        logs_page = skyhaul.logs_page.open()
        logs_page.show_events()

        logs_page.events.filter_by_mission(logged.history.live.id)

        table = logs_page.events.table.locators
        expect(table.rows).to_have_count(len(logged.events))
        for position, event in enumerate(logged.events):
            expect(table.row_at(position, str(event.id))).to_be_visible()

    def test_bulk_delete_removes_the_selected_finished_missions_and_keeps_the_live_one(
        self, skyhaul: Skyhaul, history: History
    ) -> None:
        dispatcher = skyhaul.dispatcher
        missions_page = dispatcher.missions_page.open()
        missions_page.filter_by_drone(history.drone.id)
        for mission in (*history.finished, history.live):
            expect(missions_page.row(mission.id).locators.root).to_be_visible()
        for mission in history.finished:
            missions_page.table.select(mission.id)

        missions_page.delete_selected()

        for mission in history.finished:
            expect(missions_page.row(mission.id).locators.root).to_have_count(0)
            dispatcher.api.missions.read_removed(mission.id)
        expect(missions_page.row(history.live.id).locators.root).to_be_visible()
        kept = skyhaul.db.postgres.mission(history.live.id)
        assert kept is not None
        assert kept.deleted is False

    def test_dispatcher_opening_the_logs_is_sent_to_the_map(self, skyhaul: Skyhaul) -> None:
        dispatcher = skyhaul.dispatcher

        dispatcher.logs_page.visit()

        expect(dispatcher.fleet_page.locators.fleet_map).to_be_visible()
        expect(dispatcher.logs_page.locators.heading).to_have_count(0)
