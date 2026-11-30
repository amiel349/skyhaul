"""The live fleet, as telemetry from the real simulator reaches an open page."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from tests.infra.api.models import GeoPoint
from tests.infra.drones.factory import DroneFactory, DroneReserve
from tests.infra.skyhaul import Skyhaul

NORTH_DEGREES = 0.004
"""About 450 m: inside the geofence, and far enough that the drone is still flying while
the test looks at it."""
CRUISE_MPS = 20
"""Fast, so the marker covers visible ground soon."""
MIN_RISE_PX = 3
"""Above the pixel of rounding, and reached after about 100 m on a map of the whole demo
area."""


class TestLiveFleet:
    @pytest.fixture(scope="class")
    @classmethod
    def reserve(cls, suite_drones: DroneFactory) -> DroneReserve:
        return suite_drones.reserve(2)

    def test_drone_launched_while_the_page_is_open_appears_in_the_fleet(
        self, skyhaul: Skyhaul
    ) -> None:
        fleet_page = skyhaul.ui.fleet.open()

        courier = skyhaul.drones.launch()  # not from the reserve: its arrival is the test

        row = fleet_page.fleet_list.row(courier.id)
        expect(row.locators.flight_state).to_have_text("LANDED")

    def test_page_opened_while_a_drone_flies_draws_it_on_the_map(
        self, skyhaul: Skyhaul, reserve: DroneReserve
    ) -> None:
        courier = reserve.take()
        skyhaul.drones.take_off(courier)

        fleet_page = skyhaul.ui.fleet.open()

        expect(fleet_page.map.locators.marker(courier.id)).to_be_visible()

    def test_drone_marker_moves_north_on_the_open_map_after_a_go_to_north(
        self, skyhaul: Skyhaul, reserve: DroneReserve
    ) -> None:
        courier = reserve.take()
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

        skyhaul.waiter.wait_until(
            lambda: live_map.pixels_north_of_home(courier.id, courier.name),
            lambda pixels: pixels is not None and pixels - start_px >= MIN_RISE_PX,
            description=f"the marker of {courier.id} to be drawn further north of its home",
        )
        assert live_map.position_of(courier.id).lat > courier.home.lat
