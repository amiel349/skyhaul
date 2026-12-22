"""A Testcontainers RabbitMQ for the whole session, and the simulator as a real subprocess
(`python -m skyhaul_drone_sim`), so signals and the real main thread are exercised."""

from __future__ import annotations

import json
import os
import secrets
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest
from sim_support.broker import Broker, rabbitmq
from sim_support.command_client import CommandClient

from tests.client.domains.simulator import SimulatorApi
from tests.client.framework_log import FrameworkLog
from tests.client.redaction import Redactor
from tests.client.transport import HttpTransport, StaticToken

TESTS_DIR = Path(__file__).resolve().parents[1]
READY_TIMEOUT_S = 30.0
REQUEST_TIMEOUT_S = 10.0


@pytest.fixture(scope="session")
def broker() -> Iterator[Broker]:
    with rabbitmq() as running:
        yield running


@dataclass
class SimProcess:
    process: subprocess.Popen[bytes]
    log_path: Path
    control: SimulatorApi

    def logs(self) -> list[dict[str, Any]]:
        """The JSON lines the simulator has finished writing. The last line is skipped until
        its newline arrives: the process may be writing it while the test reads."""
        text = self.log_path.read_text(errors="replace")
        complete = text[: text.rfind("\n") + 1]
        return [json.loads(line) for line in complete.splitlines() if line.startswith("{")]

    def has_logged(self, msg: str) -> bool:
        return any(line.get("msg") == msg for line in self.logs())

    def wait_logged(self, msg: str, timeout_s: float = READY_TIMEOUT_S) -> None:
        deadline = time.monotonic() + timeout_s
        while not self.has_logged(msg):
            assert self.process.poll() is None, self.log_path.read_text()
            assert time.monotonic() < deadline, f"simulator never logged {msg!r}"
            time.sleep(0.05)

    def signal(self, signum: int) -> None:
        self.process.send_signal(signum)

    def wait(self, timeout_s: float) -> int:
        return self.process.wait(timeout_s)


type StartSim = Callable[..., SimProcess]


@pytest.fixture
def start_sim(broker: Broker, tmp_path: Path) -> Iterator[StartSim]:
    """Start simulator subprocesses; every one still running is stopped at teardown."""
    started: list[SimProcess] = []
    clients: list[httpx.Client] = []

    def start(
        drones: list[str], *, module: str = "skyhaul_drone_sim", wait_ready: bool = True, **env: str
    ) -> SimProcess:
        log_path = tmp_path / f"sim-{len(started)}.log"
        token, port = secrets.token_hex(32), free_port()
        environ = {
            "PATH": os.environ.get("PATH", ""),
            "PYTHONPATH": str(TESTS_DIR),
            "RABBITMQ_HOST": broker.host,
            "RABBITMQ_PORT": str(broker.port),
            "RABBITMQ_USER": broker.user,
            "RABBITMQ_PASSWORD": broker.password,
            "SIM_DRONES": ",".join(drones),
            "SIM_CONTROL_TOKEN": token,
            "SIM_CONTROL_PORT": str(port),
            **env,
        }
        # One file: the JSON log lines are on stderr (skyhaul_drone_sim.logs). A traceback
        # is not JSON and is skipped by logs(); the failure messages show the whole file.
        log_file = log_path.open("wb")
        process = subprocess.Popen(  # noqa: S603 - our own interpreter and module
            [sys.executable, "-m", module], env=environ, stderr=log_file, stdout=log_file
        )
        http = httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=REQUEST_TIMEOUT_S)
        clients.append(http)
        sim = SimProcess(process, log_path, _control(http, token))
        started.append(sim)
        if wait_ready:
            sim.wait_logged("consuming commands")
        return sim

    yield start
    for http in clients:
        http.close()
    for sim in started:
        if sim.process.poll() is None:
            sim.signal(signal.SIGTERM)
            try:
                sim.wait(15)
            except subprocess.TimeoutExpired:
                sim.process.kill()
                sim.wait(5)


def _control(http: httpx.Client, token: str) -> SimulatorApi:
    """The shared client of the control API, which drives the simulator here."""
    redactor = Redactor()
    sent = StaticToken(redactor.secret(token))
    return SimulatorApi(HttpTransport(http, FrameworkLog(redactor), token=sent))


def free_port() -> int:
    """A port the OS just handed out, for one simulator's control API."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port


@pytest.fixture
def client(broker: Broker) -> Iterator[CommandClient]:
    with CommandClient(broker.params) as command_client:
        yield command_client


@pytest.fixture
def drone(request: pytest.FixtureRequest) -> str:
    """A drone id no other test uses, so leftover commands cannot answer for this one."""
    return f"it{secrets.token_hex(4)}-d001"
