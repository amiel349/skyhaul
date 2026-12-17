"""The full pages of the console: reached from the top bar, what the Logs show, a bulk
delete, the guard on the Logs page, and feedback sent from the header (issue 230).

The tables list other tests' rows too: each test narrows them to its own drone or mission.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import NamedTuple

import pytest
from playwright.sync_api import expect

from tests.client.models import (
    FINAL_COMMAND_STATUSES,
    Command,
    Mission,
    MissionEvent,
    MissionState,
    StaffRole,
    Waypoint,
)
from tests.infra.drones.fake import FakeDrone
from tests.ui.infra.facade import UiSkyhaul

HOP_DEGREES = 0.0004
"""About 45 m: nothing flies here, the drone is played by the test."""
LOW_ALTITUDE_M = 8
SENT_ORDER = ("ARM", "START_MISSION", "RETURN_HOME")
"""The order ``History`` sends its commands in: the launch arms the landed drone and starts the
mission, then the abort sends RETURN_HOME."""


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
    """The drone's commands, newest first by the order they were sent in (``SENT_ORDER``), not
    by the order the API listed them in."""
    events: tuple[MissionEvent, ...]
    """The live mission's events, newest first by time and then id (the product's own meaning
    of newest, from the fields of each event), not by the order the API listed them in."""


class TestConsolePages:
    @pytest.fixture
    def history(self, skyhaul: UiSkyhaul) -> Iterator[History]:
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
    def logged(self, skyhaul: UiSkyhaul, history: History) -> Logged:
        """Waits until the drone has answered every command and the ingestor has stored what
        followed, so the Logs page is compared with a settled server."""
        api = skyhaul.dispatcher.api
        sent = skyhaul.waiter.wait_until(
            lambda: api.drones.commands(history.drone.id),
            lambda listed: (
                {"START_MISSION", "RETURN_HOME"} <= {c.type for c in listed}
                and all(c.status in FINAL_COMMAND_STATUSES for c in listed)
            ),
            description=f"the drone's replies to the commands of {history.live.id}",
        )
        commands = tuple(sorted(sent, key=lambda c: SENT_ORDER.index(c.type), reverse=True))
        events = tuple(
            sorted(api.missions.events(history.live.id), key=lambda e: (e.ts, e.id), reverse=True)
        )
        return Logged(history, commands, events)

    def test_admin_reaches_fleet_missions_alerts_and_logs_from_the_top_navigation(
        self, skyhaul: UiSkyhaul
    ) -> None:
        skyhaul.ui.fleet.open()

        for page in (
            skyhaul.ui.drones,
            skyhaul.ui.missions,
            skyhaul.ui.alerts,
            skyhaul.ui.logs,
        ):
            page.open(via_ui=True)
            # The top bar shows where you are.
            expect(page.nav_link).to_have_attribute("aria-current", "page")

    def test_logs_list_the_drones_commands_newest_first(
        self, skyhaul: UiSkyhaul, logged: Logged
    ) -> None:
        logs_page = skyhaul.ui.logs.open()

        logs_page.commands.filter_by_drone(logged.history.drone.id)

        table = logs_page.commands.table.locators
        expect(table.rows).to_have_count(len(logged.commands))
        for position, command in enumerate(logged.commands):
            expect(table.row_at(position, command.id)).to_be_visible()

    def test_logs_list_the_missions_events_newest_first(
        self, skyhaul: UiSkyhaul, logged: Logged
    ) -> None:
        logs_page = skyhaul.ui.logs.open()
        logs_page.show_events()

        logs_page.events.filter_by_mission(logged.history.live.id)

        table = logs_page.events.table.locators
        expect(table.rows).to_have_count(len(logged.events))
        for position, event in enumerate(logged.events):
            expect(table.row_at(position, str(event.id))).to_be_visible()

    def test_bulk_delete_removes_the_selected_finished_missions_and_keeps_the_live_one(
        self, skyhaul: UiSkyhaul, history: History
    ) -> None:
        dispatcher = skyhaul.dispatcher
        missions_page = dispatcher.ui.missions.open()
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

    def test_dispatcher_opening_the_logs_is_sent_to_the_map(self, skyhaul: UiSkyhaul) -> None:
        dispatcher = skyhaul.dispatcher

        dispatcher.ui.logs.visit()

        expect(dispatcher.ui.fleet.locators.fleet_map).to_be_visible()
        expect(dispatcher.ui.logs.locators.heading).to_have_count(0)

    def test_user_sends_feedback_from_the_header_and_the_admin_receives_it(
        self, skyhaul: UiSkyhaul
    ) -> None:
        # A user of the test's own: the per-user limit counts only what this test sends.
        sender = skyhaul.new_actor(StaffRole.VIEWER)
        marker = f"e2e-feedback-{uuid.uuid4().hex[:12]}"
        missions_page = sender.ui.missions.open()

        missions_page.feedback.send(4, f"The map is clear {marker}")

        expect(missions_page.feedback.locators.thanks).to_have_text("Thanks, sent.")
        (stored,) = skyhaul.api.feedback.matching(marker)
        assert (stored.rating, stored.message, stored.role) == (
            4,
            f"The map is clear {marker}",
            "viewer",
        )
