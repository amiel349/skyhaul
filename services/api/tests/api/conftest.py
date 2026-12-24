"""The fixtures of the API layer: the API served over HTTP on a real Postgres, Redis and
RabbitMQ, and ``skyhaul``, one test's view of it (ADR 0028). What they are made of is in
``services/api/tests/api_environment``.

Isolation is by unique emails; Redis (rate-limit counters) is flushed before each test.
"""

from __future__ import annotations

import secrets
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from datetime import UTC, datetime

import httpx
import pika
import pytest
from api_environment.broker import BrokerListener
from api_environment.serving import (
    REQUEST_TIMEOUT_S,
    Scripted,
    Served,
    ServedWithSandboxes,
    sandbox_config,
    serving,
    serving_sandboxes,
    skyhaul_at,
    skyhaul_with_clock_at,
    skyhaul_with_sandboxes_at,
)
from api_environment.skyhaul import Skyhaul, SkyhaulWithClock, SkyhaulWithSandboxes
from seam_fakes.fake_publisher import ScriptedPublisher
from skyhaul_api import create_app
from skyhaul_api.commands.publisher import Outcome
from skyhaul_api.config import Config
from skyhaul_contracts.topology import COMMAND_EXCHANGE
from skyhaul_fleet_core.clock import FakeClock
from stack_support import AMQP_USER, Stack

from tests.client.client import ApiSessions, SkyhaulApi
from tests.client.framework_log import FrameworkLog
from tests.client.redaction import Redactor


@pytest.fixture(scope="module")
def served(stack: Stack) -> Iterator[Served]:
    """The default app: sandboxes off, so a visitor cannot start and a sandbox route is 404."""
    with serving(create_app(stack.config())) as running:
        yield running


@pytest.fixture(scope="module")
def served_with_sandboxes(stack: Stack) -> Iterator[ServedWithSandboxes]:
    """The app with ``SANDBOX_ENABLED`` and the fake of the simulator's control API (the
    ``sandbox_control`` seam): visitors start and the sandbox routes are reachable. The reaper
    thread waits an hour."""
    with serving_sandboxes(stack, sandbox_config(stack)) as running:
        yield running


@pytest.fixture
def skyhaul(served: Served, stack: Stack) -> Iterator[Skyhaul]:
    """One test's view of the system: ``skyhaul.dispatcher.api.missions.start(...)``."""
    with skyhaul_at(served, stack) as skyhaul:
        yield skyhaul


@pytest.fixture
def anonymous(skyhaul: Skyhaul) -> SkyhaulApi:
    """The API as somebody who is not signed in."""
    return skyhaul.anonymous_api


@pytest.fixture
def admin(skyhaul: Skyhaul) -> SkyhaulApi:
    """The API as a new admin, signed in: ``admin.drones.get(drone_id)``."""
    return skyhaul.admin.api


@pytest.fixture
def dispatcher(skyhaul: Skyhaul) -> SkyhaulApi:
    return skyhaul.dispatcher.api


@pytest.fixture
def viewer(skyhaul: Skyhaul) -> SkyhaulApi:
    return skyhaul.viewer.api


@pytest.fixture
def drone_id(skyhaul: Skyhaul) -> str:
    """A registered drone that nothing flies."""
    return skyhaul.seed.add_drone()


@pytest.fixture
def skyhaul_with_sandboxes(
    served_with_sandboxes: ServedWithSandboxes, stack: Stack
) -> Iterator[SkyhaulWithSandboxes]:
    with skyhaul_with_sandboxes_at(served_with_sandboxes, stack) as skyhaul:
        yield skyhaul


@pytest.fixture
def skyhaul_on(stack: Stack) -> Callable[[Config], AbstractContextManager[Skyhaul]]:
    """An app of its own, served with ``config`` for the ``with`` block: what a broker that
    is unreachable, or has no queue for a command, needs."""

    @contextmanager
    def on(config: Config) -> Iterator[Skyhaul]:
        with serving(create_app(config)) as running, skyhaul_at(running, stack) as skyhaul:
            yield skyhaul

    return on


