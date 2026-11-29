from playwright.sync_api import expect

from tests.components.marker import latitude_text
from tests.fixtures.drones import Flight
from tests.pages.fleet import FleetPage


def test_dispatcher_sees_own_drone_move_north(
    fleet_page: FleetPage, hovering_drone: Flight
) -> None:
    marker = fleet_page.marker(hovering_drone.id)
    expect(marker.label).to_have_attribute(
        "data-lat", latitude_text(hovering_drone.home["lat"]), timeout=10_000
    )

    hovering_drone.go_north()

    expect(marker.label).to_have_attribute(
        "data-lat", latitude_text(hovering_drone.target_lat), timeout=15_000
    )
