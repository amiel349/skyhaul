"""The facade a test works through. Fixtures build it; tests never construct its parts."""

from __future__ import annotations

from dataclasses import dataclass

from tests.client.actor import Actor
from tests.client.client import Account, SkyhaulApi, VisitorSession
from tests.client.edge import EdgeProbes
from tests.client.models import StaffRole
from tests.client.session_probe import SessionProbe
from tests.infra.actors import Actors
from tests.infra.copilot import ScriptedChat
from tests.infra.db.postgres_db import PostgresDb
from tests.infra.db.redis_db import RedisDb
from tests.infra.drones.factory import DroneFactory
from tests.infra.events.hub import Events
from tests.infra.missions import MissionWaits
from tests.infra.sim.control import ScopedSimulator
from tests.infra.visitor import Visitors
from tests.infra.waiting import Waiter
from tests.infra.workspace import StaffWorkspace


@dataclass(frozen=True)
class Databases:
    postgres: PostgresDb
    redis: RedisDb


class Skyhaul:
    """One test's view of the system. It starts as the admin; the other actors sign in when
    first used, and a visitor is new every time. Every part is injected (design note,
    section 2). It has no browser: tests/e2e/ui get ``UiSkyhaul``
    (``tests/e2e/ui/infra/facade.py``),
    which adds one. The staff side (``drones``, ``sim``) is opened by its first use, so a visitor's
    test never resets a staff namespace."""

    def __init__(
        self,
        *,
        actors: Actors,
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
        self._shared: dict[StaffRole, Actor] = {}
        self._workspace = workspace
        self._visitors = visitors
        self.db = db
        self.waiter = waiter
        self.sessions = sessions
        """Sessions as a browser holds them: ``start`` signs in and keeps the two cookies,
        ``end`` signs out, and ``refresh`` asks whether the server still accepts one."""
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

    def new_actor(self, role: StaffRole) -> Actor:
        """A separate session on a new user, retired when the test ends. Use it to log out or
        to test sessions: it cannot affect the shared actors."""
        return Actor(self._actors.new(role))

    def as_user(self, account: Account) -> Actor:
        """A separate session of this test's on a user the suite owns (``suite_actors``).
        Signing it out ends only this session."""
        return Actor(account)

    def new_api_visitor(self) -> VisitorSession:
        """Create an anonymous API session whose simulation is stopped at teardown."""
        return self._visitors.new_api()

    def close(self) -> None:
        """Called by the fixture when the test ends, before any browser context closes:
        stops what the test's visitors still run."""
        self._visitors.end_simulations()

    def _shared_actor(self, role: StaffRole) -> Actor:
        if role not in self._shared:
            self._shared[role] = Actor(self._actors.shared(role))
        return self._shared[role]
