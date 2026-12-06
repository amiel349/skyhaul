from __future__ import annotations

from typing import ClassVar

from playwright.sync_api import Locator, Page

from tests.infra.ui.pages.base import BasePage
from tests.infra.ui.panels.app_nav import AppNav
from tests.infra.ui.widgets.data_table import DataTable


class AlertsPageLocators:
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
        return self._page.get_by_role("heading", name="Alerts", level=1, exact=True)


class AlertsPage(BasePage):
    """The alerts as a table (``/alerts``). The small panel is part of ``FleetPage``."""

    path: ClassVar[str] = "/alerts"

    def __init__(self, page: Page) -> None:
        super().__init__(page)
        self.locators = AlertsPageLocators(page)
        self.nav = AppNav(self.locators.nav)
        self.table = DataTable(self.locators.main)

    def wait_until_ready(self) -> None:
        self.locators.heading.wait_for()
