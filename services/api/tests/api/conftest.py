"""The API layer's own ``skyhaul``: the API served over HTTP on a real Postgres, Redis and
RabbitMQ, and the shared client (``tests/client``) pointed at it (ADR 0028).

It has the shape of the E2E ``skyhaul`` (actors, visitors, one client) but is its own, smaller
fixture: no drones, no simulator, no browser. It imports nothing from ``tests/infra``;
``tests/infra_tests/test_layers.py`` enforces that.

Isolation is by unique emails; Redis (rate-limit counters) is flushed before each test.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

import httpx
import pytest
import redis
from flask import Flask
from skyhaul_api import create_app
from skyhaul_api.auth.passwords import hash_password
from skyhaul_api.commands.routes import PUBLISHER_KEY
from skyhaul_api.realtime import FANOUT_KEY, stop_realtime
from skyhaul_fleet_core.models import Role, User
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from stack_support import PASSWORD, Stack
from werkzeug.serving import BaseWSGIServer, make_server

from tests.client.actor import Actor
from tests.client.client import ApiSessions, Credentials
from tests.client.framework_log import FrameworkLog
from tests.client.redaction import Redactor

REQUEST_TIMEOUT_S = 10.0
SUBSCRIBE_TIMEOUT_S = 10.0


@dataclass(frozen=True)
class Served:
    app: Flask
    url: str


@pytest.fixture(scope="module")
def served(stack: Stack) -> Iterator[Served]:
    """The app on ``127.0.0.1``, a free port, with its real command publisher and fan-out."""
    app = create_app(stack.config())
    server: BaseWSGIServer = make_server("127.0.0.1", 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, name="api-layer-server", daemon=True)
    thread.start()
    assert app.extensions[FANOUT_KEY].wait_subscribed(SUBSCRIBE_TIMEOUT_S), "fan-out never started"
    yield Served(app, f"http://127.0.0.1:{server.server_port}")
    server.shutdown()
    thread.join(SUBSCRIBE_TIMEOUT_S)
    stop_realtime(app)
    app.extensions[PUBLISHER_KEY].stop()


@dataclass
class Skyhaul:
    """What an API-layer test uses: staff who sign in over HTTP, and a way to read or write
    the database as the owner. Visitors need the sandbox feature and come with its domain."""

    url: str
    sessions: ApiSessions
    redactor: Redactor
    log: FrameworkLog
    _database_url: str = field(repr=False)

    def actor(self, role: Role) -> Actor:
        """A new staff user with a password, signed in through ``POST /auth/login``."""
        email = f"{role.value}-{uuid.uuid4().hex[:8]}@example.com"
        with self.database() as db:
            db.add(User(email=email, password_hash=hash_password(PASSWORD), role=role))
            db.commit()
        return Actor(self.sessions.sign_in(self.credentials(email)))

    def credentials(self, email: str, password: str = PASSWORD) -> Credentials:
        return Credentials(email, self.redactor.secret(password))

    @contextmanager
    def database(self) -> Iterator[Session]:
        """A session as the owner, for fixtures and for what only the database shows."""
        engine = create_engine(self._database_url)
        try:
            with Session(engine, expire_on_commit=False) as session:
                yield session
        finally:
            engine.dispose()


@pytest.fixture
def skyhaul(served: Served, stack: Stack) -> Iterator[Skyhaul]:
    redis.Redis.from_url(stack.redis_url).flushdb()
    redactor = Redactor()
    redactor.register(PASSWORD)
    log = FrameworkLog(redactor)
    with httpx.Client(base_url=served.url, timeout=REQUEST_TIMEOUT_S) as client:
        sessions = ApiSessions(client, log, redactor)
        yield Skyhaul(served.url, sessions, redactor, log, stack.database_url)
