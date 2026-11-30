"""The facade a test works through. Fixtures build it; tests never construct its parts."""

from __future__ import annotations

from dataclasses import dataclass

from tests.infra.actor import Actor, ActorBrowser
from tests.infra.actors import Actors
from tests.infra.api.client import Account, SkyhaulApi
from tests.infra.api.models import StaffRole
from tests.infra.api.session_probe import SessionProbe
from tests.infra.db.postgres_db import PostgresDb
from tests.infra.db.redis_db import RedisDb
from tests.infra.drones.factory import DroneFactory
from tests.infra.events.hub import Events
from tests.infra.missions import MissionWaits
from tests.infra.sim.control import ScopedSimulator
from tests.infra.ui.actor_ui import ActorUi
from tests.infra.waiting import Waiter


@dataclass(frozen=True)
class Databases:
    postgres: PostgresDb
    redis: RedisDb


class Skyhaul:
    """One test's view of the system. It starts as the admin; the other actors sign in when
    first used. Every part is injected (design note, section 2)."""

    def __init__(
        self,
        *,
        actors: Actors,
        browser: ActorBrowser,
        db: Databases,
        drones: DroneFactory,
        sim: ScopedSimulator,
        waiter: Waiter,
        sessions: SessionProbe,
        missions: MissionWaits,
        events: Events,
    ) -> None:
        self._actors = actors
        self._browser = browser
        self._shared: dict[StaffRole, Actor] = {}
        self.db = db
        self.drones = drones
        """Drones in this test's namespace."""
        self.sim = sim
        """Limited to this test's namespace."""
        self.waiter = waiter
        self.sessions = sessions
        """Whether the server still accepts a session kept from a browser."""
        self.missions = missions
        """Waits for what a mission becomes. Create and read missions through ``api``."""
        self.events = events
        """The live events: ``events.listen(actor, drone)``, closed with the test."""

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

    def new_actor(self, role: StaffRole) -> Actor:
        """A separate session on a new user, in the API and in the browser, retired when the
        test ends. Use it to log out or to test sessions: it cannot affect the shared
        actors."""
        return Actor(self._actors.new(role), self._browser, shared_as=None)

    def as_user(self, account: Account) -> Actor:
        """A separate session of this test's on a user the suite owns (``suite_actors``), in
        a browser context of its own. Signing it out ends only this session."""
        return Actor(account, self._browser, shared_as=None)

    def signed_out_ui(self) -> ActorUi:
        """A tab with no session that records no artifacts: the only place a test may type a
        password. Take the user from ``new_actor`` or ``suite_actors``."""
        return self._browser.signed_out()

    def _shared_actor(self, role: StaffRole) -> Actor:
        if role not in self._shared:
            self._shared[role] = Actor(self._actors.shared(role), self._browser, shared_as=role)
        return self._shared[role]
