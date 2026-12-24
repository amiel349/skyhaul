"""The copilot's API layer: the copilot served over HTTP on a real Redis with the ACL that
production runs, a fake fleet API and the scripted model (``tools/fake_llm``) served beside it,
and the shared client (``tests/client``) pointed at the copilot (ADR 0028).

Copilot reads the caller's identity, sandbox and fleet from the fleet API. Below E2E a test runs
one Skyhaul service, so ``copilot_fakes.fake_fleet`` stands in for the fleet: a test registers a
``Visitor`` there and talks to copilot with that visitor's token. What copilot asked the fleet is
what the fake recorded. It imports nothing from ``tests/infra``; ``test_layers.py`` enforces
that. Each test registers visitors of its own, and starts on an empty Redis and a model with no
scripts (``fresh_state``), since the global model budget and the scripts are shared."""

from __future__ import annotations

import json
import secrets
import socket
import threading
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from http import HTTPStatus
from typing import Any

import httpx
import pytest
from copilot_fakes.fake_fleet import FakeFleet, Visitor
from copilot_stack import CopilotRedis, copilot_redis
from flask import Flask
from skyhaul_copilot import create_app
from skyhaul_copilot.budgets import GEMINI_LIMITS, VISITOR_LIMITS
from skyhaul_copilot.config import CopilotConfig
from skyhaul_copilot.edge import Edge
from skyhaul_copilot.gemini import GeminiConfig
from skyhaul_copilot.messages import MessageConfig
from werkzeug.serving import BaseWSGIServer, make_server

from tests.client.domains.copilot import CopilotApi
from tests.client.framework_log import FrameworkLog
from tests.client.redaction import Redactor, Secret
from tests.client.transport import HttpTransport, StaticToken
from tools.fake_llm.server import create_app as create_fake_llm

REQUEST_TIMEOUT_S = 10.0
MODEL_TIMEOUT_S = 1.0
"""Short, so a test of a model that never answers waits a second, not the production 8."""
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


Reply = dict[str, object]
"""One scripted model reply, as ``tools/fake_llm`` takes it."""


def actions(*items: dict[str, object]) -> Reply:
    """The model answers with these actions (the actions v2 document, ADR 0025)."""
    return completed(json.dumps({"schema_version": 2, "actions": list(items)}))


def answer(text: str) -> Reply:
    return actions({"type": "answer", "text": text})


def completed(text: str) -> Reply:
    """A completed interaction whose output is ``text``, valid or not."""
    step = {"type": "model_output", "content": [{"type": "text", "text": text}]}
    return {"status": HTTPStatus.OK, "body": {"status": "completed", "steps": [step]}}


def failure(status: int) -> Reply:
    return {"status": status, "body": {"error": {"code": status}}}


INCOMPLETE: Reply = {"status": HTTPStatus.OK, "body": {"status": "incomplete", "steps": []}}
HANG: Reply = {"hang_s": MODEL_TIMEOUT_S + 0.5}
"""Longer than copilot waits: its call times out."""


@dataclass(frozen=True)
class FakeModel:
    """The scripted model, served: ``url`` is copilot's model URL, ``control`` the client of its
    control routes (``/control/...``) with its token. Scripts are keyed by the message text."""

    url: str
    control: httpx.Client

    def script(self, message: str, *replies: Reply) -> None:
        """Copilot's calls for ``message`` get these replies, in order; a call after the last
        gets ``400 unscripted_message``."""
        sent = self.control.post("/control/replies", json={"message": message, "replies": replies})
        assert sent.status_code == HTTPStatus.CREATED, sent.text

    def calls(self, message: str) -> list[list[dict[str, Any]]]:
        """The input steps of each call copilot made for ``message``, oldest first."""
        record = self.control.get("/control/requests", params={"message": message})
        assert record.status_code == HTTPStatus.OK, record.text
        return [call["input"] for call in record.json()["requests"]]

    def sandbox_data(self, message: str) -> dict[str, Any]:
        """The facts the one call for ``message`` carried (fails unless there was one call)."""
        (steps,) = self.calls(message)
        return dict(_step(steps[-1])["sandbox_data"])

    def history(self, message: str) -> list[dict[str, Any]]:
        """The earlier turns the last call for ``message`` carried, as user and model steps."""
        return [_step(step) for step in self.calls(message)[-1][:-1]]

    def reset(self) -> None:
        assert self.control.delete("/control/all").status_code == HTTPStatus.NO_CONTENT


