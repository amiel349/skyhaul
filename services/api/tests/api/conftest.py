"""The API layer's own ``skyhaul``: the API served over HTTP on a real Postgres, Redis and
RabbitMQ, and the shared client (``tests/client``) pointed at it (ADR 0028).

It has the shape of the E2E ``skyhaul`` (actors, visitors, one client) but is its own, smaller
fixture: no drones, no simulator, no browser. It imports nothing from ``tests/infra``;
``tests/infra_tests/test_layers.py`` enforces that.

Isolation is by unique emails; Redis (rate-limit counters) is flushed before each test.
"""

from __future__ import annotations

import json
import secrets
import threading
import time
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from functools import partial

import httpx
import pika
import pytest
import redis
from flask import Flask
from seam_fakes.fake_control import FakeControl
from seam_fakes.fake_publisher import ScriptedPublisher
from skyhaul_api import create_app
from skyhaul_api.auth.passwords import hash_password
from skyhaul_api.commands.publisher import Outcome
from skyhaul_api.commands.routes import PUBLISHER_KEY
from skyhaul_api.config import Config
from skyhaul_api.realtime import FANOUT_KEY, stop_realtime
from skyhaul_api.sandbox import SANDBOX_KEY, stop_sandboxes
from skyhaul_api.sandbox import area as geo
from skyhaul_contracts.topology import COMMAND_EXCHANGE, drone_binding, routing_key
from skyhaul_fleet_core.clock import FakeClock
from skyhaul_fleet_core.keys import EVENTS_CHANNEL, drone_state_key, sandbox_limit_pattern
from skyhaul_fleet_core.models import (
    LIVE_SANDBOX_STATES,
    Alert,
    AlertCode,
    AlertSeverity,
    AlertSource,
    Command,
    CommandStatus,
    Drone,
    Mission,
    MissionEvent,
    MissionState,
    Role,
    Sandbox,
    SandboxState,
    Telemetry,
    User,
)
from sqlalchemy import Engine, create_engine, func, update
from sqlalchemy.orm import Session
from stack_support import AMQP_USER, PASSWORD, Stack
from werkzeug.serving import BaseWSGIServer, make_server

from tests.client.actor import Actor
from tests.client.client import ApiSessions, Credentials, SkyhaulApi, VisitorSession
from tests.client.edge import EdgeProbes
from tests.client.events.listener import EventListener, new_socket_client, refusal
from tests.client.framework_log import FrameworkLog
from tests.client.redaction import Redactor

REQUEST_TIMEOUT_S = 10.0
EVENT_TIMEOUT_S = 10.0
SUBSCRIBE_TIMEOUT_S = 10.0
WORKER_DRAIN_S = 20.0
HEARTBEAT_TIMEOUT_S = 5.0
PUBLISHED_S = 10.0


@dataclass(frozen=True)
class Served:
    app: Flask
    url: str
    simulator: FakeControl | None = None
    """The fake of the simulator's control API, when sandboxes are on."""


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
    with serving_sandboxes(stack, sandbox_config(stack)) as running:
        yield running


@pytest.fixture(name="sandbox_config")
def sandbox_config_fixture(stack: Stack) -> Callable[..., Config]:
    """``sandbox_config`` for this stack: ``sandbox_config(visitor_limit_per_ip=31)``."""
    return partial(sandbox_config, stack)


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
def serving_sandboxes(stack: Stack, config: Config) -> Iterator[Served]:
    """``config``'s app with the fake of the simulator's control API, its sandbox workers
    drained and stopped at the end."""
    control = FakeControl(stack.redis_url)
    app = create_app(config, sandbox_control=control)
    with serving(app) as running:
        yield replace(running, simulator=control)
        control.release()
        app.extensions[SANDBOX_KEY].worker.drain(WORKER_DRAIN_S)
        stop_sandboxes(app)
    control.close()


