"""A chat launch reaches the real simulator and the ingestor records its ACK."""

from typing import NamedTuple

import pytest

from tests.client.client import VisitorSession
from tests.client.models import FINAL_COMMAND_STATUSES, CommandStatus, GeoPoint, SandboxState
from tests.infra.skyhaul import Skyhaul


class PendingFlight(NamedTuple):
    visitor: VisitorSession
    proposal_id: str
    drone_id: str


@pytest.mark.real_sim
class TestCopilot:
    @pytest.fixture
    def pending_flight(self, skyhaul: Skyhaul) -> PendingFlight:
        visitor = skyhaul.new_api_visitor()
        # Close to Azrieli Towers and within the demo area. With no patrol the launch
        # starts from a stable landed state throughout proposal and confirmation.
        run = visitor.api.sandbox.start(positions=[GeoPoint(lat=32.0745, lon=34.7912)])
        skyhaul.waiter.wait_until(
            visitor.api.sandbox.current,
            lambda sandbox: sandbox is not None and sandbox.state is SandboxState.RUNNING,
            description="the visitor's sandbox to start",
        )
        (drone_id,) = run.drone_ids
        skyhaul.waiter.wait_until(
            lambda: visitor.api.drones.get(drone_id).data,
            lambda drone: drone.state is not None and drone.state.flight_state == "LANDED",
            description="the first landed telemetry",
        )
        message = skyhaul.scripted_chat.reply_to(
            "Send drone 1 to Azrieli Towers.",
            actions=[{"type": "fly_to", "drone_id": drone_id, "place_id": "azrieli-towers"}],
        )
        proposal = visitor.api.copilot.propose(message, adult_notice_accepted=True)
        return PendingFlight(visitor, proposal.proposal_id, drone_id)

    def test_confirmed_chat_launch_is_acknowledged_by_the_drone(
        self, skyhaul: Skyhaul, pending_flight: PendingFlight
    ) -> None:
        visitor, proposal_id, drone_id = pending_flight

        result = visitor.api.copilot.confirm(proposal_id)

        assert result.failed is None
        (launch,) = result.accepted
        command = skyhaul.waiter.wait_until(
            lambda: visitor.api.commands.get(launch.command_ids[-1]).data,
            lambda command: command.status in FINAL_COMMAND_STATUSES,
            description="the drone's reply to the confirmed chat launch",
        )
        assert (command.type, command.status, command.drone_id, command.requested_by) == (
            "START_MISSION",
            CommandStatus.ACKED,
            drone_id,
            visitor.user.id,
        )
