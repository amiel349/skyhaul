"""The facade a test works through. Fixtures build it; tests never construct its parts."""

from __future__ import annotations

from dataclasses import dataclass

from tests.infra.actor import Actor, ActorBrowser
from tests.infra.actors import Actors
from tests.infra.api.client import Account, SkyhaulApi, VisitorSession
from tests.infra.api.edge import EdgeProbes
from tests.infra.api.models import StaffRole
from tests.infra.api.session_probe import SessionProbe
from tests.infra.copilot import ScriptedChat
from tests.infra.db.postgres_db import PostgresDb
from tests.infra.db.redis_db import RedisDb
from tests.infra.drones.factory import DroneFactory
from tests.infra.events.hub import Events
from tests.infra.missions import MissionWaits
from tests.infra.sim.control import ScopedSimulator
from tests.infra.ui.actor_ui import ActorUi
from tests.infra.ui.pages.alerts import AlertsPage
from tests.infra.ui.pages.drones import DronesPage
from tests.infra.ui.pages.fleet import FleetPage
from tests.infra.ui.pages.logs import LogsPage
from tests.infra.ui.pages.missions import MissionsPage
from tests.infra.visitor import Visitor, Visitors
from tests.infra.waiting import Waiter
from tests.infra.workspace import StaffWorkspace


@dataclass(frozen=True)
class Databases:
    postgres: PostgresDb
    redis: RedisDb


class Skyhaul:
    """One test's view of the system. It starts as the admin; the other actors sign in when
    first used, and a visitor is new every time. Every part is injected (design note,
    section 2). The staff side (``drones``, ``sim``) is opened by its first use, so a visitor's
    test never resets a staff namespace."""

    def __init__(
        self,
        *,
        actors: Actors,
        browser: ActorBrowser,
        db: Databases,
        workspace: StaffWorkspace,
        visitors: Visitors,
        waiter: Waiter,
        sessions: SessionProbe,
        missions: MissionWaits,
        events: Events,
        edge: EdgeProbes,
        scripted_chat: ScriptedChat,
    ) -> None:
        self._actors = actors
        self._browser = browser
        self._shared: dict[StaffRole, Actor] = {}
        self._workspace = workspace
        self._visitors = visitors
        self.db = db
        self.waiter = waiter
        self.sessions = sessions
        """Whether the server still accepts a session kept from a browser."""
        self.missions = missions
        """Waits for what a mission becomes. Create and read missions through ``api``."""
        self.events = events
        """The live events: ``events.listen(actor, drone)``, closed with the test."""
        self.edge = edge
        """Fixed probes of the deployed HTTP edge: the API's own origin and the web origin's
        proxy."""
        self.scripted_chat = scripted_chat

    @property
    def drones(self) -> DroneFactory:
        """Drones in this test's namespace. The first use opens the namespace."""
        return self._workspace.drones

    @property
    def sim(self) -> ScopedSimulator:
        """The simulator's control, limited to this test's namespace. Staff tests only: a
        visitor has no such handle."""
        return self._workspace.sim

    @property
    def admin(self) -> Actor:
        return self._shared_actor(StaffRole.ADMIN)

    @property
    def dispatcher(self) -> Actor:
        return self._shared_actor(StaffRole.DISPATCHER)

    @property
    def viewer(self) -> Actor:
        return self._shared_actor(StaffRole.VIEWER)

    @property
    def api(self) -> SkyhaulApi:
        """The admin's API: what a test uses unless the actor matters."""
        return self.admin.api

    @property
    def ui(self) -> ActorUi:
        """The admin's browser tab: what a test uses unless the actor matters."""
        return self.admin.ui

    @property
    def fleet_page(self) -> FleetPage:
        """The admin's map page."""
        return self.admin.fleet_page

    @property
    def drones_page(self) -> DronesPage:
        """The admin's fleet table."""
        return self.admin.drones_page

    @property
    def missions_page(self) -> MissionsPage:
        """The admin's Missions page."""
        return self.admin.missions_page

    @property
    def alerts_page(self) -> AlertsPage:
        """The admin's Alerts page."""
        return self.admin.alerts_page

    @property
    def logs_page(self) -> LogsPage:
        """The admin's Logs page."""
        return self.admin.logs_page

    def new_actor(self, role: StaffRole) -> Actor:
        """A separate session on a new user, in the API and in the browser, retired when the
        test ends. Use it to log out or to test sessions: it cannot affect the shared
        actors."""
        return Actor(self._actors.new(role), self._browser, shared_as=None)

    def as_user(self, account: Account) -> Actor:
        """A separate session of this test's on a user the suite owns (``suite_actors``), in
        a browser context of its own. Signing it out ends only this session."""
        return Actor(account, self._browser, shared_as=None)

    def new_visitor(self) -> Visitor:
        """An anonymous visitor of the public demo: a browser context of its own with no
        password and no session yet, and an API client for the session the app starts when
        the visitor's page opens. New for every call, so never shared or reused by a rerun.
        Whatever simulation it still runs is stopped when the test ends."""
        return self._visitors.new()

    def new_api_visitor(self) -> VisitorSession:
        """Create an anonymous API session whose simulation is stopped at teardown."""
        return self._visitors.new_api()

    def signed_out_ui(self) -> ActorUi:
        """A tab with no session that records no artifacts: the only place a test may type a
        password. Take the user from ``new_actor`` or ``suite_actors``."""
        return self._browser.signed_out()

    def close(self) -> None:
        """Called by the fixture when the test ends, before any browser context closes."""
        self._visitors.end_simulations()

    def _shared_actor(self, role: StaffRole) -> Actor:
        if role not in self._shared:
            self._shared[role] = Actor(self._actors.shared(role), self._browser, shared_as=role)
        return self._shared[role]
