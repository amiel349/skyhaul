from __future__ import annotations

import re
from typing import ClassVar

from playwright.sync_api import Locator, Page

from tests.e2e.ui.infra.pages.base import BasePage
from tests.e2e.ui.infra.panels.app_nav import AppNav
from tests.e2e.ui.infra.widgets.confirm_dialog import ConfirmDialog
from tests.e2e.ui.infra.widgets.data_table import DataTable
from tests.e2e.ui.infra.widgets.select import Select


class AlertsPageLocators:
    def __init__(self, page: Page) -> None:
        self._page = page

    @property
    def heading(self) -> Locator:
        return self._page.get_by_role("heading", name="Alerts", level=1, exact=True)

    @property
    def main(self) -> Locator:
        return self._page.get_by_role("main")

    @property
    def drone_filter(self) -> Locator:
        return self._page.get_by_label("Drone", exact=True)

    @property
    def remove_filtered_menu(self) -> Locator:
        """The ⋯ beside the filters; there only while the filters match something."""
        return self._page.get_by_role("button", name="Actions for the filtered alerts", exact=True)

    @property
    def remove_filtered_item(self) -> Locator:
        return self._page.get_by_role("menuitem", name=re.compile(r"^Remove \d+ filtered alerts?$"))

    def dialog(self, title: str) -> Locator:
        return self._page.get_by_role("dialog", name=title)


class AlertsPage(BasePage):
    """The alerts as a table (``/alerts``). The tray is part of ``FleetPage``. The table lists other
    tests' alerts too: filter by your drone before you count or remove."""

    nav_label: ClassVar[str | None] = "Alerts"
    path: ClassVar[str] = "/alerts"

    def __init__(self, page: Page, nav: AppNav) -> None:
        super().__init__(page, nav)
        self.locators = AlertsPageLocators(page)
        self.table = DataTable(self.locators.main)
        self._remove_filtered_dialog = ConfirmDialog(
            self.locators.dialog("Remove filtered alerts?")
        )

    def identity(self) -> tuple[Locator, ...]:
        return (self.locators.heading,)

    def filter_by_drone(self, drone_id: str) -> None:
        Select(self.locators.drone_filter).choose(drone_id)

    def remove_filtered(self) -> None:
        """Remove every alert the filters match, and confirm. Filter by your drone first."""
        self.locators.remove_filtered_menu.click()
        self.locators.remove_filtered_item.click()
        self._remove_filtered_dialog.confirm("Remove")
