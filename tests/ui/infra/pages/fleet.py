from __future__ import annotations

import re
from typing import ClassVar, Self

from playwright.sync_api import Locator, Page

from tests.ui.infra.pages.app_chrome import AppChromeLocators
from tests.ui.infra.pages.base import BasePage
from tests.ui.infra.panels.alerts import AlertsPanel
from tests.ui.infra.panels.app_nav import AppNav
from tests.ui.infra.panels.break_something import BreakSomethingPanel
from tests.ui.infra.panels.command_form import CommandForm
from tests.ui.infra.panels.command_log import CommandLog
from tests.ui.infra.panels.copilot import CopilotPanel
from tests.ui.infra.panels.drone_panel import DronePanel
from tests.ui.infra.panels.fleet_list import FleetListPanel
from tests.ui.infra.panels.fleet_map import FleetMapPanel
from tests.ui.infra.panels.missions import MissionsPanel
from tests.ui.infra.panels.simulation import SimulationPanel
from tests.ui.infra.panels.user_menu import UserMenu
from tests.ui.infra.panels.welcome_card import WelcomeCard
from tests.ui.infra.widgets.confirm_dialog import ConfirmDialog
from tests.ui.infra.widgets.new_simulation_dialog import NewSimulationDialog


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
        return AppChromeLocators(self._page).top_bar

    @property
    def notification_bell(self) -> Locator:
        return self.top_bar.get_by_role("button", name=re.compile(r"^Notifications(?:,|$)"))

    def notification_for(self, drone_name: str) -> Locator:
        history = self.top_bar.get_by_role("region", name="Recent notifications")
        return history.get_by_role("listitem").filter(
            has=self._page.get_by_role("link", name=drone_name, exact=True)
        )

    def notification_saying(self, text: str) -> Locator:
        """A notice in the bell's history, whose link is its sentence."""
        history = self.top_bar.get_by_role("region", name="Recent notifications")
        return history.get_by_role("listitem").filter(
            has=self._page.get_by_role("link", name=text, exact=True)
        )

    def notification_link(self, text: str) -> Locator:
        """The link of a notice in the bell's history: it opens the notice's drone."""
        history = self.top_bar.get_by_role("region", name="Recent notifications")
        return history.get_by_role("link", name=text, exact=True)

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
        """A visitor's own simulation, in the top bar of every page."""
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
    def welcome_card(self) -> Locator:
        """A visitor's welcome card, over the map until they start a simulation."""
        return self._page.get_by_role("region", name="Fly a drone fleet", exact=True)

    @property
    def connection_badge(self) -> Locator:
        """The connection badge in any state: a visitor with no running simulation has none."""
        return self._page.get_by_test_id("connection-badge")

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

    def __init__(self, page: Page, nav: AppNav) -> None:
        super().__init__(page, nav)
        self.locators = FleetPageLocators(page)
        self.user_menu = UserMenu(self.locators.top_bar)
        self.fleet_list = FleetListPanel(self.locators.fleet_list)
        self.map = FleetMapPanel(self.locators.fleet_map)
        self.alerts = AlertsPanel(self.locators.alerts)
        self.drone_panel = DronePanel(self.locators.drone_panel)
        self.command_form = CommandForm(self.locators.command_form)
        self.break_something = BreakSomethingPanel(self.locators.break_something)
        self.simulation = SimulationPanel(
            self.locators.simulation,
            new_dialog=NewSimulationDialog(self.locators.dialog("New simulation")),
            stop_dialog=self._dialog("Stop the simulation?"),
        )
        self.welcome = WelcomeCard(self.locators.welcome_card)
        self.command_log = CommandLog(self.locators.command_log)
        self.copilot = CopilotPanel(
            self.locators.dialog("Ask SkyhaulAI"), launcher=self.locators.ask_skyhaul
        )
        self.missions = MissionsPanel(
            self.locators.missions, abort_dialog=self._dialog("Abort the mission?")
        )

    def identity(self) -> tuple[Locator, ...]:
        """The map, and the badge that says the socket is up: from there on, what happens in
        the system is pushed to the page, so a test can act and then watch it arrive."""
        return (self.locators.fleet_map, self.locators.live_connection)

    def start_first_simulation(self) -> Self:
        """A visitor's way in: open the page, which welcomes them and starts nothing, then
        press Start simulation. Ready once the map and the live badge are there."""
        self.visit()
        self.welcome.start()
        self.wait_until_ready()
        return self

    def show_missions(self) -> None:
        self.locators.missions_switch.click()

    def open_copilot(self) -> None:
        self.copilot.open()

    def _dialog(self, title: str) -> ConfirmDialog:
        return ConfirmDialog(self.locators.dialog(title))
