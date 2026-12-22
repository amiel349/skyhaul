"""The facade of the UI suites: ``Skyhaul`` with a browser. tests/e2e/ui/conftest.py gives it
as ``skyhaul``; elsewhere ``skyhaul`` has no ``ui`` at all, so a browser in an API test is a
type error and never a slow surprise."""

from __future__ import annotations

from tests.client.client import Account
from tests.client.edge import EdgeProbes
from tests.client.models import StaffRole
from tests.client.session_probe import SessionProbe
from tests.e2e.ui.infra.actor import ActorBrowser, UiActor
from tests.e2e.ui.infra.actor_ui import ActorUi
from tests.e2e.ui.infra.visitor import UiVisitors, Visitor
from tests.infra.actors import Actors
from tests.infra.copilot import ScriptedChat
from tests.infra.events.hub import Events
from tests.infra.missions import MissionWaits
from tests.infra.skyhaul import Databases, Skyhaul
from tests.infra.waiting import Waiter
from tests.infra.workspace import StaffWorkspace


class UiSkyhaul(Skyhaul):
    """Every actor has a ``ui``: a browser tab of its own, opened when first used."""

    def __init__(
        self,
        *,
        actors: Actors,
        browser: ActorBrowser,
        db: Databases,
        workspace: StaffWorkspace,
        visitors: UiVisitors,
        waiter: Waiter,
        sessions: SessionProbe,
        missions: MissionWaits,
        events: Events,
        edge: EdgeProbes,
        scripted_chat: ScriptedChat,
    ) -> None:
        super().__init__(
            actors=actors,
            db=db,
            workspace=workspace,
            visitors=visitors,
            waiter=waiter,
            sessions=sessions,
            missions=missions,
            events=events,
            edge=edge,
            scripted_chat=scripted_chat,
        )
        self._browser = browser
        self._ui_visitors = visitors
        self._ui_shared: dict[StaffRole, UiActor] = {}

    @property
    def admin(self) -> UiActor:
        return self._shared_ui_actor(StaffRole.ADMIN)

    @property
    def dispatcher(self) -> UiActor:
        return self._shared_ui_actor(StaffRole.DISPATCHER)

    @property
    def viewer(self) -> UiActor:
        return self._shared_ui_actor(StaffRole.VIEWER)

    @property
    def ui(self) -> ActorUi:
        """The admin's browser tab: what a test uses unless the actor matters."""
        return self.admin.ui

    def new_actor(self, role: StaffRole) -> UiActor:
        """A separate session on a new user, in the API and in the browser, retired when the
        test ends. Use it to log out or to test sessions: it cannot affect the shared
        actors."""
        return UiActor(self._actors.new(role), self._browser, shared_as=None)

    def as_user(self, account: Account) -> UiActor:
        """A separate session of this test's on a user the suite owns (``suite_actors``), in
        a browser context of its own. Signing it out ends only this session."""
        return UiActor(account, self._browser, shared_as=None)

    def new_visitor(self) -> Visitor:
        """An anonymous visitor of the public demo: a browser context of its own with no
        password and no session yet, and an API client for the session the app starts when
        the visitor's page opens. New for every call, so never shared or reused by a rerun.
        Whatever simulation it still runs is stopped when the test ends."""
        return self._ui_visitors.new()

    def signed_out_ui(self) -> ActorUi:
        """A tab with no session that records no artifacts: the only place a test may type a
        password. Take the user from ``new_actor`` or ``suite_actors``."""
        return self._browser.signed_out()

    def _shared_ui_actor(self, role: StaffRole) -> UiActor:
        if role not in self._ui_shared:
            self._ui_shared[role] = UiActor(self._actors.shared(role), self._browser, role)
        return self._ui_shared[role]
