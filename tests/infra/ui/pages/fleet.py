from __future__ import annotations

import re
from typing import ClassVar

from playwright.sync_api import Locator, Page, expect

from tests.infra.ui.pages.base import BasePage
from tests.infra.ui.panels.alerts import AlertsPanel
from tests.infra.ui.panels.app_nav import AppNav
from tests.infra.ui.panels.break_something import BreakSomethingPanel
from tests.infra.ui.panels.command_form import CommandForm
from tests.infra.ui.panels.command_log import CommandLog
from tests.infra.ui.panels.copilot import CopilotPanel
from tests.infra.ui.panels.drone_panel import DronePanel
from tests.infra.ui.panels.fleet_list import FleetListPanel
from tests.infra.ui.panels.fleet_map import FleetMapPanel
from tests.infra.ui.panels.missions import MissionsPanel
from tests.infra.ui.panels.simulation import SimulationPanel
from tests.infra.ui.panels.user_menu import UserMenu
from tests.infra.ui.widgets.confirm_dialog import ConfirmDialog
from tests.infra.ui.widgets.new_simulation_dialog import NewSimulationDialog


class FleetPageLocators:
    """The page's regions, and what lies over the whole page."""

    def __init__(self, page: Page) -> None:
        self._page = page

    @property
    def live_connection(self) -> Locator:
        """The connection badge, once the socket is up."""
        return self._page.get_by_test_id("connection-badge").and_(
            self._page.locator("[data-status='live']")
        )

    @property
    def top_bar(self) -> Locator:
        return self._page.get_by_role("banner")

    @property
    def nav(self) -> Locator:
        return self._page.get_by_role("navigation", name="Main", exact=True)

    @property
    def fleet_list(self) -> Locator:
        # The heading holds the number of drones, so the name is matched by its shape.
        return self._page.get_by_role("region", name=re.compile(r"^Fleet \d+$"))

    @property
    def fleet_map(self) -> Locator:
        return self._page.get_by_role("region", name="Fleet map", exact=True)

    @property
    def alerts(self) -> Locator:
        return self._page.get_by_role("region", name="Alerts", exact=True)

    @property
    def drone_panel(self) -> Locator:
        """The selected drone's facts."""
        return self._page.get_by_role("region", name="Drone", exact=True)

    @property
    def command_form(self) -> Locator:
        return self._page.get_by_role("form", name="Send a command")

    @property
    def simulation(self) -> Locator:
        """A visitor's own simulation, in the top bar."""
        return self._page.get_by_role("group", name="Your simulation", exact=True)

    @property
    def break_something(self) -> Locator:
        """The faults a visitor may inject into the selected drone of their simulation."""
        return self._page.get_by_role("region", name="Break something", exact=True)

    @property
    def command_log(self) -> Locator:
        return self._page.get_by_role("region", name="Command log")

    @property
    def missions(self) -> Locator:
        return self._page.get_by_role("region", name="Missions", exact=True)

    @property
    def missions_switch(self) -> Locator:
        """Turns the right column from the selected drone to the missions."""
        switch = self._page.get_by_role("group", name="Side panel", exact=True)
        return switch.get_by_role("button", name="Missions", exact=True)

    @property
    def ask_skyhaul(self) -> Locator:
        return self.top_bar.get_by_role("button", name="Ask SkyhaulAI", exact=True)

    def dialog(self, title: str) -> Locator:
        return self._page.get_by_role("dialog", name=title, exact=True)


class FleetPage(BasePage):
    """The dispatcher's one working page: fleet list, map, alerts, the selected drone and
    the missions."""

    nav_label: ClassVar[str | None] = "Map"
    path: ClassVar[str] = "/"

    def __init__(self, page: Page) -> None:
        super().__init__(page)
        self.locators = FleetPageLocators(page)
        self.nav = AppNav(self.locators.nav)
        self.user_menu = UserMenu(self.locators.top_bar)
        self.fleet_list = FleetListPanel(self.locators.fleet_list)
        self.map = FleetMapPanel(self.locators.fleet_map)
        self.alerts = AlertsPanel(
            self.locators.alerts,
            remove_filtered_dialog=self._dialog("Remove filtered alerts?"),
        )
        self.drone_panel = DronePanel(self.locators.drone_panel)
        self.command_form = CommandForm(self.locators.command_form)
        self.break_something = BreakSomethingPanel(self.locators.break_something)
        self.simulation = SimulationPanel(
            self.locators.simulation,
            new_dialog=NewSimulationDialog(self.locators.dialog("New simulation")),
            stop_dialog=self._dialog("Stop the simulation?"),
        )
        self.command_log = CommandLog(self.locators.command_log)
        self.copilot = CopilotPanel(self.locators.dialog("Ask SkyhaulAI"))
        self.missions = MissionsPanel(
            self.locators.missions, abort_dialog=self._dialog("Abort the mission?")
        )

    def wait_until_ready(self) -> None:
        """Signed in and live: from here on, what happens in the system is pushed to the
        page, so a test can act and then watch it arrive."""
        self.locators.live_connection.wait_for()

    def assert_loaded(self) -> None:
        expect(self.locators.fleet_map).to_be_visible()
        expect(self.locators.live_connection).to_be_visible()

    def show_missions(self) -> None:
        self.locators.missions_switch.click()

    def open_copilot(self) -> None:
        self.locators.ask_skyhaul.click()

    def _dialog(self, title: str) -> ConfirmDialog:
        return ConfirmDialog(self.locators.dialog(title))
