"""A visitor of the public demo runs their own simulation: it starts by itself, takes a
command, is restarted and stopped.

The visitor's browser context records nothing: the access, refresh and CSRF secrets of a
visitor are issued inside the browser, where no scrubber has yet been shown to remove them
from a trace or a video. A failure leaves the redacted browser log and service log lines.
"""

from __future__ import annotations

import re
from typing import NamedTuple

import pytest
from playwright.sync_api import expect

from tests.infra.api.models import CommandStatus, SandboxState
from tests.infra.skyhaul import Databases, Skyhaul

FLIGHT_STATE = re.compile(r"^[A-Z_]+$")
"""Any flight state in words. Which one a patrolling drone is in depends on the moment."""
SPEED_MPS = 10


class Footprint(NamedTuple):
    """What a simulation's namespace holds: rows in the database, keys in Redis."""

    drones: int
    missions: int
    commands: int
    alerts: int
    drone_state_keys: int
    limiter_keys: int


NOTHING = Footprint(0, 0, 0, 0, 0, 0)


def footprint_of(db: Databases, namespace: str) -> Footprint:
    rows = db.postgres.namespace_rows(namespace)
    keys = db.redis.sandbox_keys(namespace)
    return Footprint(
        rows.drones,
        rows.missions,
        rows.commands,
        rows.alerts,
        len(keys.drone_state),
        len(keys.limiter),
    )


@pytest.mark.real_sim
class TestVisitorSimulation:
    def test_visitor_starts_commands_restarts_and_stops_a_simulation_and_stop_removes_its_data(
        self, skyhaul: Skyhaul
    ) -> None:
        visitor = skyhaul.new_visitor()

        # Open the page: the app starts the visitor's session and a patrolling fleet by itself.
        fleet_page = visitor.ui.fleet.open()
        simulation = fleet_page.simulation
        expect(simulation.locators.state).to_have_text("Running")
        expect(simulation.locators.drone_count).to_have_text("5 drones")
        first = visitor.wait_for_simulation(SandboxState.RUNNING)
        assert (first.drone_count, len(first.drone_ids)) == (5, 5)
        courier_id = first.drone_ids[0]
        visitor.wait_until_patrolling(courier_id)
        courier = fleet_page.fleet_list.row(courier_id)
        expect(courier.locators.flight_state).to_have_text(FLIGHT_STATE)

        # Break something: the drone's next command is refused, and the page shows it.
        courier.select()
        fleet_page.break_something.reject_next_command()
        expect(fleet_page.break_something.locators.done).not_to_be_empty()
        fleet_page.command_form.send("SET_SPEED", {"speed_mps": SPEED_MPS})
        expect(fleet_page.command_log.latest.locators.type).to_have_text("SET_SPEED")
        sent = visitor.api.drones.commands(courier_id)[0]
        refused = fleet_page.command_log.row(sent.id)
        expect(refused.status.locators.text).to_have_text("NACKED")
        expect(refused.locators.nack_reason).to_have_text("INJECTED")
        stored = visitor.api.commands.get(sent.id)
        assert (stored.type, stored.status, stored.nack_reason) == (
            "SET_SPEED",
            CommandStatus.NACKED,
            "INJECTED",
        )
        assert stored.requested_by == visitor.user.id

        # Restart with one drone: a new namespace, and its fleet is live.
        simulation.restart(drones=1)
        second = visitor.wait_for_simulation(SandboxState.RUNNING, other_than=first.namespace)
        assert (second.drone_count, len(second.drone_ids)) == (1, 1)
        (drone_id,) = second.drone_ids
        assert drone_id not in first.drone_ids
        visitor.wait_until_live(drone_id)
        expect(simulation.locators.drone_count).to_have_text("1 drone")
        expect(fleet_page.fleet_list.row(drone_id).locators.flight_state).to_have_text(FLIGHT_STATE)
        expect(courier.locators.root).to_have_count(0)

        # Stop: what the second run held was there, and is gone once it is STOPPED.
        held = footprint_of(skyhaul.db, second.namespace)
        assert (held.drones, held.missions, held.drone_state_keys) == (1, 1, 1)
        assert held.commands > 0
        assert skyhaul.db.redis.live_state(drone_id) is not None
        simulation.stop()
        visitor.wait_for_simulation(SandboxState.STOPPED)
        expect(simulation.locators.state).to_have_text("Stopped")
        assert footprint_of(skyhaul.db, second.namespace) == NOTHING
        assert skyhaul.db.redis.live_state(drone_id) is None
        ended = skyhaul.db.postgres.sandbox(second.namespace)
        assert ended is not None
        assert (ended.state, ended.drone_count) == ("STOPPED", 1)
