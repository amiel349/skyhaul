from __future__ import annotations

from playwright.sync_api import Locator


class FleetRowLocators:
    def __init__(self, root: Locator, drone_id: str) -> None:
        self._root = root
        self._id = drone_id

    @property
    def root(self) -> Locator:
        return self._root

    @property
    def flight_state(self) -> Locator:
        return self._root.get_by_test_id(f"fleet-row-state-{self._id}")

    @property
    def outcome(self) -> Locator:
        return self._root.get_by_test_id(f"fleet-row-outcome-{self._id}")

    @property
    def battery(self) -> Locator:
        return self._root.get_by_test_id(f"fleet-row-battery-{self._id}")


class FleetRow:
    def __init__(self, root: Locator, drone_id: str) -> None:
        self.locators = FleetRowLocators(root, drone_id)

    def select(self) -> None:
        self.locators.root.click()


class FleetListPanelLocators:
    def __init__(self, root: Locator) -> None:
        self._root = root

    def row(self, drone_id: str) -> Locator:
        return self._root.get_by_test_id(f"fleet-row-{drone_id}")


class FleetListPanel:
    """The list of drones. Other tests' drones are in it too: ask for your own by id."""

    def __init__(self, root: Locator) -> None:
        self.locators = FleetListPanelLocators(root)

    def row(self, drone_id: str) -> FleetRow:
        return FleetRow(self.locators.row(drone_id), drone_id)
