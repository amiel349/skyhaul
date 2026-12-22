from __future__ import annotations

import re

from playwright.sync_api import Locator

from tests.e2e.ui.infra.widgets.confirm_dialog import ConfirmDialog
from tests.e2e.ui.infra.widgets.new_simulation_dialog import NewSimulationDialog


class SimulationPanelLocators:
    def __init__(self, root: Locator) -> None:
        self._root = root

    @property
    def menu_button(self) -> Locator:
        """The header button "Simulation · Running · 5". It opens the menu that holds New
        simulation and Stop."""
        return self._root.get_by_role("button", name=re.compile(r"^Simulation · "))

    @property
    def state(self) -> Locator:
        """Starting, Running, Stopping, Stopped or Failed, in words."""
        return self._root.get_by_test_id("sandbox-state")

    @property
    def drone_count(self) -> Locator:
        """How many drones the running simulation has, as the number in the button ("5")."""
        return self._root.get_by_test_id("sandbox-drone-count")

    @property
    def new_button(self) -> Locator:
        """In the menu: open it first (``SimulationPanel`` does)."""
        return self._root.get_by_role("button", name="New simulation", exact=True)

    @property
    def stop_button(self) -> Locator:
        """In the menu: open it first (``SimulationPanel`` does)."""
        return self._root.get_by_role("button", name="Stop", exact=True)


class SimulationPanel:
    """The visitor's own simulation, in the top bar of every page: its state in the button,
    and in its menu the way to replace or end it. ``root`` is the group "Your simulation".
    The dialogs lie over the page, so the page creates them."""

    def __init__(
        self, root: Locator, *, new_dialog: NewSimulationDialog, stop_dialog: ConfirmDialog
    ) -> None:
        self.locators = SimulationPanelLocators(root)
        self._new_dialog = new_dialog
        self._stop_dialog = stop_dialog

    def restart(self, drones: int, *, patrols: bool = True) -> None:
        """Replace the running simulation with a new one of ``drones`` drones, patrolling or
        (``patrols=False``) landed. What happens next is for the test to assert."""
        self.open_menu()
        self.locators.new_button.click()
        self._new_dialog.start(drones, patrols=patrols)

    def stop(self) -> None:
        """End the simulation and confirm the question."""
        self.open_menu()
        self.locators.stop_button.click()
        self._stop_dialog.confirm("Stop simulation")

    def open_menu(self) -> None:
        """Open the menu if it is not open: the button toggles it."""
        if self.locators.menu_button.get_attribute("aria-expanded") != "true":
            self.locators.menu_button.click()
