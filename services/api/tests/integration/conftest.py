"""An API app on the session's ``stack`` (services/api/tests/conftest.py), connected as
``skyhaul_api``, with its real command publisher. Tests write their fixtures as the owner
(``database_url``).

Tests isolate by unique emails and drone ids; Redis (rate-limit counters) is flushed before
each test. The flying mission tests also start the ingestor (a thread) and the simulator (a
subprocess); see ``test_mission_flights.py``.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import Any

import pytest
from api_support.fake_control import FakeControl
from api_support.skyhaul_client import Actor, SkyhaulClient
from flask import Flask
from skyhaul_api import create_app
from skyhaul_api.auth.passwords import hash_password
from skyhaul_api.auth.sessions import access_claims
from skyhaul_api.auth.tokens import issue_for
from skyhaul_api.auth.visitors import visitor_email
from skyhaul_api.commands.routes import PUBLISHER_KEY
from skyhaul_api.config import Config
from skyhaul_api.database import SESSIONS_KEY
from skyhaul_api.realtime import stop_realtime
from skyhaul_api.sandbox import REAPER_KEY, SANDBOX_KEY, init_sandboxes, stop_sandboxes
from skyhaul_api.sandbox.manager import SandboxManager
from skyhaul_api.sandbox.reaper import Reaper
from skyhaul_fleet_core.clock import Clock
from skyhaul_fleet_core.models import LIVE_SANDBOX_STATES, Role, Sandbox, SandboxState, User
from sqlalchemy import create_engine, update
from sqlalchemy.orm import Session
from stack_support import PASSWORD, Stack

# Upper bounds for waits on events, never sleeps.
WORKER_DRAIN_S = 20.0
HEARTBEAT_TIMEOUT_S = 5.0


@pytest.fixture(scope="session")
def api_app(stack: Stack) -> Iterator[Flask]:
    app = create_app(stack.config())
    yield app
    app.extensions[PUBLISHER_KEY].stop()
    stop_realtime(app)


@pytest.fixture
def make_app() -> Iterator[Callable[..., Flask]]:
    """Builds an API app from a config. The seams of ``create_app`` are keywords: ``clock`` when
    the test moves time, ``publisher`` for a scripted or counting one, ``sandbox_control`` for a
    fake simulator. Every app is stopped after the test, also a failed one."""
    apps: list[Flask] = []

    def make(
        config: Config,
        clock: Clock | None = None,
        *,
        publisher: Any = None,
        sandbox_control: Any = None,
    ) -> Flask:
        app = create_app(config, publisher, sandbox_control, clock)
        apps.append(app)
        return app

    yield make
    for app in apps:
        app.extensions[PUBLISHER_KEY].stop()
        stop_realtime(app)
        stop_sandboxes(app)


@pytest.fixture
def api(api_app: Flask) -> SkyhaulClient:
    return SkyhaulClient(api_app)


@dataclass(frozen=True)
class Sandboxes:
    """Sandboxes switched on in an app for one test, with a fake simulator."""

    manager: SandboxManager
    control: FakeControl
    reaper: Reaper

    def settle(self) -> None:
        """Wait until every start and stop the test began has finished (no sleeping)."""
        assert self.manager.worker.drain(WORKER_DRAIN_S), "sandbox jobs did not finish"


@contextmanager
def switch_on_sandboxes(
    app: Flask, stack: Stack, monkeypatch: pytest.MonkeyPatch, **settings: object
) -> Iterator[Sandboxes]:
    """``SANDBOX_ENABLED`` for ``app`` with a ``FakeControl``. The reaper thread waits an hour
    (tests call ``run_once``). Every sandbox left live by an earlier test is ended first, so
    the capacity sum starts at 0."""
    _end_live_sandboxes(stack)
    config = replace(
        app.extensions["skyhaul.config"],
        **{
            "sandbox_enabled": True,
            "sandbox_reaper_s": 3600,
            "sandbox_heartbeat_timeout_s": HEARTBEAT_TIMEOUT_S,
            **settings,
        },
    )
    monkeypatch.setitem(app.extensions, "skyhaul.config", config)
    control = FakeControl(stack.redis_url)
    manager = init_sandboxes(
        app,
        config,
        app.extensions["skyhaul.engine"],
        app.extensions[SESSIONS_KEY],
        app.extensions["skyhaul.redis"],
        control,
    )
    try:
        yield Sandboxes(manager, control, app.extensions[REAPER_KEY])
    finally:
        control.release()
        manager.worker.drain(WORKER_DRAIN_S)
        stop_sandboxes(app)
        app.extensions.pop(SANDBOX_KEY, None)
        app.extensions.pop(REAPER_KEY, None)
        control.close()
        _end_live_sandboxes(stack)


@pytest.fixture
def sandbox_settings(request: pytest.FixtureRequest) -> dict[str, object]:
    """Config values for ``sandboxes``; a test sets them with
    ``@pytest.mark.parametrize("sandbox_settings", [{...}], indirect=True)``."""
    return dict(getattr(request, "param", {}))


@pytest.fixture
def sandboxes(
    api_app: Flask,
    stack: Stack,
    monkeypatch: pytest.MonkeyPatch,
    sandbox_settings: dict[str, object],
) -> Iterator[Sandboxes]:
    with switch_on_sandboxes(api_app, stack, monkeypatch, **sandbox_settings) as on:
        yield on


def _end_live_sandboxes(stack: Stack) -> None:
    engine = create_engine(stack.database_url)
    with engine.begin() as connection:
        connection.execute(
            update(Sandbox)
            .where(Sandbox.state.in_(LIVE_SANDBOX_STATES))
            .values(state=SandboxState.STOPPED)
        )
    engine.dispose()


@pytest.fixture
def db_session(stack: Stack) -> Iterator[Session]:
    engine = create_engine(stack.database_url)
    with Session(engine, expire_on_commit=False) as session:
        yield session
    engine.dispose()


@pytest.fixture
def password() -> str:
    """The password of every staff user made by ``make_user``."""
    return PASSWORD


@pytest.fixture
def make_user(db_session: Session) -> Callable[[Role], User]:
    """A staff user with ``PASSWORD``, or a visitor as ``POST /auth/visitor`` makes one: a
    synthetic address and no password."""

    def make(role: Role) -> User:
        if role is Role.VISITOR:
            user = User(email=visitor_email(), password_hash=None, role=role)
        else:
            user = User(
                email=f"{role.value}-{uuid.uuid4().hex[:8]}@example.com",
                password_hash=hash_password(PASSWORD),
                role=role,
            )
        db_session.add(user)
        db_session.commit()
        return user

    return make


@pytest.fixture
def token_for(api: SkyhaulClient) -> Callable[[User], str]:
    def login(user: User) -> str:
        response = api.auth.login(user.email, PASSWORD)
        assert response.status_code == 200, response.get_json()
        token: str = response.get_json()["access_token"]
        return token

    return login


@pytest.fixture
def actor_for(api_app: Flask) -> Callable[[User], Actor]:
    """Staff sign in with their password. A visitor cannot, so their access token is minted
    with the claims a visitor session carries."""

    def authenticate(user: User) -> Actor:
        if user.role is Role.VISITOR:
            secret = api_app.extensions["skyhaul.config"].jwt_secret
            with api_app.app_context():  # the ns claim is read from the database
                claims = access_claims(user)
            return Actor(user, SkyhaulClient(api_app, token=issue_for(claims, secret)))
        client = SkyhaulClient(api_app)
        client.sign_in(user.email, PASSWORD)
        return Actor(user, client)

    return authenticate


@pytest.fixture
def make_actor(
    make_user: Callable[[Role], User], actor_for: Callable[[User], Actor]
) -> Callable[[Role], Actor]:
    def make(role: Role) -> Actor:
        return actor_for(make_user(role))

    return make


@pytest.fixture
def admin(make_actor: Callable[[Role], Actor]) -> Actor:
    return make_actor(Role.ADMIN)


@pytest.fixture
def dispatcher(make_actor: Callable[[Role], Actor]) -> Actor:
    return make_actor(Role.DISPATCHER)


@pytest.fixture
def viewer(make_actor: Callable[[Role], Actor]) -> Actor:
    return make_actor(Role.VIEWER)
