"""An actor: one signed-in user, as one test acts through it."""

from __future__ import annotations

from functools import cached_property
from typing import Protocol

from tests.infra.api.client import Account, Credentials, SkyhaulApi
from tests.infra.api.models import StaffRole, User
from tests.infra.api.transport import TokenSource
from tests.infra.ui.actor_ui import ActorUi
from tests.infra.ui.pages.alerts import AlertsPage
from tests.infra.ui.pages.drones import DronesPage
from tests.infra.ui.pages.fleet import FleetPage
from tests.infra.ui.pages.logs import LogsPage
from tests.infra.ui.pages.missions import MissionsPage


class ActorBrowser(Protocol):
    """Where an actor's tab comes from (``ui/scope.py``)."""

    def signed_in(self, account: Account, shared_as: StaffRole | None) -> ActorUi: ...

    def signed_out(self) -> ActorUi: ...


class Actor:
    """``api`` calls the fleet API as this user; ``ui`` is the app in a browser tab of this
    user's own. Two actors can have their tabs open at the same time."""

    def __init__(self, account: Account, browser: ActorBrowser, shared_as: StaffRole | None):
        self._account = account
        self._browser = browser
        self._shared_as = shared_as

    @property
    def user(self) -> User:
        return self._account.user

    @property
    def api(self) -> SkyhaulApi:
        return self._account.api

    @property
    def credentials(self) -> Credentials:
        """For the login form. The password stays a ``Secret``."""
        return self._account.credentials

    @property
    def token(self) -> TokenSource:
        """For ``skyhaul.events``, which hears what this user is sent."""
        return self._account.token

    @cached_property
    def ui(self) -> ActorUi:
        """The test's tab for this actor. The first use of any actor's ``ui`` in a worker
        starts the browser; a test that never asks for one starts nothing."""
        return self._browser.signed_in(self._account, self._shared_as)

    @property
    def fleet_page(self) -> FleetPage:
        """The map page in this actor's tab."""
        return self.ui.fleet

    @property
    def drones_page(self) -> DronesPage:
        """The fleet table (the top bar's "Fleet")."""
        return self.ui.drones

    @property
    def missions_page(self) -> MissionsPage:
        return self.ui.missions

    @property
    def alerts_page(self) -> AlertsPage:
        return self.ui.alerts

    @property
    def logs_page(self) -> LogsPage:
        return self.ui.logs
