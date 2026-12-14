from __future__ import annotations

from playwright.sync_api import Locator

from tests.infra.api.models import Waypoint
from tests.ui.infra.panels.command_form import CommandForm
from tests.ui.infra.widgets.chip import Chip
from tests.ui.infra.widgets.confirm_dialog import ConfirmDialog


class MissionDetailLocators:
    def __init__(self, root: Locator) -> None:
        self._root = root

    @property
    def title(self) -> Locator:
        """The mission's name, or "<drone> · <N> stops" until it has one."""
        return self._root.get_by_role("heading", level=3)

    @property
    def rename_button(self) -> Locator:
        return self._root.get_by_role("button", name="Rename", exact=True)

    @property
    def name_input(self) -> Locator:
        return self._root.get_by_label("Mission name", exact=True)

    @property
    def save_name_button(self) -> Locator:
        return self._root.get_by_role("button", name="Save name", exact=True)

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

    @property
    def goto_item(self) -> Locator:
        return self._root.get_by_role("menuitem", name="Go to a point", exact=True)

    @property
    def redirect_form(self) -> Locator:
        return self._root.get_by_role("form", name="Redirect mission", exact=True)

    @property
    def review_goto_button(self) -> Locator:
        return self.redirect_form.get_by_role("button", name="Review Go to", exact=True)


class MissionDetail:
    """One mission: its state and progress, and the actions its state allows."""

    def __init__(self, root: Locator, *, abort_dialog: ConfirmDialog) -> None:
        self.locators = MissionDetailLocators(root)
        self.state = Chip(self.locators.state)
        self._abort_dialog = abort_dialog
        self._redirect = CommandForm(self.locators.redirect_form)

    def rename(self, name: str) -> None:
        self.locators.rename_button.click()
        self.locators.name_input.fill(name)
        self.locators.save_name_button.click()

    def abort_and_return_home(self) -> None:
        """Open the Abort menu, pick "Return home" and confirm. The drone reports the end later."""
        self.locators.abort_button.click()
        self.locators.return_home_item.click()
        self._abort_dialog.confirm("Abort mission")

    def abort_and_go_to(self, target: Waypoint) -> None:
        self.locators.abort_button.click()
        self.locators.goto_item.click()
        self._redirect.fill_payload(target.model_dump())
        self.locators.review_goto_button.click()
        self._abort_dialog.confirm("Abort and go to")
