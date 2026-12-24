"""A drone flies where it is sent, as the page shows it: from the form to the drone and back.

How a command ends (ACKED, NACKED, TIMED_OUT) across the stack is
``tests/e2e/api/test_commands.py``.
"""

from __future__ import annotations

import re
from http import HTTPStatus

import pytest
from playwright.sync_api import expect

from tests.client.models import CommandStatus, Drone, GeoPoint
from tests.e2e.ui.infra.facade import UiSkyhaul
from tests.infra.utils.geo import distance_m

NORTH_DEGREES = 0.004
"""About 450 m: inside the geofence, and far enough that a real drone is still flying while
the test looks at it."""
CRUISE_MPS = 20
"""Fast, so the marker covers visible ground soon."""
MIN_RISE_PX = 3
"""Above the pixel of rounding, and reached after about 100 m on a map of the whole demo
area."""
SHORT_FLIGHT_DEGREES = 0.001
ARRIVAL_RADIUS_M = 3


def _hovering_at(drone: Drone, target: GeoPoint) -> bool:
    state = drone.state
    return (
        state is not None
        and state.flight_state == "HOVERING"
        and state.position is not None
        and distance_m(state.position, target) <= ARRIVAL_RADIUS_M
    )


@pytest.mark.real_sim
class TestDispatcherCommands:
    def test_one_go_to_takes_a_landed_drone_to_its_destination(self, skyhaul: UiSkyhaul) -> None:
        courier = skyhaul.drones.launch()
        target = GeoPoint(
            lat=round(courier.home.lat + SHORT_FLIGHT_DEGREES, 6), lon=round(courier.home.lon, 6)
        )
        dispatcher = skyhaul.dispatcher
        fleet_page = dispatcher.ui.fleet.open()
        row = fleet_page.fleet_list.row(courier.id)
        row.select()
        expect(row.locators.flight_state).to_have_attribute("data-state", "LANDED")

        fleet_page.command_form.send(
            "GOTO", {"lat": target.lat, "lon": target.lon, "altitude_m": 8}
        )

        latest = fleet_page.command_log.latest
        expect(latest.locators.type).to_have_text("Go to")
        expect(latest.status.locators.text).to_have_attribute("data-state", "ACKED")
        skyhaul.drones.wait_for_flight(
            lambda: dispatcher.api.drones.get(courier.id).data,
            lambda drone: _hovering_at(drone, target),
            description=f"{courier.id} to take off and hover at the Go to point",
        )
        expect(row.locators.flight_state).to_have_attribute("data-state", "HOVERING")
        sent = dispatcher.api.drones.commands(courier.id).data.items
        assert [(command.type, command.status, command.requested_by) for command in sent] == [
            ("GOTO", CommandStatus.ACKED, dispatcher.user.id),
            ("TAKEOFF", CommandStatus.ACKED, dispatcher.user.id),
            ("ARM", CommandStatus.ACKED, dispatcher.user.id),
        ]
        assert len({command.correlation_id for command in sent}) == 1
        expect(row.locators.outcome).to_have_text(re.compile(r"^Arrived"))
        fleet_page.locators.notification_bell.click()
        expect(fleet_page.locators.notification_for(courier.name)).to_contain_text("Arrived")

    def test_drone_marker_moves_north_on_the_open_map_after_a_go_to_north(
        self, skyhaul: UiSkyhaul
    ) -> None:
        courier = skyhaul.drones.launch()
        fleet_page = skyhaul.ui.fleet.open()
        fleet_page.fleet_list.row(courier.id).select()  # shows its home: the fixed reference
        # A landed drone reports no position, so it gets its marker once it flies.
        skyhaul.drones.take_off(courier)
        live_map = fleet_page.map
        expect(live_map.locators.marker(courier.id)).to_be_visible()
        expect(live_map.locators.home(courier.name)).to_be_visible()
        start_px = skyhaul.waiter.wait_until(
            lambda: live_map.pixels_north_of_home(courier.id, courier.name),
            lambda pixels: pixels is not None,
            description=f"the marker of {courier.id} and its home to be measurable",
        )
        assert start_px is not None
        target = GeoPoint(lat=courier.home.lat + NORTH_DEGREES, lon=courier.home.lon)

        sent = skyhaul.api.drones.send(
            courier.id,
            "GOTO",
            {**target.model_dump(), "altitude_m": 15, "speed_mps": CRUISE_MPS},
        )
        assert sent.status_code == HTTPStatus.ACCEPTED

        skyhaul.drones.wait_for_flight(
            lambda: live_map.pixels_north_of_home(courier.id, courier.name),
            lambda pixels: pixels is not None and pixels - start_px >= MIN_RISE_PX,
            description=f"the marker of {courier.id} to be drawn further north of its home",
        )
        assert live_map.position_of(courier.id).lat > courier.home.lat
