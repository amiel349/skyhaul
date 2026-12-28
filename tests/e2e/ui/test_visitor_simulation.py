"""A visitor of the public demo runs their own simulation: it starts by itself, takes a chat
flight, is restarted and stopped, and shows nothing of another visitor's. What the server alone
proves of visitors (an injected refusal, a restart that leaves another visitor alone) is
``tests/e2e/api/test_visitors.py``. The E2E stack sets no Turnstile keys, so
there is no human check here (issue #314: the API integration and component tests prove it).

One behaviour per test, so that a failure early on does not hide what comes after it. Each
test has a visitor and a simulation of its own, as a test that changes a simulation must.

The visitor's browser context records nothing: the access, refresh and CSRF secrets of a
visitor are issued inside the browser, where no scrubber has yet been shown to remove them
from a trace or a video. A failure leaves the redacted browser log and service log lines.
"""

from __future__ import annotations

import re
from http import HTTPStatus
from typing import NamedTuple

import pytest
from playwright.sync_api import expect

from tests.client.models import CommandStatus, GeoPoint, MissionState, Sandbox, SandboxState
from tests.e2e.ui.infra.facade import UiSkyhaul
from tests.e2e.ui.infra.pages.fleet import FleetPage
from tests.e2e.ui.infra.visitor import Visitor
from tests.infra.skyhaul import Databases

FLIGHT_STATE = re.compile(r"^[A-Z_]+$")
"""Any flight state in words. Which one a patrolling drone is in depends on the moment."""
FIRST_FLEET_SIZE = 5
"""What the app starts by itself."""
HOME = GeoPoint(lat=32.0731, lon=34.7912)
DESTINATION = GeoPoint(lat=32.0740, lon=34.7912)


NO_ROWS = (0, 0, 0, 0)
"""Drones, missions, commands and alerts."""


def row_counts_of(db: Databases, namespace: str) -> tuple[int, int, int, int]:
    rows = db.postgres.namespace_rows(namespace)
    return (rows.drones, rows.missions, rows.commands, rows.alerts)


def drone_state_keys_of(db: Databases, namespace: str) -> int:
    return len(db.redis.sandbox_keys(namespace).drone_state)


class Visit(NamedTuple):
    """A visitor whose page is open and whose first fleet is patrolling."""

    visitor: Visitor
    page: FleetPage
    first: Sandbox


class ChatFlight(NamedTuple):
    visitor: Visitor
    page: FleetPage
    drone_id: str
    message: str


def open_visit(skyhaul: UiSkyhaul) -> Visit:
    visitor = skyhaul.new_visitor()
    page = visitor.ui.fleet.open()
    first = visitor.wait_for_simulation(SandboxState.RUNNING)
    visitor.wait_until_patrolling(first.drone_ids[0])
    return Visit(visitor, page, first)


