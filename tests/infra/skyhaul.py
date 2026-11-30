"""The facade a test works through. Fixtures build it; tests never construct its parts."""

from __future__ import annotations

from dataclasses import dataclass

from tests.infra.actors import Actors
from tests.infra.api.client import Actor, SkyhaulApi
from tests.infra.api.models import StaffRole
from tests.infra.db.postgres_db import PostgresDb
from tests.infra.db.redis_db import RedisDb
from tests.infra.drones.factory import DroneFactory
from tests.infra.sim.control import ScopedSimulator
from tests.infra.waiting import Waiter


@dataclass(frozen=True)
class Databases:
    postgres: PostgresDb
    redis: RedisDb


class Skyhaul:
    """One test's view of the system. It starts as the admin; the other actors sign in when
    first used. ``ui``, ``events`` and fake drones join in later pull requests, each as one
    more injected part (design note, section 2)."""

    def __init__(
        self,
        *,
        actors: Actors,
        db: Databases,
        drones: DroneFactory,
        sim: ScopedSimulator,
        waiter: Waiter,
    ) -> None:
        self._actors = actors
        self.db = db
        self.drones = drones
        """Drones in this test's namespace."""
        self.sim = sim
        """Limited to this test's namespace."""
        self.waiter = waiter

    @property
    def admin(self) -> Actor:
        return self._actors.shared(StaffRole.ADMIN)

    @property
    def dispatcher(self) -> Actor:
        return self._actors.shared(StaffRole.DISPATCHER)

    @property
    def viewer(self) -> Actor:
        return self._actors.shared(StaffRole.VIEWER)

    @property
    def api(self) -> SkyhaulApi:
        """The admin's API: what a test uses unless the actor matters."""
        return self.admin.api

    def new_actor(self, role: StaffRole) -> Actor:
        """A separate session on a new user, retired when the test ends. Use it to log out or
        to test sessions: it cannot affect the shared actors."""
        return self._actors.new(role)
