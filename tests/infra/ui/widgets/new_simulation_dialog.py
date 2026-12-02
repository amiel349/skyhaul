from __future__ import annotations

from playwright.sync_api import Locator

from tests.infra.ui.widgets.confirm_dialog import ConfirmDialog
from tests.infra.ui.widgets.select import Select


class NewSimulationDialogLocators:
    def __init__(self, root: Locator) -> None:
        self._root = root

    @property
    def drones(self) -> Locator:
        """How many drones the new simulation starts with."""
        return self._root.get_by_label("Drones", exact=True)


class NewSimulationDialog:
    """The app's "New simulation" question. It lies over the whole page, so the page creates
    it and hands it to the panel that opens it. Its other choices stay at their defaults:
    random positions and patrol missions."""

    def __init__(self, root: Locator) -> None:
        self.locators = NewSimulationDialogLocators(root)
        self._confirm = ConfirmDialog(root)

    def start(self, drones: int) -> None:
        """Choose the number of drones and start. Ends the current simulation first."""
        Select(self.locators.drones).choose(str(drones))
        self._confirm.confirm("Start simulation")
