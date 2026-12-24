"""The app on a free port, and a ``skyhaul`` pointed at it."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import httpx
from flask import Flask
from seam_fakes.fake_control import FakeControl
from seam_fakes.fake_publisher import ScriptedPublisher
from skyhaul_api import create_app
from skyhaul_api.commands.routes import PUBLISHER_KEY
from skyhaul_api.config import Config
from skyhaul_api.realtime import FANOUT_KEY, stop_realtime
from skyhaul_api.sandbox import SANDBOX_KEY, stop_sandboxes
from skyhaul_fleet_core.clock import FakeClock
from sqlalchemy import create_engine
from stack_support import Stack
from werkzeug.serving import BaseWSGIServer, make_server

from tests.client.client import ApiSessions
from tests.client.edge import EdgeProbes
from tests.client.framework_log import FrameworkLog
from tests.client.redaction import Redactor

from .database import Database
from .events import Events
from .redis_state import RedisState
from .sandboxes import WORKER_DRAIN_S, Sandboxes
from .seed import SeedData
from .skyhaul import Skyhaul, SkyhaulWithClock, SkyhaulWithSandboxes

REQUEST_TIMEOUT_S = 10.0
SUBSCRIBE_TIMEOUT_S = 10.0
HEARTBEAT_TIMEOUT_S = 5.0


@dataclass(frozen=True)
class Served:
    app: Flask
    url: str


@dataclass(frozen=True)
class ServedWithSandboxes(Served):
    simulator: FakeControl
    """The fake of the simulator's control API."""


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


def sandbox_config(stack: Stack, **settings: object) -> Config:
    """The stack's config with sandboxes on; the reaper thread waits an hour. ``settings``
    override any of it (``sandbox_heartbeat_timeout_s=0.5``)."""
    defaults: dict[str, object] = {
        "sandbox_enabled": True,
        "sandbox_reaper_s": 3600,
        "sandbox_heartbeat_timeout_s": HEARTBEAT_TIMEOUT_S,
    }
    return stack.config(**{**defaults, **settings})


@contextmanager
def serving_sandboxes(stack: Stack, config: Config) -> Iterator[ServedWithSandboxes]:
    """``config``'s app with the fake of the simulator's control API, its sandbox workers
    drained and stopped at the end."""
    control = FakeControl(stack.redis_url)
    app = create_app(config, sandbox_control=control)
    with serving(app) as running:
        yield ServedWithSandboxes(running.app, running.url, control)
        control.release()
        app.extensions[SANDBOX_KEY].worker.drain(WORKER_DRAIN_S)
        stop_sandboxes(app)
    control.close()


@dataclass(frozen=True)
class Scripted:
    """An app whose command publisher answers from a script (the ``publisher`` seam of
    ``create_app``), and what it was asked to publish."""

    skyhaul: Skyhaul
    publisher: ScriptedPublisher

    @property
    def sent(self) -> list[tuple[str, str]]:
        """``(command type, msg_id)`` of each publish, in order."""
        return self.publisher.sent


@contextmanager
def _parts(served: Served, stack: Stack) -> Iterator[dict[str, Any]]:
    """What every kind of ``skyhaul`` is made of, closed at the end of the test."""
    redactor = Redactor()
    log = FrameworkLog(redactor)
    engine = create_engine(stack.database_url)
    db = Database(engine)
    redis = RedisState(stack.redis_url)
    events = Events(served.url, stack.redis_url, log, redactor)
    with httpx.Client(base_url=served.url, timeout=REQUEST_TIMEOUT_S) as client:
        yield {
            "url": served.url,
            "sessions": ApiSessions(client, log, redactor),
            "seed": SeedData(db, redis, redactor),
            "db": db,
            "redis": redis,
            "events": events,
            "edge": EdgeProbes(client, client, log),
            "log": log,
            "redactor": redactor,
        }
        events.close()
    engine.dispose()


@contextmanager
def skyhaul_at(served: Served, stack: Stack) -> Iterator[Skyhaul]:
    with _parts(served, stack) as parts:
        yield Skyhaul(**parts)


@contextmanager
def skyhaul_with_clock_at(
    served: Served, stack: Stack, clock: FakeClock
) -> Iterator[SkyhaulWithClock]:
    with _parts(served, stack) as parts:
        yield SkyhaulWithClock(**parts, clock=clock)


@contextmanager
def skyhaul_with_sandboxes_at(
    served: ServedWithSandboxes, stack: Stack
) -> Iterator[SkyhaulWithSandboxes]:
    with _parts(served, stack) as parts:
        sandboxes = Sandboxes(served.app, served.simulator, parts["db"])
        yield SkyhaulWithSandboxes(**parts, sandboxes=sandboxes)
        served.simulator.heartbeats = True  # the module's fake is shared: back to its default
