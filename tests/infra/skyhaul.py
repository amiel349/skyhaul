"""The facade a test works through. Fixtures build it; tests never construct its parts."""

from __future__ import annotations

from dataclasses import dataclass

from tests.infra.api.client import SkyhaulApi
from tests.infra.db.postgres_db import PostgresDb
from tests.infra.db.redis_db import RedisDb
from tests.infra.sim.control import ScopedSimulator
from tests.infra.waiting import Waiter


@dataclass(frozen=True)
class Databases:
    postgres: PostgresDb
    redis: RedisDb


@dataclass(frozen=True)
class Skyhaul:
    """``ui``, ``drones`` (fake drones) and ``events`` join in later pull requests, each as
    one more injected field (design note, section 2)."""

    api: SkyhaulApi
    """Signed in as this worker's admin."""
    db: Databases
    sim: ScopedSimulator
    """Limited to this test's namespace."""
    waiter: Waiter
