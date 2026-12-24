"""The API layer's ``skyhaul``: the running system as one test sees it (ADR 0028). It gives
people, test data and a way to look inside. It only holds them: each part does its own job."""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import cached_property

from skyhaul_fleet_core.clock import FakeClock
from skyhaul_fleet_core.models import Role

from tests.client.actor import Actor
from tests.client.client import ApiSessions, SkyhaulApi, VisitorSession
from tests.client.edge import EdgeProbes
from tests.client.framework_log import FrameworkLog
from tests.client.redaction import Redactor

from .database import Database
from .events import Events
from .redis_state import RedisState
from .sandboxes import Sandboxes
from .seed import SeedData


@dataclass
class Skyhaul:
    """``admin``, ``dispatcher`` and ``viewer`` are created and signed in on first use, and are
    then the same person for the whole test: take the ones a test needs on its first line."""

    url: str
    sessions: ApiSessions
    """Clients for a token or credentials the test already has."""
    seed: SeedData
    db: Database
    redis: RedisState
    events: Events
    edge: EdgeProbes
    """Probes of what no route names (an unknown path, a wrong method, a request id the API
    must replace)."""
    log: FrameworkLog
    redactor: Redactor = field(repr=False)

    @cached_property
    def admin(self) -> Actor:
        return self.new_actor(Role.ADMIN)

    @cached_property
    def dispatcher(self) -> Actor:
        return self.new_actor(Role.DISPATCHER)

    @cached_property
    def viewer(self) -> Actor:
        return self.new_actor(Role.VIEWER)

    @cached_property
    def anonymous_api(self) -> SkyhaulApi:
        """The API as somebody who is not signed in."""
        return self.sessions.anonymous()

    def new_actor(self, role: Role) -> Actor:
        """Always a new user, signed in through ``POST /auth/login``."""
        return Actor(self.sessions.sign_in(self.seed.add_user(role)))

    def new_visitor(self) -> VisitorSession:
        """A passwordless visit, started through ``POST /auth/visitor``."""
        return self.sessions.new_visitor()


@dataclass
class SkyhaulWithClock(Skyhaul):
    clock: FakeClock
    """The app's clock, which only the test moves: ``clock.advance(seconds)``."""


@dataclass
class SkyhaulWithSandboxes(Skyhaul):
    sandboxes: Sandboxes
