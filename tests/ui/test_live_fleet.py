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

    def test_drone_moves_on_the_open_map_after_a_go_to(
        self, skyhaul: Skyhaul, reserve: DroneReserve
    ) -> None:
        courier = reserve.take()
        fleet_page = skyhaul.ui.fleet.open()
        # A landed drone reports no position, so it gets its marker once it flies.
        skyhaul.drones.take_off(courier)
        marker = fleet_page.map.locators.marker(courier.id)
        expect(marker).to_be_visible()
        start = fleet_page.map.position_of(courier.id)
        target = GeoPoint(lat=start.lat + NORTH_DEGREES, lon=start.lon)

        skyhaul.api.drones.send(courier.id, "GOTO", {**target.model_dump(), "altitude_m": 15})

        expect(marker).not_to_have_attribute("data-lat", str(start.lat))
        assert fleet_page.map.position_of(courier.id).lat > start.lat
