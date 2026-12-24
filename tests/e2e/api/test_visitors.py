"""Visitors of the public demo, through the API of the deployed stack: their own simulation, and
that nothing of another visitor reaches them. What each sees on the open page is
``tests/e2e/ui/test_visitor_simulation.py``."""

from __future__ import annotations

from http import HTTPStatus
from typing import NamedTuple

import pytest

from tests.client.client import VisitorSession
from tests.client.events.listener import EventListener
from tests.client.models import CommandStatus, Drone, SandboxState
from tests.infra.skyhaul import Skyhaul

DRONE_STATE = "drone.state"


class Visit(NamedTuple):
    """A visitor whose one-drone simulation is running, with the drone on the ground."""

    visitor: VisitorSession
    drone: Drone


def start_visit(skyhaul: Skyhaul) -> Visit:
    visitor = skyhaul.new_api_visitor()
    return Visit(visitor, start_simulation(skyhaul, visitor))


def start_simulation(skyhaul: Skyhaul, visitor: VisitorSession) -> Drone:
    """Starts a one-drone simulation, in place of the one that runs if there is one, and
    returns its drone once it is RUNNING."""
    run = visitor.api.sandbox.start(drone_count=1).data
    skyhaul.waiter.wait_until(
        lambda: visitor.api.sandbox.current().data,
        lambda sandbox: (sandbox.namespace, sandbox.state) == (run.namespace, SandboxState.RUNNING),
        description="the visitor's sandbox to start",
    )
    (drone_id,) = run.drone_ids
    return visitor.api.drones.get(drone_id).data


def fleet_of(visitor: VisitorSession) -> list[str]:
    return [drone.id for drone in visitor.api.drones.list().data.items]


def wait_for_new_heartbeat(events: EventListener, drone: Drone) -> None:
    """Until the listener is pushed a heartbeat of ``drone`` later than all it has had."""
    known = {
        event.data["state"]["last_heartbeat_at"] for event in events.arrived(DRONE_STATE, drone.id)
    }
    events.wait_for(
        DRONE_STATE,
        drone.id,
        lambda data: data["state"]["last_heartbeat_at"] not in known | {None},
        description=f"a new heartbeat of {drone.id}",
    )


@pytest.mark.real_sim
class TestVisitors:
    @pytest.fixture
    def two_visits(self, skyhaul: Skyhaul) -> tuple[Visit, Visit]:
        return start_visit(skyhaul), start_visit(skyhaul)

    def test_visitor_is_told_another_visitors_drone_does_not_exist(
        self, two_visits: tuple[Visit, Visit]
    ) -> None:
        a, b = two_visits

        # The drone exists and its owner is served it, so the refusal below is about who asks.
        assert b.visitor.api.drones.get(b.drone.id).data.id == b.drone.id
        response = a.visitor.api.drones.get(b.drone.id)
        assert (
            response.status_code == HTTPStatus.NOT_FOUND
        )  # not 403: the server does not confirm it exists
        assert response.error == "not_found"

    def test_restart_of_one_visitors_simulation_leaves_the_others_live_updates_and_fleet_untouched(
        self, skyhaul: Skyhaul, two_visits: tuple[Visit, Visit]
    ) -> None:
        a, b = two_visits
        # Open across the restart, as B's page is: the server ending the socket fails this
        # listener, and it keeps what B is sent about any visitor's drone.
        b_events = skyhaul.events.listen(b.visitor, b.drone, every_sandbox=True)
        wait_for_new_heartbeat(b_events, b.drone)

        a_new = start_simulation(skyhaul, a.visitor)

        assert a_new.id not in (a.drone.id, b.drone.id)
        wait_for_new_heartbeat(b_events, b.drone)
        assert fleet_of(b.visitor) == [b.drone.id]
        assert fleet_of(a.visitor) == [a_new.id]
        # And after it each hears its own drone live, and nothing of the other's.
        a_events = skyhaul.events.listen(a.visitor, a_new, every_sandbox=True)
        for _ in range(2):  # the second one comes after the other drone's was pushed
            wait_for_new_heartbeat(a_events, a_new)
            wait_for_new_heartbeat(b_events, b.drone)
        assert {event.drone_id for event in a_events.received(DRONE_STATE)} == {a_new.id}
        assert {event.drone_id for event in b_events.received(DRONE_STATE)} == {b.drone.id}

    def test_command_after_the_reject_next_fault_ends_nacked_with_the_injected_reason(
        self, skyhaul: Skyhaul
    ) -> None:
        visitor, drone = start_visit(skyhaul)
        events = skyhaul.events.listen(visitor, drone)

        assert visitor.api.sandbox.fault(drone.id, "NACK_NEXT").status_code == HTTPStatus.ACCEPTED
        sent = visitor.api.drones.send(drone.id, "SET_SPEED", {"speed_mps": 10}).data

        pushed = events.wait_for_command_end(sent)
        assert (pushed.status, pushed.nack_reason) == (CommandStatus.NACKED, "INJECTED")
        stored = visitor.api.commands.get(sent.id).data
        assert (stored.type, stored.status, stored.nack_reason, stored.requested_by) == (
            "SET_SPEED",
            CommandStatus.NACKED,
            "INJECTED",
            visitor.user.id,
        )
