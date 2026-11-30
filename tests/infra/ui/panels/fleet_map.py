from __future__ import annotations

from playwright.sync_api import Locator

from tests.infra.api.models import GeoPoint

_PIXELS_ABOVE = """
(label, home) => {
  const middle = (element) => {
    const box = element.getBoundingClientRect();
    return box.top + box.height / 2;
  };
  return middle(home) - middle(label);
}
"""


class FleetMapPanelLocators:
    def __init__(self, root: Locator) -> None:
        self._root = root

    def marker(self, drone_id: str) -> Locator:
        return self._root.get_by_test_id(f"fleet-marker-label-{drone_id}")

    def home(self, drone_name: str) -> Locator:
        """The home icon. The map shows it for the selected drone."""
        return self._root.get_by_role("img", name=f"Home of {drone_name}", exact=True)


class FleetMapPanel:
    """The live map. It is drawn on a canvas, so a drone is read from its label, which
    carries the position as data attributes."""

    def __init__(self, root: Locator) -> None:
        self.locators = FleetMapPanelLocators(root)

    def pixels_north_of_home(self, drone_id: str, drone_name: str) -> float:
        """How far above its home icon the drone's label is drawn on screen now. The home
        never moves, so panning the map changes nothing, and zooming only scales the
        distance: a drone drawn on its home stays at zero. Both are measured in one step,
        so the map cannot move between the two."""
        home = self.locators.home(drone_name).element_handle()
        return float(self.locators.marker(drone_id).evaluate(_PIXELS_ABOVE, home))

    def position_of(self, drone_id: str) -> GeoPoint:
        """The position the drone's label carries. It is the data the map was given, not
        proof of where the marker is drawn (``pixels_north_of_home``)."""
        marker = self.locators.marker(drone_id)
        lat, lon = marker.get_attribute("data-lat"), marker.get_attribute("data-lon")
        if lat is None or lon is None:
            raise LookupError(f"the map marker of {drone_id} has no position")
        return GeoPoint(lat=float(lat), lon=float(lon))