@pytest.fixture
def skyhaul_with_sandboxes_on(
    stack: Stack,
) -> Callable[..., AbstractContextManager[SkyhaulWithSandboxes]]:
    """``skyhaul_with_sandboxes`` with settings of its own, for the ``with`` block:
    ``skyhaul_with_sandboxes_on(visitor_limit_per_ip=31)``."""

    @contextmanager
    def on(**settings: object) -> Iterator[SkyhaulWithSandboxes]:
        with (
            serving_sandboxes(stack, sandbox_config(stack, **settings)) as running,
            skyhaul_with_sandboxes_at(running, stack) as skyhaul,
        ):
            yield skyhaul

    return on


@pytest.fixture
def skyhaul_on_script(stack: Stack) -> Callable[..., AbstractContextManager[Scripted]]:
    """An app of its own whose publisher answers each publish with the next outcome
    (``"confirmed"``, ``"expired"``, ...), for the ``with`` block: for what a real broker
    cannot do on cue, like confirming ARM and then letting START_MISSION's deadline pass.
    Everything else (HTTP, Postgres, Redis) is real."""

    @contextmanager
    def on(*outcomes: str) -> Iterator[Scripted]:
        publisher = ScriptedPublisher(Outcome(outcome) for outcome in outcomes)
        app = create_app(stack.config(), publisher=publisher)
        with serving(app) as running, skyhaul_at(running, stack) as skyhaul:
            yield Scripted(skyhaul, publisher)

    return on


@pytest.fixture
def skyhaul_with_sweep(stack: Stack) -> Iterator[SkyhaulWithClock]:
    """``skyhaul_with_clock`` whose socket sweep runs every second (its shortest interval),
    so a test that moves the clock past a token's expiry sees the sweep end the socket."""
    clock = FakeClock(wall_start=datetime.now(UTC))
    app = create_app(stack.config(socket_sweep_s=1), clock=clock)
    with serving(app) as running, skyhaul_with_clock_at(running, stack, clock) as skyhaul:
        yield skyhaul


@pytest.fixture
def skyhaul_with_clock(stack: Stack) -> Iterator[SkyhaulWithClock]:
    """An app of its own on a clock that only the test moves (the ``clock`` seam of
    ``create_app``): token expiry and the refresh grace window read it. It starts at the real
    time, because the rows the app writes are compared with it."""
    clock = FakeClock(wall_start=datetime.now(UTC))
    app = create_app(stack.config(), clock=clock)
    with serving(app) as running, skyhaul_with_clock_at(running, stack, clock) as skyhaul:
        yield skyhaul


@pytest.fixture(name="sessions_on")
def sessions_on_fixture() -> Callable[[Config], AbstractContextManager[ApiSessions]]:
    """``sessions_on``: ``with sessions_on(config) as sessions:``."""
    return sessions_on


@contextmanager
def sessions_on(config: Config) -> Iterator[ApiSessions]:
    """An app of its own on ``config``, served, and the clients of it: for a test that brings
    the dependencies itself, because it stops them."""
    redactor = Redactor()
    with (
        serving(create_app(config)) as running,
        httpx.Client(base_url=running.url, timeout=REQUEST_TIMEOUT_S) as client,
    ):
        yield ApiSessions(client, FrameworkLog(redactor), redactor)


@pytest.fixture
def broker(stack: Stack) -> Iterator[BrokerListener]:
    listener = BrokerListener(stack.amqp())
    yield listener
    listener.close()


@pytest.fixture
def broker_without_queues(stack: Stack, vhost_without_queues: str) -> Iterator[BrokerListener]:
    """A listener on ``vhost_without_queues``: what it listens to is the only routable command
    there, so an app on that vhost has the rest come back unroutable."""
    listener = BrokerListener(stack.amqp(vhost_without_queues))
    yield listener
    listener.close()


@pytest.fixture
def vhost_without_queues(stack: Stack) -> str:
    """A virtual host with the command exchange and no queue, so the app's ``mandatory``
    publish comes back unroutable."""
    vhost = f"empty-{secrets.token_hex(3)}"
    for args in (
        ["add_vhost", vhost],
        ["set_permissions", "-p", vhost, AMQP_USER, ".*", ".*", ".*"],
    ):
        code, output = stack.rabbit.exec(["rabbitmqctl", *args])
        assert code == 0, output
    connection = pika.BlockingConnection(stack.amqp(vhost))
    connection.channel().exchange_declare(COMMAND_EXCHANGE, "topic", durable=True)
    connection.close()
    return vhost