@dataclass(frozen=True)
class SandboxRows:
    """A RUNNING sandbox with one of each row its owner can reach: a drone, a mission with an
    event, a live alert and a removed one, a command and a telemetry row."""

    namespace: str
    drone: str
    mission: str
    alert: str
    removed_alert: str
    command: str

    def ids(self) -> set[str]:
        return {self.drone, self.mission, self.alert, self.removed_alert, self.command}


@dataclass
class Skyhaul:
    """What an API-layer test uses: staff who sign in over HTTP, a way to read or write the
    database as the owner, and the drones' latest state in Redis. Visitors start only on
    ``skyhaul_with_sandboxes``, which also has ``simulator`` and ``settle``."""

    url: str
    sessions: ApiSessions
    redactor: Redactor
    log: FrameworkLog
    edge: EdgeProbes
    """Probes of what no route names (an unknown path, a wrong method, a request id the API
    must replace), at the served app: here the API origin and the web origin are the same."""
    _engine: Engine = field(repr=False)
    _redis_url: str = field(repr=False)
    clock: FakeClock | None = None
    """The app's clock, on ``skyhaul_with_clock`` only: ``clock.advance(seconds)``."""
    _simulator: FakeControl | None = field(default=None, repr=False)
    _app: Flask | None = field(default=None, repr=False)
    _listeners: list[EventListener] = field(default_factory=list, repr=False)

    @property
    def simulator(self) -> FakeControl:
        """The fake of the simulator's control API (the ``sandbox_control`` seam), when
        sandboxes are on: what it was asked (``spawns``, ``resets``, ``faults``), and the
        drones' first heartbeats (``heartbeats = False``: the test plays them with
        ``heartbeat(drone_id)``)."""
        assert self._simulator is not None, "sandboxes are off"
        return self._simulator

    def settle(self) -> None:
        """Wait until every sandbox start and stop begun so far has finished: the app's queue
        of sandbox jobs is drained (nothing sleeps)."""
        assert self._app is not None, "no app"
        assert self._simulator is not None, "sandboxes are off"
        drained = self._app.extensions[SANDBOX_KEY].worker.drain(WORKER_DRAIN_S)
        assert drained, "sandbox jobs did not finish"

    def add_sandbox(
        self,
        owner_id: str,
        state: SandboxState,
        *,
        drone_count: int = 1,
        age: timedelta = timedelta(0),
    ) -> Sandbox:
        """A sandbox row as the manager leaves it, ``age`` old (its last activity and state
        change), with no drone in the simulator: other owners' load, an earlier run, or a run
        idle for minutes, which no request reaches without waiting."""
        when = datetime.now(UTC) - age
        sandbox = Sandbox(
            user_id=uuid.UUID(owner_id),
            namespace=geo.new_namespace(),
            state=state,
            drone_count=drone_count,
            options={"positions": [], "patrols": False},
            last_activity_at=when,
            state_changed_at=when,
        )
        with self.database() as db:
            db.add(sandbox)
            db.commit()
        return sandbox

    def add_sandbox_rows(self, owner_id: str) -> SandboxRows:
        """A RUNNING sandbox of ``owner_id`` with one of each namespaced row, written as the
        simulator, the ingestor and earlier requests would have left them (none of them runs
        in this layer). The namespace column of each row is generated from its drone."""
        namespace = self.add_sandbox(owner_id, SandboxState.RUNNING).namespace
        now = datetime.now(UTC)
        drone = f"{namespace}-d001"
        owner = uuid.UUID(owner_id)
        with self.database() as db:
            db.add(Drone(id=drone, name="Sandbox drone", home_lat=32.0, home_lon=34.8))
            db.flush()
            mission = Mission(
                drone_id=drone,
                state=MissionState.PLANNED,
                waypoints=[{"lat": 32.0, "lon": 34.8, "altitude_m": 30.0}],
                correlation_id=uuid.uuid4(),
                created_by=owner,
            )
            alerts = [
                Alert(
                    drone_id=drone,
                    code=AlertCode.LOW_BATTERY,
                    severity=AlertSeverity.WARNING,
                    message="Battery low",
                    source=AlertSource.DRONE,
                    raised_at=now,
                    deleted_at=deleted_at,
                    deleted_by=owner if deleted_at else None,
                )
                for deleted_at in (None, now)
            ]
            command = Command(
                id=uuid.uuid4(),
                drone_id=drone,
                type="LAND",
                payload={},
                correlation_id=uuid.uuid4(),
                status=CommandStatus.SENT,
                requested_by=owner,
            )
            db.add_all([mission, *alerts, command])
            db.flush()
            db.add(MissionEvent(mission_id=mission.id, ts=now, kind="created", data={}))
            db.add(
                Telemetry(
                    msg_id=uuid.uuid4(), drone_id=drone, type="BATTERY", ts=now, payload={"pct": 50}
                )
            )
            db.commit()
            return SandboxRows(
                namespace,
                drone,
                str(mission.id),
                str(alerts[0].id),
                str(alerts[1].id),
                str(command.id),
            )

    def idle_for(self, namespace: str, idle: timedelta) -> None:
        """The sandbox's last activity moves ``idle`` into the past, by the database's clock."""
        with self.database() as db:
            db.execute(
                update(Sandbox)
                .where(Sandbox.namespace == namespace)
                .values(last_activity_at=func.now() - idle)
            )
            db.commit()

    def end_live_sandboxes(self) -> None:
        """Every live sandbox, earlier tests' too, is marked STOPPED, so the capacity sum
        across all sandboxes starts at 0."""
        with self.database() as db:
            db.execute(
                update(Sandbox)
                .where(Sandbox.state.in_(LIVE_SANDBOX_STATES))
                .values(state=SandboxState.STOPPED)
            )
            db.commit()

    def sandbox_limits(self, namespace: str) -> list[str]:
        """The keys of the sandbox's own rate-limit buckets in Redis (``rl:sbx:<ns>:<bucket>``
        under the limiter's prefix), which a stop deletes."""
        return self._redis_keys(sandbox_limit_pattern(namespace))

    def live_states(self, namespace: str) -> list[str]:
        """The keys of the latest state of the namespace's drones in Redis (``drone:<id>``)."""
        return self._redis_keys(f"drone:{namespace}-*")  # drone_state_key's "drone:<id>"

    def _redis_keys(self, pattern: str) -> list[str]:
        client = redis.Redis.from_url(self._redis_url)
        try:
            return sorted(key.decode() for key in client.scan_iter(match=pattern))
        finally:
            client.close()

    def listen(
        self, who: Actor | VisitorSession, *drone_ids: str, every_sandbox: bool = False
    ) -> EventListener:
        """A Socket.IO listener, already in its rooms, that hears what ``who`` is sent about
        ``drone_ids`` (and their namespaces; with ``every_sandbox``, of any sandbox). Open it
        before the action. It is closed after the test, which fails if it lost an event."""
        listener = EventListener(
            new_socket_client(),
            self.url,
            who.token,
            drone_ids,
            log=self.log,
            redact=self.redactor.redact,
            timeout=EVENT_TIMEOUT_S,
            connect_timeout=REQUEST_TIMEOUT_S,
            every_sandbox=every_sandbox,
        )
        listener.connect()
        self._listeners.append(listener)
        return listener

    def refusal(self, auth: Mapping[str, str] | None, query: str = "") -> str:
        """The reason the server gives for refusing a socket that connects with ``auth``, and
        ``query`` after the URL (``?token=...``, which the server must ignore)."""
        return refusal(
            new_socket_client(),
            self.url + query,
            auth,
            connect_timeout=REQUEST_TIMEOUT_S,
            redact=self.redactor.redact,
        )

    def publish(self, event: str, data: Mapping[str, object]) -> None:
        """Publish ``event`` on the Redis channel the API fans out to its sockets, as the
        ingestor and the sandbox manager do: no ingestor runs in this layer."""
        client = redis.Redis.from_url(self._redis_url)
        try:
            client.publish(EVENTS_CHANNEL, json.dumps({"event": event, "data": dict(data)}))
        finally:
            client.close()

    def close_listeners(self) -> None:
        listeners, self._listeners = self._listeners, []
        failures: list[Exception] = []
        for listener in listeners:
            try:
                listener.close()
            except Exception as exc:
                failures.append(exc)
        if failures:
            raise ExceptionGroup("live events were lost", failures)

    def actor(self, role: Role) -> Actor:
        """A new staff user with a password, signed in through ``POST /auth/login``."""
        return Actor(self.sessions.sign_in(self.credentials(self.add_user(role))))

    def add_user(self, role: Role) -> str:
        """A new staff user with the password ``PASSWORD``, not signed in: its email. For the
        sign-in tests, whose every login counts toward the address's limit."""
        email = f"{role.value}-{uuid.uuid4().hex[:8]}@example.com"
        with self.database() as db:
            db.add(User(email=email, password_hash=hash_password(PASSWORD), role=role))
            db.commit()
        return email

    def visitor(self) -> VisitorSession:
        """A passwordless visit, started through ``POST /auth/visitor``."""
        return self.sessions.new_visitor()

    def credentials(self, email: str, password: str = PASSWORD) -> Credentials:
        return Credentials(email, self.redactor.secret(password))

    @contextmanager
    def sessions_sending(self, headers: Mapping[str, str]) -> Iterator[ApiSessions]:
        """Sessions whose every request also carries ``headers``: what nginx adds in front."""
        with httpx.Client(
            base_url=self.url, timeout=REQUEST_TIMEOUT_S, headers=dict(headers)
        ) as client:
            yield ApiSessions(client, self.log, self.redactor)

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
def anonymous(skyhaul: Skyhaul) -> SkyhaulApi:
    """The API as somebody who is not signed in."""
    return skyhaul.sessions.anonymous()


