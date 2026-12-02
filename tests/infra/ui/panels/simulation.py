from __future__ import annotations

from playwright.sync_api import Locator

from tests.infra.ui.widgets.confirm_dialog import ConfirmDialog
from tests.infra.ui.widgets.new_simulation_dialog import NewSimulationDialog


class SimulationPanelLocators:
    def __init__(self, root: Locator) -> None:
        self._root = root

    @property
    def state(self) -> Locator:
        """Starting, Running, Stopping, Stopped or Failed, in words."""
        return self._root.get_by_test_id("sandbox-state")

    @property
    def drone_count(self) -> Locator:
        """How many drones the running simulation has, as "5 drones"."""
        return self._root.get_by_test_id("sandbox-drone-count")

    @property
    def new_button(self) -> Locator:
        return self._root.get_by_role("button", name="New simulation", exact=True)

    @property
    def stop_button(self) -> Locator:
        return self._root.get_by_role("button", name="Stop", exact=True)


class SimulationPanel:
    """The visitor's own simulation, in the top bar: its state, and the way to replace or end
    it. ``root`` is the group "Your simulation". The dialogs lie over the page, so the page
    creates them."""

    def __init__(
        self, root: Locator, *, new_dialog: NewSimulationDialog, stop_dialog: ConfirmDialog
    ) -> None:
        self.locators = SimulationPanelLocators(root)
        self._new_dialog = new_dialog
        self._stop_dialog = stop_dialog

    def restart(self, drones: int, *, patrols: bool = True) -> None:
        """Replace the running simulation with a new one of ``drones`` drones, patrolling or
        (``patrols=False``) landed. What happens next is for the test to assert."""
        self.locators.new_button.click()
        self._new_dialog.start(drones, patrols=patrols)

    def stop(self) -> None:
        """End the simulation and confirm the question."""
        self.locators.stop_button.click()
        self._stop_dialog.confirm("Stop simulation")
