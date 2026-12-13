from __future__ import annotations

import re
from typing import ClassVar

from playwright.sync_api import Locator, Page

from tests.infra.ui.pages.app_chrome import AppChromeLocators
from tests.infra.ui.pages.base import BasePage
from tests.infra.ui.panels.app_nav import AppNav
from tests.infra.ui.panels.feedback_launcher import FeedbackLauncher
from tests.infra.ui.widgets.confirm_dialog import ConfirmDialog
from tests.infra.ui.widgets.data_table import DataTable
from tests.infra.ui.widgets.feedback_dialog import FeedbackDialog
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
        # The chip in the state cell: `data-state` is the enum (ACTIVE), the text a word (Active).
        return self._root.get_by_test_id(f"missions-page-state-{self._id}")

    @property
    def launch_button(self) -> Locator:
        return self._root.get_by_test_id(f"missions-page-launch-{self._id}")

    @property
    def menu_button(self) -> Locator:
        """The ⋯ button of the row: Open on map, Rename and Delete are in its menu."""
        return self._root.get_by_test_id(f"missions-page-menu-{self._id}")

    @property
    def delete_item(self) -> Locator:
        """Its name carries the reason when the mission is live (the item is then off)."""
        return self._root.get_by_role("menuitem", name=re.compile(r"^Delete"))


class MissionTableRow:
    def __init__(self, root: Locator, mission_id: str, *, delete_dialog: ConfirmDialog) -> None:
        self.locators = MissionTableRowLocators(root, mission_id)
        self._delete_dialog = delete_dialog

    def start_mission(self) -> None:
        self.locators.launch_button.click()

    def delete(self) -> None:
        """Delete and confirm. The row leaves when the server has removed the mission."""
        self.locators.menu_button.click()
        self.locators.delete_item.click()
        self._delete_dialog.confirm("Delete")


class MissionsPageLocators:
    def __init__(self, page: Page) -> None:
        self._page = page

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

    nav_label: ClassVar[str | None] = "Missions"
    path: ClassVar[str] = "/missions"

    def __init__(self, page: Page, nav: AppNav) -> None:
        super().__init__(page, nav)
        self.locators = MissionsPageLocators(page)
        self.table = DataTable(self.locators.main)
        self._delete_dialog = ConfirmDialog(self.locators.dialog("Delete the mission?"))
        self._delete_selected_dialog = ConfirmDialog(
            self.locators.dialog(re.compile(r"^Delete \d+ missions?\?$"))
        )
        self.feedback = FeedbackLauncher(
            AppChromeLocators(page).top_bar,
            FeedbackDialog(self.locators.dialog("Send feedback")),
        )

    def identity(self) -> tuple[Locator, ...]:
        return (self.locators.heading,)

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