@pytest.fixture
def admin(skyhaul: Skyhaul) -> SkyhaulApi:
    """The API as a new admin, signed in: ``admin.drones.get(drone_id)``."""
    return skyhaul.actor(Role.ADMIN).api


@pytest.fixture
def dispatcher(skyhaul: Skyhaul) -> SkyhaulApi:
    return skyhaul.actor(Role.DISPATCHER).api


@pytest.fixture
def viewer(skyhaul: Skyhaul) -> SkyhaulApi:
    return skyhaul.actor(Role.VIEWER).api


@pytest.fixture
def skyhaul_with_sandboxes(served_with_sandboxes: Served, stack: Stack) -> Iterator[Skyhaul]:
    yield from _skyhaul(served_with_sandboxes, stack)


@pytest.fixture
def skyhaul_on(stack: Stack) -> Callable[[Config], AbstractContextManager[Skyhaul]]:
    """An app of its own, served with ``config`` for the ``with`` block: what a broker that
    is unreachable, or has no queue for a command, needs, or a visitor limit of its own
    (``sandbox_config``: then with the fake simulator)."""

    @contextmanager
    def on(config: Config) -> Iterator[Skyhaul]:
        if config.sandbox_enabled:
            with serving_sandboxes(stack, config) as running:
                yield from _skyhaul(running, stack)
        else:
            with serving(create_app(config)) as running:
                yield from _skyhaul(running, stack)

    return on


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


