from __future__ import annotations

from playwright.sync_api import Locator

from tests.infra.api.models import GeoPoint


class FleetMapPanelLocators:
    def __init__(self, root: Locator) -> None:
        self._root = root

    def marker(self, drone_id: str) -> Locator:
        return self._root.get_by_test_id(f"fleet-marker-label-{drone_id}")


class FleetMapPanel:
    """The live map. It is drawn on a canvas, so a drone is read from its label, which
    carries the position as data attributes."""

    def __init__(self, root: Locator) -> None:
        self.locators = FleetMapPanelLocators(root)

    def position_of(self, drone_id: str) -> GeoPoint:
        """Where the map draws the drone now. Wait for a change with ``expect`` first."""
        marker = self.locators.marker(drone_id)
        lat, lon = marker.get_attribute("data-lat"), marker.get_attribute("data-lon")
        if lat is None or lon is None:
            raise LookupError(f"the map marker of {drone_id} has no position")
        return GeoPoint(lat=float(lat), lon=float(lon))
