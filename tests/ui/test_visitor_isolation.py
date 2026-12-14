"""Two visitors of the public demo at the same time see only their own drones, on the open
page and through the API, and one visitor's restart does not reach the other.

Each test has two visitors of its own: both pages are open and both simulations are running
and patrolling. Neither visitor's browser context records anything (see
``test_visitor_simulation.py``).
"""

from __future__ import annotations

import re
from typing import NamedTuple

import pytest
from playwright.sync_api import expect

from tests.infra.api.models import Sandbox, SandboxState
from tests.infra.api.transport import ApiError
from tests.ui.infra.facade import UiSkyhaul
from tests.ui.infra.pages.fleet import FleetPage
from tests.ui.infra.visitor import Visitor

FLIGHT_STATE = re.compile(r"^[A-Z_]+$")
"""Any flight state in words. Which one a patrolling drone is in depends on the moment."""


class Visit(NamedTuple):
    """A visitor whose page is open and whose first fleet is patrolling."""

    visitor: Visitor
    page: FleetPage
    run: Sandbox


class TwoVisits(NamedTuple):
    a: Visit
    b: Visit


def open_visit(skyhaul: UiSkyhaul) -> Visit:
    visitor = skyhaul.new_visitor()
    page = visitor.ui.fleet.start_first_simulation()
    run = visitor.wait_for_simulation(SandboxState.RUNNING)
    visitor.wait_until_patrolling(run.drone_ids[0])
    return Visit(visitor, page, run)


def expect_live_sightings_of(fleet_page: FleetPage, drone_ids: tuple[str, ...]) -> None:
    """Every drone is in the list with a flight state: its telemetry reached this page."""
    for drone_id in drone_ids:
        expect(fleet_page.fleet_list.row(drone_id).locators.flight_state).to_have_attribute(
            "data-state", FLIGHT_STATE
        )


def expect_no_rows_of(fleet_page: FleetPage, drone_ids: tuple[str, ...]) -> None:
    for drone_id in drone_ids:
        expect(fleet_page.fleet_list.row(drone_id).locators.root).to_have_count(0)


@pytest.mark.real_sim
class TestVisitorIsolation:
    @pytest.fixture
    def two_visits(self, skyhaul: UiSkyhaul) -> TwoVisits:
        """Two visitors at once, each with a page open and a patrolling five-drone fleet. New
        for every test: the second test restarts one of them."""
        return TwoVisits(open_visit(skyhaul), open_visit(skyhaul))

    def test_each_visitor_sees_only_their_own_drones_on_the_open_page(
        self, two_visits: TwoVisits
    ) -> None:
        a, b = two_visits
        assert not set(a.run.drone_ids) & set(b.run.drone_ids)

        # Seen live first, so that "no row" below is not just a page that shows nothing.
        expect_live_sightings_of(a.page, a.run.drone_ids)
        expect_live_sightings_of(b.page, b.run.drone_ids)

        expect_no_rows_of(a.page, b.run.drone_ids)
        expect_no_rows_of(b.page, a.run.drone_ids)
        with pytest.raises(ApiError) as refused:
            a.visitor.api.drones.get(b.run.drone_ids[0])
        assert refused.value.status == 404  # not 403: the server does not confirm it exists

    def test_restart_of_one_visitors_simulation_leaves_the_others_live_updates_and_fleet_untouched(
        self, two_visits: TwoVisits
    ) -> None:
        a, b = two_visits
        b_drone = b.run.drone_ids[0]
        b.page.fleet_list.row(b_drone).select()
        expect_live_sightings_of(b.page, b.run.drone_ids)

        a.page.simulation.restart(drones=1)

        second = a.visitor.wait_for_simulation(SandboxState.RUNNING, other_than=a.run.namespace)
        (a_new_drone,) = second.drone_ids
        expect_live_sightings_of(a.page, second.drone_ids)
        # B keeps getting live updates without a reload. The page never re-reads the fleet
        # while its run is RUNNING (stores/sandbox.ts `schedulePoll`), so a new heartbeat time
        # can only be a `drone.state` event over B's own socket (stores/fleet.ts `applyState`).
        heartbeat = b.page.drone_panel.locators.last_heartbeat
        # The text says "2 s ago"; the moment itself is the time element's datetime.
        last_seen = heartbeat.get_attribute("datetime")
        expect(heartbeat).not_to_have_attribute("datetime", last_seen or "")
        expect_live_sightings_of(b.page, b.run.drone_ids)
        expect_no_rows_of(b.page, second.drone_ids)
        expect_no_rows_of(a.page, b.run.drone_ids)
        assert a_new_drone not in b.run.drone_ids
