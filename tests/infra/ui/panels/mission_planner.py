from __future__ import annotations

from collections.abc import Sequence

from playwright.sync_api import Locator

from tests.infra.api.models import GeoPoint


class WaypointRowLocators:
    def __init__(self, root: Locator) -> None:
        self._root = root

    @property
    def latitude(self) -> Locator:
        return self._root.get_by_label("Latitude", exact=True)

    @property
    def longitude(self) -> Locator:
        return self._root.get_by_label("Longitude", exact=True)


class WaypointRow:
    def __init__(self, root: Locator) -> None:
        self.locators = WaypointRowLocators(root)

    def fill(self, point: GeoPoint) -> None:
        """The altitude keeps the form's default."""
        self.locators.latitude.fill(str(point.lat))
        self.locators.longitude.fill(str(point.lon))


class MissionPlannerLocators:
    def __init__(self, root: Locator) -> None:
        self._root = root

    @property
    def add_waypoint_button(self) -> Locator:
        return self._root.get_by_role("button", name="Add waypoint", exact=True)

    def waypoint(self, number: int) -> Locator:
        """Counted from 1, as the page numbers them."""
        return self._root.get_by_role("group", name=f"Waypoint {number}", exact=True)

    @property
    def save_plan_button(self) -> Locator:
        return self._root.get_by_role("button", name="Save plan", exact=True)

    @property
    def save_and_launch_button(self) -> Locator:
        return self._root.get_by_role("button", name="Save and launch", exact=True)


class MissionPlanner:
    """Plans a mission for the drone that is selected in the fleet list."""

    def __init__(self, root: Locator) -> None:
        self.locators = MissionPlannerLocators(root)

    def waypoint(self, number: int) -> WaypointRow:
        return WaypointRow(self.locators.waypoint(number))

    def enter_route(self, points: Sequence[GeoPoint]) -> None:
        """Type the waypoints into an empty draft."""
        for number, point in enumerate(points, start=1):
            self.locators.add_waypoint_button.click()
            self.waypoint(number).fill(point)

    def save_plan(self) -> None:
        """Keep the draft as a PLANNED mission, to launch later."""
        self.locators.save_plan_button.click()

    def save_and_launch(self) -> None:
        self.locators.save_and_launch_button.click()
