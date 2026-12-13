from __future__ import annotations

from collections.abc import Callable

from playwright.sync_api import Page

from tests.infra.api.session_probe import KeptSession
from tests.ui.infra.pages.alerts import AlertsPage
from tests.ui.infra.pages.app_chrome import AppChromeLocators
from tests.ui.infra.pages.drones import DronesPage
from tests.ui.infra.pages.fleet import FleetPage
from tests.ui.infra.pages.login import LoginPage
from tests.ui.infra.pages.logs import LogsPage
from tests.ui.infra.pages.missions import MissionsPage
from tests.ui.infra.panels.app_nav import AppNav


class ActorUi:
    """The app in one browser tab: its pages. ``skyhaul.ui`` and every actor's ``.ui`` is
    one of these."""

    def __init__(
        self, page: Page, *, may_type_password: bool, keep_session: Callable[[], KeptSession]
    ) -> None:
        nav = AppNav(AppChromeLocators(page).navigation)  # one for every page with a link
        self.fleet = FleetPage(page, nav)
        self.drones = DronesPage(page, nav)
        self.missions = MissionsPage(page, nav)
        self.alerts = AlertsPage(page, nav)
        self.logs = LogsPage(page, nav)
        self.login = LoginPage(page, may_type_password=may_type_password)
        self._keep_session = keep_session

    def keep_session(self) -> KeptSession:
        """A copy of the browser's refresh credentials, to ask the server about this session
        later (``skyhaul.sessions``). Open a page first."""
        return self._keep_session()
