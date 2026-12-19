"""The API layer's own ``skyhaul``: the API served over HTTP on a real Postgres, Redis and
RabbitMQ, and the shared client (``tests/client``) pointed at it (ADR 0028).

It has the shape of the E2E ``skyhaul`` (actors, visitors, one client) but is its own, smaller
fixture: no drones, no simulator, no browser. It imports nothing from ``tests/infra``;
``tests/infra_tests/test_layers.py`` enforces that.

Isolation is by unique emails; Redis (rate-limit counters) is flushed before each test.
"""

from __future__ import annotations

import json
import threading
import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field

import httpx
import pytest
import redis
from api_support.fake_control import FakeControl
from flask import Flask
from skyhaul_api import create_app
from skyhaul_api.auth.passwords import hash_password
from skyhaul_api.commands.routes import PUBLISHER_KEY
from skyhaul_api.realtime import FANOUT_KEY, stop_realtime
from skyhaul_api.sandbox import SANDBOX_KEY, stop_sandboxes
from skyhaul_fleet_core.keys import drone_state_key
from skyhaul_fleet_core.models import Role, User
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session
from stack_support import PASSWORD, Stack
from werkzeug.serving import BaseWSGIServer, make_server

from tests.client.actor import Actor
from tests.client.client import ApiSessions, Credentials, VisitorSession
from tests.client.framework_log import FrameworkLog
from tests.client.redaction import Redactor

REQUEST_TIMEOUT_S = 10.0
SUBSCRIBE_TIMEOUT_S = 10.0
WORKER_DRAIN_S = 20.0
HEARTBEAT_TIMEOUT_S = 5.0


@dataclass(frozen=True)
class Served:
    app: Flask
    url: str


@contextmanager
def serving(app: Flask) -> Iterator[Served]:
    """``app`` on ``127.0.0.1``, a free port, with its real command publisher and fan-out."""
    server: BaseWSGIServer = make_server("127.0.0.1", 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, name="api-layer-server", daemon=True)
    thread.start()
    assert app.extensions[FANOUT_KEY].wait_subscribed(SUBSCRIBE_TIMEOUT_S), "fan-out never started"
    yield Served(app, f"http://127.0.0.1:{server.server_port}")
    server.shutdown()
    thread.join(SUBSCRIBE_TIMEOUT_S)
    stop_realtime(app)
    app.extensions[PUBLISHER_KEY].stop()


@pytest.fixture(scope="module")
def served(stack: Stack) -> Iterator[Served]:
    """The default app: sandboxes off, so a visitor cannot start and a sandbox route is 404."""
    with serving(create_app(stack.config())) as running:
        yield running


@pytest.fixture(scope="module")
def served_with_sandboxes(stack: Stack) -> Iterator[Served]:
    """The app with ``SANDBOX_ENABLED`` and the fake of the simulator's control API (the
    ``sandbox_control`` seam): visitors start and the sandbox routes are reachable. The reaper
    thread waits an hour."""
    config = stack.config(
        sandbox_enabled=True, sandbox_reaper_s=3600, sandbox_heartbeat_timeout_s=HEARTBEAT_TIMEOUT_S
    )
    control = FakeControl(stack.redis_url)
    app = create_app(config, sandbox_control=control)
    with serving(app) as running:
        yield running
        control.release()
        app.extensions[SANDBOX_KEY].worker.drain(WORKER_DRAIN_S)
        stop_sandboxes(app)
    control.close()


@dataclass
class Skyhaul:
    """What an API-layer test uses: staff who sign in over HTTP, a way to read or write the
    database as the owner, and the drones' latest state in Redis. Visitors start only on
    ``skyhaul_with_sandboxes``."""

    url: str
    sessions: ApiSessions
    redactor: Redactor
    log: FrameworkLog
    _engine: Engine = field(repr=False)
    _redis_url: str = field(repr=False)

    def actor(self, role: Role) -> Actor:
        """A new staff user with a password, signed in through ``POST /auth/login``."""
        email = f"{role.value}-{uuid.uuid4().hex[:8]}@example.com"
        with self.database() as db:
            db.add(User(email=email, password_hash=hash_password(PASSWORD), role=role))
            db.commit()
        return Actor(self.sessions.sign_in(self.credentials(email)))

    def visitor(self) -> VisitorSession:
        """A passwordless visit, started through ``POST /auth/visitor``."""
        return self.sessions.new_visitor()

    def credentials(self, email: str, password: str = PASSWORD) -> Credentials:
        return Credentials(email, self.redactor.secret(password))

    @contextmanager
    def database(self) -> Iterator[Session]:
        """A session as the owner, for fixtures and for what only the database shows."""
        with Session(self._engine, expire_on_commit=False) as session:
            yield session

    def set_live_state(self, drone_id: str, state: Mapping[str, object]) -> None:
        """Write a drone's latest state where the ingestor keeps it (the Redis hash
        ``drone:<id>``, each field JSON-encoded): no ingestor runs in this layer, and the drone
        endpoints merge that state into their answers."""
        client = redis.Redis.from_url(self._redis_url)
        try:
            client.hset(
                drone_state_key(drone_id),
                mapping={name: json.dumps(value) for name, value in state.items()},
            )
        finally:
            client.close()


@pytest.fixture
def skyhaul(served: Served, stack: Stack) -> Iterator[Skyhaul]:
    yield from _skyhaul(served, stack)


@pytest.fixture
def skyhaul_with_sandboxes(served_with_sandboxes: Served, stack: Stack) -> Iterator[Skyhaul]:
    yield from _skyhaul(served_with_sandboxes, stack)


def _skyhaul(served: Served, stack: Stack) -> Iterator[Skyhaul]:
    redactor = Redactor()
    log = FrameworkLog(redactor)
    engine = create_engine(stack.database_url)
    with httpx.Client(base_url=served.url, timeout=REQUEST_TIMEOUT_S) as client:
        sessions = ApiSessions(client, log, redactor)
        yield Skyhaul(served.url, sessions, redactor, log, engine, stack.redis_url)
    engine.dispose()
