"""A visitor uses chat to fly a drone in their real simulation."""

from typing import NamedTuple

import pytest
from playwright.sync_api import expect

from tests.infra.api.models import GeoPoint, MissionState, SandboxState
from tests.infra.skyhaul import Skyhaul
from tests.infra.ui.pages.fleet import FleetPage
from tests.infra.visitor import Visitor

HOME = GeoPoint(lat=32.0731, lon=34.7912)
DESTINATION = GeoPoint(lat=32.0740, lon=34.7912)


class ChatFlight(NamedTuple):
    visitor: Visitor
    page: FleetPage
    drone_id: str
    message: str


@pytest.mark.real_sim
class TestCopilotChat:
    @pytest.fixture
    def chat_flight(self, skyhaul: Skyhaul) -> ChatFlight:
        visitor = skyhaul.new_visitor()
        page = visitor.ui.fleet.open()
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
