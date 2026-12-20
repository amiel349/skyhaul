"""The copilot's API layer: the copilot served over HTTP on a real Redis with the ACL that
production runs, a fake fleet API and the scripted model (``tools/fake_llm``) served beside it,
and the shared client (``tests/client``) pointed at the copilot (ADR 0028).

Copilot reads the caller's identity, sandbox and fleet from the fleet API. Below E2E a test runs
one Skyhaul service, so ``copilot_fakes.fake_fleet`` stands in for the fleet: a test registers a
``Visitor`` there and talks to copilot with that visitor's token. What copilot asked the fleet is
what the fake recorded. It imports nothing from ``tests/infra``; ``test_layers.py`` enforces
that. Isolation is by a new visitor per test; Redis keys are per user."""

from __future__ import annotations

import secrets
import socket
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

import httpx
import pytest
from copilot_fakes.fake_fleet import FakeFleet, Visitor
from copilot_stack import CopilotRedis, copilot_redis
from flask import Flask
from skyhaul_copilot import create_app
from skyhaul_copilot.config import CopilotConfig
from skyhaul_copilot.gemini import GeminiConfig
from skyhaul_copilot.messages import MessageConfig
from werkzeug.serving import BaseWSGIServer, make_server

from tests.client.domains.copilot import CopilotApi
from tests.client.framework_log import FrameworkLog
from tests.client.redaction import Redactor, Secret
from tests.client.transport import HttpTransport, StaticToken
from tools.fake_llm.server import create_app as create_fake_llm

REQUEST_TIMEOUT_S = 10.0
MODEL_TIMEOUT_S = 2.0
"""Short, so a test of a model that never answers waits seconds, not the production 20."""
MODEL_KEY = "e2e-fake-llm"
"""The one model key the scripted model takes (not a secret: it reaches no real model)."""


@contextmanager
def serving(app: Flask, name: str) -> Iterator[str]:
    """``app`` on ``127.0.0.1``, a free port; yields its base URL."""
    server: BaseWSGIServer = make_server("127.0.0.1", 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, name=name, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    thread.join(REQUEST_TIMEOUT_S)


def closed_port() -> int:
    """A port nothing listens on: bound, then released."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


@dataclass(frozen=True)
class FakeModel:
    """The scripted model, served: ``url`` is copilot's model URL, ``control`` the client of its
    control routes (``/control/...``) with its token."""

    url: str
    control: httpx.Client


@pytest.fixture(scope="session")
def redis_server() -> Iterator[CopilotRedis]:
    with copilot_redis() as server:
        yield server


@pytest.fixture(scope="session")
def fleet() -> Iterator[tuple[FakeFleet, str]]:
    fake = FakeFleet()
    with serving(fake.app, "fake-fleet") as url:
        yield fake, url


@pytest.fixture(scope="session")
def fake_model() -> Iterator[FakeModel]:
    token = secrets.token_urlsafe(32)
    with (
        serving(create_fake_llm(token), "fake-llm") as url,
        httpx.Client(
            base_url=url, headers={"Authorization": f"Bearer {token}"}, timeout=REQUEST_TIMEOUT_S
        ) as control,
    ):
        yield FakeModel(f"{url}/v1beta/interactions", control)


def copilot_config(
    redis_server: CopilotRedis, fleet_url: str, model: FakeModel, **changes: object
) -> CopilotConfig:
    """Copilot as dev and E2E run it: the scripted model, any country allowed."""
    settings: dict[str, object] = {
        "fleet_url": f"{fleet_url}/api/v1/",
        "redis_password": redis_server.password,
        "redis_host": redis_server.host,
        "redis_port": redis_server.port,
        "gemini": GeminiConfig(MODEL_KEY, model.url, "fake-model", timeout_s=MODEL_TIMEOUT_S),
        "messages": MessageConfig(allow_unknown_country=True),
    }
    return CopilotConfig(**{**settings, **changes})  # type: ignore[arg-type]


@pytest.fixture(scope="session")
def copilot_url(
    redis_server: CopilotRedis, fleet: tuple[FakeFleet, str], fake_model: FakeModel
) -> Iterator[str]:
    with serving(create_app(copilot_config(redis_server, fleet[1], fake_model)), "copilot") as url:
        yield url


@dataclass
class Copilot:
    """The copilot served, as one test sees it: ``visitor()`` registers a caller with the fake
    fleet, ``as_(visitor)`` is copilot's client with that caller's token."""

    url: str
    fleet: FakeFleet
    _client: httpx.Client
    _log: FrameworkLog
    _redactor: Redactor

    def visitor(self, **state: object) -> Visitor:
        visitor = self.fleet.add(Visitor(**state))  # type: ignore[arg-type]
        self._redactor.register(visitor.token)
        return visitor

    def as_(self, visitor: Visitor) -> CopilotApi:
        return self.with_token(visitor.token)

    def with_token(self, token: str) -> CopilotApi:
        self._redactor.register(token)
        return CopilotApi(HttpTransport(self._client, self._log, token=StaticToken(Secret(token))))

    def anonymous(self) -> CopilotApi:
        return CopilotApi(HttpTransport(self._client, self._log))


def _copilot(url: str, fleet: FakeFleet) -> Iterator[Copilot]:
    redactor = Redactor()
    with httpx.Client(base_url=url, timeout=REQUEST_TIMEOUT_S) as client:
        yield Copilot(url, fleet, client, FrameworkLog(redactor), redactor)


@pytest.fixture
def copilot(copilot_url: str, fleet: tuple[FakeFleet, str]) -> Iterator[Copilot]:
    yield from _copilot(copilot_url, fleet[0])


@pytest.fixture
def copilot_without_redis(
    redis_server: CopilotRedis, fleet: tuple[FakeFleet, str], fake_model: FakeModel
) -> Iterator[Copilot]:
    """A copilot of its own whose Redis port is one nothing listens on."""
    settings = copilot_config(redis_server, fleet[1], fake_model, redis_port=closed_port())
    with serving(create_app(settings), "copilot-without-redis") as url:
        yield from _copilot(url, fleet[0])
