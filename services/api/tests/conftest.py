"""An API app with unreachable dependencies (no test here talks to Postgres or Redis) and
two test-only routes: one that parses a JSON body and one that fails."""

from __future__ import annotations

import json
import secrets
from collections.abc import Iterator
from contextlib import ExitStack
from pathlib import Path
from typing import Any

import pytest
import redis
from flask import Flask, jsonify, request
from flask.testing import FlaskClient
from jsonschema import Draft202012Validator
from skyhaul_api import create_app
from skyhaul_api.auth.permissions import public
from skyhaul_api.commands.publisher import CommandPublisher
from skyhaul_api.config import Config
from skyhaul_api.realtime import stop_realtime
from stack_support import Stack, running_stack

CONTRACT_PATH = Path(__file__).resolve().parents[3] / "contracts" / "openapi" / "fleet-api.v1.json"
FAULT_MARKER = "fault-detail-that-must-not-leak"


HERE = Path(__file__).resolve().parent
STACK_KEY = pytest.StashKey[Stack | BaseException]()
STACK_EXIT_KEY = pytest.StashKey[ExitStack]()


@pytest.hookimpl(trylast=True)
def pytest_collection_finish(session: pytest.Session) -> None:
    """Starts the stack before the first test when a selected test here needs it.

    pytest-timeout counts a test's fixture setup against its 30 s, so a stack started by the
    ``stack`` fixture would bill the containers' start to whichever test runs first. On a slow
    runner that start alone took 28 s, and the first test timed out on its next request."""
    if session.config.option.collectonly:
        return
    if not any(
        "stack" in item.fixturenames and item.path.is_relative_to(HERE) for item in session.items
    ):
        return
    exits = ExitStack()
    session.stash[STACK_EXIT_KEY] = exits
    try:
        session.stash[STACK_KEY] = exits.enter_context(running_stack())
    except Exception as error:  # surfaces in each test that asks for the stack, as before
        session.stash[STACK_KEY] = error


def pytest_sessionfinish(session: pytest.Session) -> None:
    exits = session.stash.get(STACK_EXIT_KEY, None)
    if exits is not None:
        exits.close()


@pytest.fixture(scope="session")
def stack(request: pytest.FixtureRequest) -> Stack:
    """Real Postgres, Redis and RabbitMQ for the session: the integration tests and the API
    layer both use it (needs Docker; only tests marked ``integration`` ask for it). Started
    in ``pytest_collection_finish``, outside any test's timeout, and stopped at session end."""
    started = request.session.stash.get(STACK_KEY, None)
    if started is None:
        raise RuntimeError(
            "the stack was not started: no selected test under services/api asked for it"
        )
    if isinstance(started, BaseException):
        raise started
    return started


@pytest.fixture(autouse=True)
def _flush_rate_limits(request: pytest.FixtureRequest) -> None:
    """Redis holds the rate-limit counters: every test that uses the stack starts with none."""
    if "stack" in request.fixturenames:
        redis.Redis.from_url(request.getfixturevalue("stack").redis_url).flushdb()


@pytest.fixture(scope="session")
def contract() -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(CONTRACT_PATH.read_text())
    return loaded


@pytest.fixture(scope="session")
def error_validator(contract: dict[str, Any]) -> Draft202012Validator:
    """Validates a body against the contract's Error schema (with its $refs)."""
    # The contract's local $refs (#/components/...) resolve against this root.
    return Draft202012Validator(
        {**contract["components"]["schemas"]["Error"], "components": contract["components"]}
    )


@pytest.fixture(scope="session")
def contract_path() -> Path:
    return CONTRACT_PATH


@pytest.fixture(scope="session")
def fault_secret() -> str:
    """Text inside the test fault's exception; it must never reach a response."""
    return FAULT_MARKER


@pytest.fixture
def app() -> Iterator[Flask]:
    app = create_app(
        Config(
            database_url="postgresql+psycopg://nobody@127.0.0.1:1/none",
            redis_url="redis://127.0.0.1:1/0",
            jwt_secret=secrets.token_hex(32),
            rabbitmq_host="127.0.0.1",
            rabbitmq_user="nobody",
            rabbitmq_password=secrets.token_hex(8),
            rabbitmq_port=1,
        ),
        # Never started: not connected, and every publish resolves as STOPPED.
        publisher=CommandPublisher(lambda: None),
    )

    @app.post("/api/v1/_test/echo")
    @public
    def echo() -> Any:
        return jsonify(request.get_json())

    @app.get("/api/v1/_test/fault")
    @public
    def fault() -> Any:
        raise RuntimeError(FAULT_MARKER)

    yield app
    stop_realtime(app)  # the fan-out and sweep threads must not outlive the test


@pytest.fixture
def client(app: Flask) -> FlaskClient:
    """The unit app's own test client: no server, no token."""
    return app.test_client()
