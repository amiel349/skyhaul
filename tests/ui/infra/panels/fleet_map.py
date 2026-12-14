from __future__ import annotations

from playwright.sync_api import Locator

from tests.infra.api.models import GeoPoint

_PIXELS_ABOVE = """
(label, home) => {
  // The map replaces a label on every update. One that is gone by now has an empty box
  // at the corner of the window, which would read as a long way north.
  if (!label.getClientRects().length || !home.getClientRects().length) return null;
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
        """The home marker, vertically centered on the selected drone's home point."""
        return self._root.get_by_role("button", name=f"Home · {drone_name}", exact=False)

    @property
    def active_goto(self) -> Locator:
        return self._root.get_by_test_id("map-active-goto")


class FleetMapPanel:
    """The live map. It is drawn on a canvas, so a drone is read from its label, which
    carries the position as data attributes."""

    def __init__(self, root: Locator) -> None:
        self.locators = FleetMapPanelLocators(root)

    def pixels_north_of_home(self, drone_id: str, drone_name: str) -> float | None:
        """How far above its home point the drone's label is drawn on screen now. The home
        never moves, so panning the map changes nothing, and zooming only scales the
        distance: a drone drawn on its home stays at zero. Both are measured in one step,
        so the map cannot move between the two. None when it cannot be measured right now:
        ask again."""
        home = self.locators.home(drone_name).element_handle()
        pixels = self.locators.marker(drone_id).evaluate(_PIXELS_ABOVE, home)
        return None if pixels is None else float(pixels)

    def position_of(self, drone_id: str) -> GeoPoint:
        """The position the drone's label carries. It is the data the map was given, not
        proof of where the marker is drawn (``pixels_north_of_home``)."""
        marker = self.locators.marker(drone_id)
        lat, lon = marker.get_attribute("data-lat"), marker.get_attribute("data-lon")
        if lat is None or lon is None:
            raise LookupError(f"the map marker of {drone_id} has no position")
        return GeoPoint(lat=float(lat), lon=float(lon))