@pytest.fixture
def skyhaul_on_script(stack: Stack) -> Callable[..., AbstractContextManager[Scripted]]:
    """An app of its own whose publisher answers each publish with the next outcome
    (``"confirmed"``, ``"expired"``, ...), for the ``with`` block: for what a real broker
    cannot do on cue, like confirming ARM and then letting START_MISSION's deadline pass.
    Everything else (HTTP, Postgres, Redis) is real."""

    @contextmanager
    def on(*outcomes: str) -> Iterator[Scripted]:
        publisher = ScriptedPublisher(Outcome(outcome) for outcome in outcomes)
        with serving(create_app(stack.config(), publisher=publisher)) as running:
            for skyhaul in _skyhaul(running, stack):
                yield Scripted(skyhaul, publisher)

    return on


@pytest.fixture
def skyhaul_with_sweep(stack: Stack) -> Iterator[Skyhaul]:
    """``skyhaul_with_clock`` whose socket sweep runs every second (its shortest interval),
    so a test that moves the clock past a token's expiry sees the sweep end the socket."""
    clock = FakeClock(wall_start=datetime.now(UTC))
    with serving(create_app(stack.config(socket_sweep_s=1), clock=clock)) as running:
        yield from _skyhaul(running, stack, clock)


@pytest.fixture
def skyhaul_with_clock(stack: Stack) -> Iterator[Skyhaul]:
    """An app of its own on a clock that only the test moves (the ``clock`` seam of
    ``create_app``): token expiry and the refresh grace window read it. It starts at the real
    time, because the rows the app writes are compared with it."""
    clock = FakeClock(wall_start=datetime.now(UTC))
    with serving(create_app(stack.config(), clock=clock)) as running:
        yield from _skyhaul(running, stack, clock)


