from __future__ import annotations

import re
from typing import ClassVar

from playwright.sync_api import Locator, Page

from tests.infra.ui.pages.base import BasePage
from tests.infra.ui.panels.alerts import AlertsPanel
from tests.infra.ui.panels.command_form import CommandForm
from tests.infra.ui.panels.command_log import CommandLog
from tests.infra.ui.panels.drone_panel import DronePanel
from tests.infra.ui.panels.fleet_list import FleetListPanel
from tests.infra.ui.panels.fleet_map import FleetMapPanel
from tests.infra.ui.panels.user_menu import UserMenu


class FleetPage(BasePage):
    """The dispatcher's one working page: fleet list, map, alerts and the selected drone."""

    path: ClassVar[str] = "/"

    def __init__(self, page: Page) -> None:
        super().__init__(page)
        self.user_menu = UserMenu(page.get_by_role("banner"))
        # The heading holds the number of drones, so the name is matched by its shape.
        self.fleet = FleetListPanel(page.get_by_role("region", name=re.compile(r"^Fleet \d+$")))
        self.map = FleetMapPanel(page.get_by_role("region", name="Fleet map", exact=True))
        self.alerts = AlertsPanel(page.get_by_role("region", name="Alerts", exact=True))
        self.drone = DronePanel(page.get_by_role("region", name="Drone", exact=True))
        self.command_form = CommandForm(page.get_by_role("form", name="Send a command"))
        self.command_log = CommandLog(page.get_by_role("region", name="Command log"))

    @property
    def live_connection(self) -> Locator:
        """The connection badge, once the socket is up."""
        return self._page.get_by_test_id("connection-badge").and_(
            self._page.locator("[data-status='live']")
        )

    def wait_until_ready(self) -> None:
        """Signed in and live: from here on, what happens in the system is pushed to the
        page, so a test can act and then watch it arrive."""
        self.live_connection.wait_for()
