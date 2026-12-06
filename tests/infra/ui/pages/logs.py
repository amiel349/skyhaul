from __future__ import annotations

from typing import ClassVar

from playwright.sync_api import Locator, Page, expect

from tests.infra.ui.pages.base import BasePage
from tests.infra.ui.panels.app_nav import AppNav
from tests.infra.ui.widgets.data_table import DataTable
from tests.infra.ui.widgets.select import Select


class CommandsTabLocators:
    def __init__(self, root: Locator) -> None:
        self._root = root

    @property
    def drone_filter(self) -> Locator:
        return self._root.get_by_label("Drone", exact=True)


class CommandsTab:
    """The command history, newest first. ``root`` is its tab panel."""

    def __init__(self, root: Locator) -> None:
        self.locators = CommandsTabLocators(root)
        self.table = DataTable(root)

    def filter_by_drone(self, drone_id: str) -> None:
        Select(self.locators.drone_filter).choose(drone_id)


class MissionEventsTabLocators:
    def __init__(self, root: Locator) -> None:
        self._root = root

    @property
    def mission_filter(self) -> Locator:
        return self._root.get_by_label("Mission id", exact=True)


class MissionEventsTab:
    """The mission events of the fleet, newest first. ``root`` is its tab panel."""

    def __init__(self, root: Locator) -> None:
        self.locators = MissionEventsTabLocators(root)
        self.table = DataTable(root)

    def filter_by_mission(self, mission_id: str) -> None:
        self.locators.mission_filter.fill(mission_id)


class LogsPageLocators:
    def __init__(self, page: Page) -> None:
        self._page = page

    @property
    def nav(self) -> Locator:
        return self._page.get_by_role("navigation", name="Main", exact=True)

    @property
    def heading(self) -> Locator:
        return self._page.get_by_role("heading", name="Logs", level=1, exact=True)

    @property
    def commands_panel(self) -> Locator:
        return self._page.get_by_role("tabpanel", name="Commands", exact=True)

    @property
    def events_panel(self) -> Locator:
        return self._page.get_by_role("tabpanel", name="Mission events", exact=True)

    @property
    def commands_tab(self) -> Locator:
        return self._page.get_by_role("tab", name="Commands", exact=True)

    @property
    def events_tab(self) -> Locator:
        return self._page.get_by_role("tab", name="Mission events", exact=True)


class LogsPage(BasePage):
    """The command history and the mission events (``/logs``), for admins."""

    nav_label: ClassVar[str | None] = "Logs"
    path: ClassVar[str] = "/logs"

    def __init__(self, page: Page) -> None:
        super().__init__(page)
        self.locators = LogsPageLocators(page)
        self.nav = AppNav(self.locators.nav)
        self.commands = CommandsTab(self.locators.commands_panel)
        self.events = MissionEventsTab(self.locators.events_panel)

    def wait_until_ready(self) -> None:
        self.locators.heading.wait_for()

    def assert_loaded(self) -> None:
        expect(self.locators.heading).to_be_visible()
        expect(self.locators.commands_tab).to_be_visible()
        expect(self.locators.events_tab).to_be_visible()

    def show_events(self) -> None:
        self.locators.events_tab.click()