def _step(step: dict[str, Any]) -> dict[str, Any]:
    return dict(json.loads(step["content"][0]["text"]))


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


@dataclass(frozen=True)
class Options:
    """How a test's own copilot differs from the default one: as dev and E2E run it, with the
    scripted model and any country allowed."""

    allow_unknown_country: bool = True
    edge_token: str | None = None
    """``TRUSTED_EDGE``: only a request carrying this secret may name the visitor's country."""
    gemini_countries: frozenset[str] | None = None
    gemini_limits: tuple[int, int] | None = None
    """Model calls a minute and a day for everyone; None keeps the verified budget."""
    visitor_limits: tuple[int, int] | None = None
    redis_port: int | None = None
    model_url: str | None = None


def copilot_config(
    redis_server: CopilotRedis, fleet_url: str, model: FakeModel, options: Options = Options()
) -> CopilotConfig:
    messages = MessageConfig(
        allow_unknown_country=options.allow_unknown_country,
        gemini_countries=options.gemini_countries,
        gemini_limits=options.gemini_limits or GEMINI_LIMITS,
    )
    return CopilotConfig(
        fleet_url=f"{fleet_url}/api/v1/",
        redis_password=redis_server.password,
        redis_host=redis_server.host,
        redis_port=options.redis_port or redis_server.port,
        gemini=GeminiConfig(
            MODEL_KEY, options.model_url or model.url, "fake-model", timeout_s=MODEL_TIMEOUT_S
        ),
        messages=messages,
        edge=Edge(options.edge_token),
        visitor_limits=options.visitor_limits or VISITOR_LIMITS,
    )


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
    model: FakeModel
    _client: httpx.Client
    _log: FrameworkLog
    _redactor: Redactor = field(repr=False)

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


def _copilot(url: str, fleet: FakeFleet, model: FakeModel) -> Iterator[Copilot]:
    redactor = Redactor()
    with httpx.Client(base_url=url, timeout=REQUEST_TIMEOUT_S) as client:
        yield Copilot(url, fleet, model, client, FrameworkLog(redactor), redactor)


@pytest.fixture(autouse=True)
def fresh_state(redis_server: CopilotRedis, fake_model: FakeModel) -> None:
    """Nothing an earlier test left: the global model budget is shared by every visitor, and
    the model's scripts and records are keyed by message text."""
    redis_server.flush()
    fake_model.reset()


@pytest.fixture
def copilot(
    copilot_url: str, fleet: tuple[FakeFleet, str], fake_model: FakeModel
) -> Iterator[Copilot]:
    yield from _copilot(copilot_url, fleet[0], fake_model)


@pytest.fixture
def copilot_with(
    redis_server: CopilotRedis, fleet: tuple[FakeFleet, str], fake_model: FakeModel
) -> Iterator[Callable[[Options], Copilot]]:
    """``copilot_with(Options(...))``: a copilot of the test's own, served until it ends."""
    with ExitStack() as running:

        def serve(options: Options) -> Copilot:
            settings = copilot_config(redis_server, fleet[1], fake_model, options)
            url = running.enter_context(serving(create_app(settings), "copilot-own"))
            return running.enter_context(contextmanager(_copilot)(url, fleet[0], fake_model))

        yield serve


@pytest.fixture
def copilot_without_redis(copilot_with: Callable[[Options], Copilot]) -> Copilot:
    """A copilot of its own whose Redis port is one nothing listens on."""
    return copilot_with(Options(redis_port=closed_port()))
