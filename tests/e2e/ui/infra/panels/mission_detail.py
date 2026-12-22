from __future__ import annotations

from playwright.sync_api import Locator

from tests.e2e.ui.infra.widgets.chip import Chip
from tests.e2e.ui.infra.widgets.confirm_dialog import ConfirmDialog


class MissionDetailLocators:
    def __init__(self, root: Locator) -> None:
        self._root = root

    @property
    def state(self) -> Locator:
        return self._root.get_by_test_id("mission-state")

    @property
    def progress(self) -> Locator:
        return self._root.get_by_test_id("mission-progress")

    @property
    def abort_button(self) -> Locator:
        return self._root.get_by_role("button", name="Abort", exact=True)

    @property
    def return_home_item(self) -> Locator:
        """A choice in the menu that "Abort" opens."""
        return self._root.get_by_role("menuitem", name="Return home", exact=True)


class MissionDetail:
    """One mission: its state and progress, and the actions its state allows."""

    def __init__(self, root: Locator, *, abort_dialog: ConfirmDialog) -> None:
        self.locators = MissionDetailLocators(root)
        self.state = Chip(self.locators.state)
        self._abort_dialog = abort_dialog

    def abort_and_return_home(self) -> None:
        """Open the Abort menu, pick "Return home" and confirm. The drone reports the end later."""
        self.locators.abort_button.click()
        self.locators.return_home_item.click()
        self._abort_dialog.confirm("Abort mission")
