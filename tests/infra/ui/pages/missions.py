from __future__ import annotations

import re
from typing import ClassVar

from playwright.sync_api import Locator, Page

from tests.infra.ui.pages.base import BasePage
from tests.infra.ui.panels.app_nav import AppNav
from tests.infra.ui.widgets.confirm_dialog import ConfirmDialog
from tests.infra.ui.widgets.data_table import DataTable
from tests.infra.ui.widgets.select import Select


class MissionTableRowLocators:
    def __init__(self, root: Locator, mission_id: str) -> None:
        self._root = root
        self._id = mission_id

    @property
    def root(self) -> Locator:
        return self._root

    @property
    def state(self) -> Locator:
        return self._root.get_by_test_id(f"data-table-cell-state-{self._id}")

    @property
    def launch_button(self) -> Locator:
        return self._root.get_by_test_id(f"missions-page-launch-{self._id}")

    @property
    def delete_button(self) -> Locator:
        return self._root.get_by_test_id(f"missions-page-delete-{self._id}")


class MissionTableRow:
    def __init__(self, root: Locator, mission_id: str, *, delete_dialog: ConfirmDialog) -> None:
        self.locators = MissionTableRowLocators(root, mission_id)
        self._delete_dialog = delete_dialog

    def start_mission(self) -> None:
        self.locators.launch_button.click()

    def press_delete(self) -> None:
        """Press Delete and do no more. On a live mission the button is ``aria-disabled``,
        which Playwright would wait on for ever, so the click is forced: nothing follows it."""
        self.locators.delete_button.click(force=True)

    def delete(self) -> None:
        """Delete and confirm. The row leaves when the server has removed the mission."""
        self.press_delete()
        self._delete_dialog.confirm("Delete")


class MissionsPageLocators:
    def __init__(self, page: Page) -> None:
        self._page = page

    @property
    def nav(self) -> Locator:
        return self._page.get_by_role("navigation", name="Main", exact=True)

    @property
    def main(self) -> Locator:
        return self._page.get_by_role("main")

    @property
    def heading(self) -> Locator:
        return self._page.get_by_role("heading", name="Missions", level=1, exact=True)

    @property
    def drone_filter(self) -> Locator:
        return self.main.get_by_label("Drone", exact=True)

    @property
    def delete_selected_button(self) -> Locator:
        return self.main.get_by_role("button", name="Delete selected", exact=True)

    def dialog(self, title: str | re.Pattern[str]) -> Locator:
        return self._page.get_by_role("dialog", name=title)


class MissionsPage(BasePage):
    """Every mission in a table (``/missions``). It lists other tests' missions too: narrow
    it to your drone before you look for a row."""

    path: ClassVar[str] = "/missions"

    def __init__(self, page: Page) -> None:
        super().__init__(page)
        self.locators = MissionsPageLocators(page)
        self.nav = AppNav(self.locators.nav)
        self.table = DataTable(self.locators.main)
        self._delete_dialog = ConfirmDialog(self.locators.dialog("Delete the mission?"))
        self._delete_selected_dialog = ConfirmDialog(
            self.locators.dialog(re.compile(r"^Delete \d+ missions?\?$"))
        )

    def wait_until_ready(self) -> None:
        self.locators.heading.wait_for()

    def row(self, mission_id: str) -> MissionTableRow:
        return MissionTableRow(
            self.table.locators.row(mission_id), mission_id, delete_dialog=self._delete_dialog
        )

    def filter_by_drone(self, drone_id: str) -> None:
        Select(self.locators.drone_filter).choose(drone_id)

    def delete_selected(self) -> None:
        """Delete the checked rows and confirm."""
        self.locators.delete_selected_button.click()
        self._delete_selected_dialog.confirm("Delete")
