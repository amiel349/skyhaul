from __future__ import annotations

from playwright.sync_api import Locator

from tests.infra.ui.widgets.chip import Chip


class FleetRow:
    def __init__(self, root: Locator, drone_id: str) -> None:
        self.root = root
        self.name = root.get_by_test_id(f"fleet-row-name-{drone_id}")
        self.flight_state = root.get_by_test_id(f"fleet-row-state-{drone_id}")
        self.link = Chip(root.get_by_test_id(f"fleet-row-chip-{drone_id}"))

    def select(self) -> None:
        self.root.click()


class FleetListPanel:
    """The list of drones. Other tests' drones are in it too: ask for your own by id."""

    def __init__(self, root: Locator) -> None:
        self._root = root

    def row(self, drone_id: str) -> FleetRow:
        return FleetRow(self._root.get_by_test_id(f"fleet-row-{drone_id}"), drone_id)