@pytest.mark.real_sim
class TestVisitorSimulation:
    @pytest.fixture
    def visit(self, skyhaul: UiSkyhaul) -> Visit:
        """The way in that the tests below start from, as a person would: open the page and
        wait until the patrol is ACTIVE. New for every test: it changes its simulation."""
        return open_visit(skyhaul)

    @pytest.fixture
    def two_visits(self, skyhaul: UiSkyhaul) -> tuple[Visit, Visit]:
        return open_visit(skyhaul), open_visit(skyhaul)

    def test_opening_the_page_starts_a_five_drone_simulation_that_patrols(
        self, skyhaul: UiSkyhaul
    ) -> None:
        visitor = skyhaul.new_visitor()

        fleet_page = visitor.ui.fleet.open()

        expect(fleet_page.simulation.locators.state).to_have_text("Running")
        expect(fleet_page.simulation.locators.drone_count).to_have_text("5")
        first = visitor.wait_for_simulation(SandboxState.RUNNING)
        assert (first.drone_count, len(first.drone_ids)) == (FIRST_FLEET_SIZE, FIRST_FLEET_SIZE)
        courier_id = first.drone_ids[0]
        visitor.wait_until_patrolling(courier_id)
        courier = fleet_page.fleet_list.row(courier_id)
        expect(courier.locators.flight_state).to_have_attribute("data-state", FLIGHT_STATE)
        # The first order, from the card a new visitor sees on the map: a patrolling drone
        # accepts Return home, which ends its patrol.
        fleet_page.first_action.send_home()
        expect(fleet_page.first_action.status.locators.text).to_have_attribute(
            "data-state", "ACKED"
        )
        history = visitor.api.drones.commands(courier_id).data.items
        (sent,) = [command for command in history if command.mission_id is None]
        assert (sent.type, sent.status) == ("RETURN_HOME", CommandStatus.ACKED)

    def test_restart_replaces_the_fleet_and_delivers_live_updates_for_the_new_drone(
        self, skyhaul: UiSkyhaul, visit: Visit
    ) -> None:
        visitor, fleet_page, first = visit

        # Landed, so that the page can show the drone arming: a patrolling one is armed already.
        fleet_page.simulation.restart(drones=1, patrols=False)

        second = visitor.wait_for_simulation(SandboxState.RUNNING, other_than=first.namespace)
        assert second.drone_count == 1
        (drone_id,) = second.drone_ids
        assert drone_id not in first.drone_ids
        visitor.wait_until_live(drone_id)
        expect(fleet_page.simulation.locators.drone_count).to_have_text("1")
        row = fleet_page.fleet_list.row(drone_id)
        expect(row.locators.flight_state).to_have_attribute("data-state", FLIGHT_STATE)
        for old_id in first.drone_ids:
            expect(fleet_page.fleet_list.row(old_id).locators.root).to_have_count(0)
        assert drone_state_keys_of(skyhaul.db, first.namespace) == 0  # issue #149
        row.select()
        fleet_page.drone_panel.show_details()
        expect(fleet_page.locators.live_connection).to_be_visible()
        # The page read "No" over REST (it loads the fleet when the new run is RUNNING and
        # when the socket joins). Nothing reads it again while the run is RUNNING: it only
        # polls GET /sandbox while STARTING or STOPPING (stores/sandbox.ts `schedulePoll`).
        # So "Yes" can arrive only as a `drone.state` event from the new room of the socket
        # (stores/fleet.ts `applyState`), which a polling page with a broken socket never gets.
        expect(fleet_page.drone_panel.locators.armed).to_have_text("No")
        fleet_page.command_form.send("ARM")

        expect(fleet_page.drone_panel.locators.armed).to_have_text("Yes")
        expect(fleet_page.command_log.latest.status.locators.text).to_have_attribute(
            "data-state", "ACKED"
        )
        (sent,) = visitor.api.drones.commands(drone_id).data.items
        assert (sent.type, sent.status) == ("ARM", CommandStatus.ACKED)

    def test_stop_ends_the_simulation_and_removes_its_rows(
        self, skyhaul: UiSkyhaul, visit: Visit
    ) -> None:
        visitor, fleet_page, first = visit
        courier_id = first.drone_ids[0]
        # What the simulation held was there: its drones, the patrol, commands and live state.
        held = skyhaul.db.postgres.namespace_rows(first.namespace)
        assert held.drones == FIRST_FLEET_SIZE
        assert held.missions > 0
        assert held.commands > 0
        assert drone_state_keys_of(skyhaul.db, first.namespace) > 0
        assert skyhaul.db.redis.live_state(courier_id) is not None

        fleet_page.simulation.stop()

        visitor.wait_for_simulation(SandboxState.STOPPED)
        expect(fleet_page.simulation.locators.state).to_have_text("Stopped")
        # The page stays: the map, and the list that says the run stopped and starts another.
        expect(fleet_page.fleet_list.locators.simulation_state).to_contain_text(
            "Simulation stopped."
        )
        expect(fleet_page.fleet_list.locators.start_again).to_be_visible()
        expect(fleet_page.locators.fleet_map).to_be_visible()
        # The rows are gone, and so is the live state: what was still queued does not bring it
        # back (issue #149).
        assert row_counts_of(skyhaul.db, first.namespace) == NO_ROWS
        assert drone_state_keys_of(skyhaul.db, first.namespace) == 0
        ended = skyhaul.db.postgres.sandbox(first.namespace)
        assert ended is not None
        assert (ended.state, ended.drone_count) == ("STOPPED", FIRST_FLEET_SIZE)

    def test_each_visitor_sees_only_their_own_drones_on_the_open_page(
        self, two_visits: tuple[Visit, Visit]
    ) -> None:
        (_, a_page, a_run), (_, b_page, b_run) = two_visits
        assert not set(a_run.drone_ids) & set(b_run.drone_ids)

        # Seen live first, so that "no row" below is not just a page that shows nothing.
        for page, own in ((a_page, a_run.drone_ids), (b_page, b_run.drone_ids)):
            for drone_id in own:
                expect(page.fleet_list.row(drone_id).locators.flight_state).to_have_attribute(
                    "data-state", FLIGHT_STATE
                )

        for page, others in ((a_page, b_run.drone_ids), (b_page, a_run.drone_ids)):
            for drone_id in others:
                expect(page.fleet_list.row(drone_id).locators.root).to_have_count(0)

    @pytest.fixture
    def chat_flight(self, skyhaul: UiSkyhaul) -> ChatFlight:
        visitor = skyhaul.new_visitor()
        page = visitor.ui.fleet.open()
        first = visitor.wait_for_simulation(SandboxState.RUNNING)
        # Start close enough to the destination to fly the entire route during the test.
        assert visitor.api.sandbox.start(positions=[HOME]).status_code == HTTPStatus.ACCEPTED
        sandbox = visitor.wait_for_simulation(SandboxState.RUNNING, other_than=first.namespace)
        (drone_id,) = sandbox.drone_ids
        page.reload()
        expect(page.fleet_list.row(drone_id).locators.flight_state).to_have_attribute(
            "data-state", "LANDED"
        )
        message = skyhaul.scripted_chat.reply_to(
            "Send drone 1 to Azrieli Towers",
            actions=[{"type": "fly_to", "drone_id": drone_id, "place_id": "azrieli-towers"}],
        )
        return ChatFlight(visitor, page, drone_id, message)

    def test_visitor_confirms_a_chat_flight_to_azrieli_towers(
        self, chat_flight: ChatFlight
    ) -> None:
        visitor, page, drone_id, message = chat_flight

        page.open_copilot()
        page.copilot.accept_notice()
        page.copilot.send(message)
        page.copilot.confirm()
        page.copilot.close()

        expect(page.fleet_list.row(drone_id).locators.flight_state).to_have_attribute(
            "data-state", "FLYING"
        )
        (mission,) = visitor.api.missions.list(drone_id=drone_id).data.items
        flown = visitor.missions.wait_for(mission.id, MissionState.COMPLETED)
        assert (flown.waypoints[0].lat, flown.waypoints[0].lon) == (
            DESTINATION.lat,
            DESTINATION.lon,
        )
