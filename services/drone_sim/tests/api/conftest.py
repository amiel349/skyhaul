"""The simulator's API layer: the whole simulator in process on a real RabbitMQ, its control API
served on 127.0.0.1 at a port the OS picks, and the shared client (``tests/client``,
``SimulatorApi``) pointed at it (ADR 0028).

One simulator serves the session; each test spawns in a namespace of its own. A test whose
simulator must differ (a fake clock, a broker it cannot reach) gets one of its own. It imports
nothing from ``tests/infra``; ``tests/infra_tests/test_layers.py`` enforces that."""

from __future__ import annotations

import logging
import secrets
import socket
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

import httpx
import pytest
from sim_support.broker import Broker, rabbitmq
from sim_support.command_client import CommandClient
from sim_support.config import sim_config
from skyhaul_drone_sim.clock import Clock, FakeClock
from skyhaul_drone_sim.config import SimConfig
from skyhaul_drone_sim.handlers import registry
from skyhaul_drone_sim.logs import JsonFormatter
from skyhaul_drone_sim.simulator import Simulator

from tests.client.domains.simulator import SimulatorApi
from tests.client.framework_log import FrameworkLog
from tests.client.redaction import Redactor, Secret
from tests.client.transport import HttpTransport, StaticToken

REQUEST_TIMEOUT_S = 10.0
START_TIMEOUT_S = 30.0
SEEDED = "seeded-d001"
"""A drone that exists from startup (``SIM_DRONES``): spawning over it is a 409."""


def production_log(records: list[logging.LogRecord]) -> str:
    """The records as the simulator's own log handler writes them (``JsonFormatter``)."""
    return "\n".join(JsonFormatter().format(record) for record in records)


def new_namespace(prefix: str = "t") -> str:
    """A namespace no other test uses (``^[a-z0-9]{1,16}$``)."""
    return prefix + secrets.token_hex(4)


@dataclass
class Served:
    """One simulator, running, with its control API's URL."""

    sim: Simulator
    url: str
    config: SimConfig
    _redactor: Redactor = field(default_factory=Redactor, repr=False)
    _clients: list[httpx.Client] = field(default_factory=list, repr=False)

    def api(self, token: str | None = "") -> SimulatorApi:
        """The control API's client: with the simulator's token by default, ``None`` for none,
        or any other token."""
        sent = self.config.control_token if token == "" else token
        if sent is not None:
            self._redactor.register(sent)
        log = FrameworkLog(self._redactor)
        client = httpx.Client(base_url=self.url, timeout=REQUEST_TIMEOUT_S)
        self._clients.append(client)
        return SimulatorApi(
            HttpTransport(client, log, token=None if sent is None else StaticToken(Secret(sent)))
        )


@contextmanager
def serving(config: SimConfig, clock: Clock | None = None) -> Iterator[Served]:
    """The simulator in a thread, as ``python -m skyhaul_drone_sim`` runs it, until the test is
    done: then it is stopped and joined."""
    sim = Simulator(config, registry=registry, clock=clock)
    thread = threading.Thread(target=sim.run, name="simulator", daemon=True)
    thread.start()
    deadline = time.monotonic() + START_TIMEOUT_S
    while sim.control is None:
        assert thread.is_alive(), "the simulator stopped before its control API bound"
        assert time.monotonic() < deadline, "the control API never bound"
        time.sleep(0.01)
    served = Served(sim, f"http://127.0.0.1:{sim.control.port}", config)
    try:
        yield served
    finally:
        for client in served._clients:
            client.close()
        sim.stop()
        thread.join(START_TIMEOUT_S)
    assert not thread.is_alive(), "the simulator did not stop"


def _on(broker: Broker, **changes: object) -> SimConfig:
    return sim_config(
        rabbitmq_host=broker.host,
        rabbitmq_port=broker.port,
        rabbitmq_user=broker.user,
        rabbitmq_password=broker.password,
        **changes,
    )


def _wait_healthy(served: Served) -> None:
    api = served.api(None)
    deadline = time.monotonic() + START_TIMEOUT_S
    while not api.healthy():
        assert time.monotonic() < deadline, "the simulator never became healthy"
        time.sleep(0.05)


@pytest.fixture(scope="session")
def broker() -> Iterator[Broker]:
    with rabbitmq() as running:
        yield running


@pytest.fixture(scope="session")
def simulator(broker: Broker) -> Iterator[Served]:
    """The session's simulator, on the real clock, with one seeded drone."""
    with serving(_on(broker, drones=(SEEDED,))) as served:
        _wait_healthy(served)
        yield served


@pytest.fixture
def simulator_on_a_fake_clock(broker: Broker) -> Iterator[Served]:
    """A simulator of the test's own whose clock moves only when the test says (the ``clock``
    seam): a job's next due time is exact."""
    with serving(_on(broker), clock=FakeClock()) as served:
        _wait_healthy(served)
        yield served


@pytest.fixture
def simulator_without_a_broker() -> Iterator[Served]:
    """A simulator of the test's own whose broker address answers nothing: its control API is
    up, its connections never open. The port stays bound, never listening, until the test ends,
    so a connection is refused and no other process can take the port meanwhile."""
    with socket.socket() as held:
        held.bind(("127.0.0.1", 0))
        port = int(held.getsockname()[1])
        config = sim_config(rabbitmq_host="127.0.0.1", rabbitmq_port=port, connect_timeout_s=60.0)
        with serving(config) as served:
            yield served


@pytest.fixture
def listener(broker: Broker) -> Iterator[CommandClient]:
    """The broker as a ground station sees it: sends commands, receives what drones publish."""
    with CommandClient(broker.params) as client:
        yield client


@pytest.fixture
def namespace() -> Callable[..., str]:
    return new_namespace
