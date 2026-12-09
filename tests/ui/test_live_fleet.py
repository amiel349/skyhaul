"""The live fleet, as telemetry reaches an open page."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from tests.infra.api.models import GeoPoint
from tests.infra.skyhaul import Skyhaul

NORTH_DEGREES = 0.004
"""About 450 m: inside the geofence, and far enough that a real drone is still flying while
the test looks at it."""
CRUISE_MPS = 20
"""Fast, so the marker covers visible ground soon."""
MIN_RISE_PX = 3
"""Above the pixel of rounding, and reached after about 100 m on a map of the whole demo
area."""


class TestLiveFleet:
    def test_drone_that_comes_online_while_the_page_is_open_appears_in_the_fleet(
        self, skyhaul: Skyhaul
    ) -> None:
        fleet_page = skyhaul.ui.fleet.open()

        courier = skyhaul.drones.fake(battery_pct=64)

        row = fleet_page.fleet_list.row(courier.id)
        expect(row.locators.flight_state).to_have_attribute("data-state", "LANDED")
        expect(row.locators.battery).to_have_text("64%")

    def test_page_opened_while_a_drone_flies_draws_it_on_the_map(self, skyhaul: Skyhaul) -> None:
        courier = skyhaul.drones.fake()
        position = GeoPoint(lat=courier.home.lat + NORTH_DEGREES, lon=courier.home.lon)
        courier.fly_to(position)
        skyhaul.drones.wait_until_away_from_home(courier.drone, 100)  # stored, then open

        fleet_page = skyhaul.ui.fleet.open()

        # Selected, the drone is named on the map and shows its home: the marker is drawn, and
        # drawn north of the home icon by the distance the drone flew, not only stored.
        fleet_page.fleet_list.row(courier.id).select()
        live_map = fleet_page.map
        expect(live_map.locators.marker(courier.id)).to_be_visible()
        expect(live_map.locators.home(courier.name)).to_be_visible()
        assert live_map.position_of(courier.id).lat == pytest.approx(position.lat)
        assert live_map.position_of(courier.id).lon == pytest.approx(position.lon)
        skyhaul.waiter.wait_until(
            lambda: live_map.pixels_north_of_home(courier.id, courier.name),
            lambda pixels: pixels is not None and pixels >= MIN_RISE_PX,
            description=f"the marker of {courier.id} to be drawn north of its home",
        )


@pytest.mark.real_sim
class TestRealFlight:
    def test_drone_marker_moves_north_on_the_open_map_after_a_go_to_north(
        self, skyhaul: Skyhaul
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

        skyhaul.api.drones.send(
            courier.id,
            "GOTO",
            {**target.model_dump(), "altitude_m": 15, "speed_mps": CRUISE_MPS},
        )

        skyhaul.drones.wait_for_flight(
            lambda: live_map.pixels_north_of_home(courier.id, courier.name),
            lambda pixels: pixels is not None and pixels - start_px >= MIN_RISE_PX,
            description=f"the marker of {courier.id} to be drawn further north of its home",
        )
        assert live_map.position_of(courier.id).lat > courier.home.lat
