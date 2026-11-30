"""The live fleet, as telemetry from the real simulator reaches an open page."""

from __future__ import annotations

from playwright.sync_api import expect

from tests.infra.skyhaul import Skyhaul

NORTH_DEGREES = 0.004
"""About 450 m: inside the geofence, and far enough that the drone is still flying while
the test looks at it."""


def test_launched_drone_appears_on_the_open_page_and_moves_on_the_map_after_a_command(
    skyhaul: Skyhaul,
) -> None:
    fleet = skyhaul.ui.fleet.open()

    courier = skyhaul.drones.launch()

    expect(fleet.fleet.row(courier.id).flight_state).to_have_text("LANDED")

    # A landed drone reports no position, so it gets its marker once it flies.
    skyhaul.drones.take_off(courier)
    marker = fleet.map.marker(courier.id)
    expect(marker).to_be_visible()
    start = fleet.map.position_of(courier.id)

    skyhaul.api.drones.send(
        courier.id,
        "GOTO",
        {"lat": start.lat + NORTH_DEGREES, "lon": start.lon, "altitude_m": 15},
    )

    expect(marker).not_to_have_attribute("data-lat", str(start.lat))
    assert fleet.map.position_of(courier.id).lat > start.lat