def _skyhaul(served: Served, stack: Stack, clock: FakeClock | None = None) -> Iterator[Skyhaul]:
    redactor = Redactor()
    log = FrameworkLog(redactor)
    engine = create_engine(stack.database_url)
    with httpx.Client(base_url=served.url, timeout=REQUEST_TIMEOUT_S) as client:
        sessions = ApiSessions(client, log, redactor)
        skyhaul = Skyhaul(
            served.url,
            sessions,
            redactor,
            log,
            EdgeProbes(client, client, log),
            engine,
            stack.redis_url,
            clock,
            _simulator=served.simulator,
            _app=served.app,
        )
        yield skyhaul
        skyhaul.close_listeners()
        if served.simulator is not None:  # the module's fake is shared: back to its default
            served.simulator.heartbeats = True
    engine.dispose()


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


@dataclass(frozen=True)
class Published:
    """One command message as the API put it on the broker."""

    routing_key: str
    envelope: dict[str, object]


class BrokerListener:
    """The broker listener of the design doc: reads the commands the app publishes, on a queue
    of its own bound to the command exchange for the drones it is told to listen to. No drone
    and no ingestor run in this layer; what a drone answers is the ingestor's integration tests
    and E2E's."""

    def __init__(self, parameters: pika.ConnectionParameters) -> None:
        self._connection = pika.BlockingConnection(parameters)
        self._channel = self._connection.channel()
        declared = self._channel.queue_declare("", exclusive=True, auto_delete=True)
        self._queue: str = declared.method.queue

    def listen(self, drone_id: str, only: str | None = None) -> None:
        """Every command for ``drone_id`` from now on lands on this listener's queue, or only
        the ``only`` ones (``"ARM"``): on a vhost with no other queue, the rest is unroutable."""
        key = drone_binding(drone_id) if only is None else routing_key(drone_id, only)
        self._channel.queue_bind(self._queue, COMMAND_EXCHANGE, routing_key=key)

    def next(self, timeout_s: float = PUBLISHED_S) -> Published:
        """The next command on the queue, in the order the app published them."""
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            method, _, body = self._channel.basic_get(self._queue, auto_ack=True)
            if method is not None:
                return Published(method.routing_key, json.loads(body))
            self._connection.process_data_events(time_limit=0.05)
        raise AssertionError(f"no command published within {timeout_s} s")

    def until(self, msg_id: str) -> list[Published]:
        """Every command up to and including the one with ``msg_id``. Send a command after the
        ones that must not be published and wait for it: the app publishes in order, so what
        has not arrived before it never will."""
        seen: list[Published] = []
        while not seen or seen[-1].envelope["msg_id"] != msg_id:
            seen.append(self.next())
        return seen

    def close(self) -> None:
        self._connection.close()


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
