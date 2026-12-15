"""A visitor of the public demo runs their own simulation: nothing starts until they press
Start simulation; then it takes a command or a chat flight, is restarted and stopped.

One behaviour per test, so that a failure early on does not hide what comes after it. Each
test has a visitor and a simulation of its own, as a test that changes a simulation must.

The visitor's browser context records nothing: the access, refresh and CSRF secrets of a
visitor are issued inside the browser, where no scrubber has yet been shown to remove them
from a trace or a video. A failure leaves the redacted browser log and service log lines.
"""

from __future__ import annotations

import re
from typing import NamedTuple

import pytest
from playwright.sync_api import expect

from tests.infra.api.models import CommandStatus, GeoPoint, MissionState, Sandbox, SandboxState
from tests.infra.skyhaul import Databases
from tests.ui.infra.facade import UiSkyhaul
from tests.ui.infra.pages.fleet import FleetPage
from tests.ui.infra.visitor import Visitor

FLIGHT_STATE = re.compile(r"^[A-Z_]+$")
"""Any flight state in words. Which one a patrolling drone is in depends on the moment."""
SPEED_MPS = 10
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


@pytest.mark.real_sim
class TestVisitorSimulation:
    @pytest.fixture
    def visit(self, skyhaul: UiSkyhaul) -> Visit:
        """The way in that the tests below start from, as a person would: open the page, press
        Start simulation and wait until the patrol is ACTIVE, so a fault set up afterwards
        cannot be spent on one of the drone's own start commands. New for every test: it
        changes its simulation."""
        visitor = skyhaul.new_visitor()
        page = visitor.ui.fleet.start_first_simulation()
        first = visitor.wait_for_simulation(SandboxState.RUNNING)
        visitor.wait_until_patrolling(first.drone_ids[0])
        return Visit(visitor, page, first)

    def test_opening_the_page_welcomes_the_visitor_and_starts_nothing(
        self, skyhaul: UiSkyhaul
    ) -> None:
        visitor = skyhaul.new_visitor()
        fleet_page = visitor.ui.fleet

        fleet_page.visit()

        expect(fleet_page.welcome.locators.title).to_be_visible()
        expect(fleet_page.welcome.locators.start_button).to_be_visible()
        # The card shows once the app has read the visitor's simulation: had it started one,
        # the server would hold it by now.
        assert visitor.api.sandbox.current() is None
        # The page is all there around the card, with nothing yet to be live or offline about.
        expect(fleet_page.locators.fleet_map).to_be_visible()
        expect(fleet_page.locators.fleet_list).to_be_visible()
        expect(fleet_page.locators.connection_badge).to_have_count(0)

    def test_start_simulation_starts_a_five_drone_simulation_that_patrols(
        self, skyhaul: UiSkyhaul
    ) -> None:
        visitor = skyhaul.new_visitor()

        fleet_page = visitor.ui.fleet.start_first_simulation()

        expect(fleet_page.simulation.locators.state).to_have_text("Running")
        expect(fleet_page.simulation.locators.drone_count).to_have_text("5")
        first = visitor.wait_for_simulation(SandboxState.RUNNING)
        assert (first.drone_count, len(first.drone_ids)) == (FIRST_FLEET_SIZE, FIRST_FLEET_SIZE)
        courier_id = first.drone_ids[0]
        visitor.wait_until_patrolling(courier_id)
        courier = fleet_page.fleet_list.row(courier_id)
        expect(courier.locators.flight_state).to_have_attribute("data-state", FLIGHT_STATE)

    def test_command_after_the_reject_next_fault_is_shown_nacked_with_the_injected_reason(
        self, visit: Visit
    ) -> None:
        visitor, fleet_page, first = visit
        courier_id = first.drone_ids[0]

        fleet_page.fleet_list.row(courier_id).select()
        fleet_page.break_something.reject_next_command()
        expect(fleet_page.break_something.locators.done).not_to_be_empty()
        fleet_page.command_form.send("SET_SPEED", {"speed_mps": SPEED_MPS})

        expect(fleet_page.command_log.latest.locators.type).to_have_text("Set speed")
        sent = visitor.api.drones.commands(courier_id)[0]
        refused = fleet_page.command_log.row(sent.id)
        expect(refused.status.locators.text).to_have_attribute("data-state", "NACKED")
        expect(refused.locators.nack_reason).to_have_text("Simulated rejection")
        stored = visitor.api.commands.get(sent.id)
        assert (stored.type, stored.status, stored.nack_reason) == (
            "SET_SPEED",
            CommandStatus.NACKED,
            "INJECTED",
        )
        assert stored.requested_by == visitor.user.id

    def test_restart_with_one_drone_replaces_the_fleet_with_a_new_live_one(
        self, visit: Visit
    ) -> None:
        visitor, fleet_page, first = visit
        simulation = fleet_page.simulation
        old_row = fleet_page.fleet_list.row(first.drone_ids[0])

        simulation.restart(drones=1)

        second = visitor.wait_for_simulation(SandboxState.RUNNING, other_than=first.namespace)
        assert (second.drone_count, len(second.drone_ids)) == (1, 1)
        (drone_id,) = second.drone_ids
        assert drone_id not in first.drone_ids
        visitor.wait_until_live(drone_id)
        expect(simulation.locators.drone_count).to_have_text("1")
        expect(fleet_page.fleet_list.row(drone_id).locators.flight_state).to_have_attribute(
            "data-state", FLIGHT_STATE
        )
        expect(old_row.locators.root).to_have_count(0)

    def test_restart_delivers_live_updates_for_the_new_drone(self, visit: Visit) -> None:
        visitor, fleet_page, first = visit

        # Landed, so that the page can show the drone arming: a patrolling one is armed already.
        fleet_page.simulation.restart(drones=1, patrols=False)

        second = visitor.wait_for_simulation(SandboxState.RUNNING, other_than=first.namespace)
        (drone_id,) = second.drone_ids
        fleet_page.fleet_list.row(drone_id).select()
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
        (sent,) = visitor.api.drones.commands(drone_id)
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
        # The rows are gone. The Redis keys are not asserted here: telemetry that was queued
        # before the reset can still be written once the stop has deleted them (issue #149),
        # so a check right after STOPPED would race the ingestor. That the stop deletes them is
        # proven where nothing else writes: the API integration test of the stop
        # (`test_stop_is_idempotent_and_clears_the_simulator_redis_and_the_rows`).
        assert row_counts_of(skyhaul.db, first.namespace) == NO_ROWS
        ended = skyhaul.db.postgres.sandbox(first.namespace)
        assert ended is not None
        assert (ended.state, ended.drone_count) == ("STOPPED", FIRST_FLEET_SIZE)

    @pytest.fixture
    def chat_flight(self, skyhaul: UiSkyhaul) -> ChatFlight:
        visitor = skyhaul.new_visitor()
        page = visitor.ui.fleet.start_first_simulation()
        first = visitor.wait_for_simulation(SandboxState.RUNNING)
        # Start close enough to the destination to fly the entire route during the test.
        visitor.api.sandbox.start(positions=[HOME])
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
        (mission,) = visitor.api.missions.list(drone_id=drone_id)
        flown = visitor.missions.wait_for(mission.id, MissionState.COMPLETED)
        assert (flown.waypoints[0].lat, flown.waypoints[0].lon) == (
            DESTINATION.lat,
            DESTINATION.lon,
        )
