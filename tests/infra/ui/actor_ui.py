from __future__ import annotations

from collections.abc import Callable

from playwright.sync_api import Page

from tests.infra.api.session_probe import KeptSession
from tests.infra.ui.pages.alerts import AlertsPage
from tests.infra.ui.pages.drones import DronesPage
from tests.infra.ui.pages.fleet import FleetPage
from tests.infra.ui.pages.login import LoginPage
from tests.infra.ui.pages.logs import LogsPage
from tests.infra.ui.pages.missions import MissionsPage


class ActorUi:
    """The app in one browser tab: its pages. ``skyhaul.ui`` and every actor's ``.ui`` is
    one of these."""

    def __init__(
        self, page: Page, *, may_type_password: bool, keep_session: Callable[[], KeptSession]
    ) -> None:
        self.fleet = FleetPage(page)
        self.drones = DronesPage(page)
        self.missions = MissionsPage(page)
        self.alerts = AlertsPage(page)
        self.logs = LogsPage(page)
        self.login = LoginPage(page, may_type_password=may_type_password)
        self._keep_session = keep_session

    def keep_session(self) -> KeptSession:
        """A copy of the browser's refresh credentials, to ask the server about this session
        later (``skyhaul.sessions``). Open a page first."""
        return self._keep_session()
