"""The composition root of the E2E framework: fixtures build the object graph, and tests
never construct infrastructure classes.

Tests and their suites use only these:

- ``skyhaul`` (per test): the facade. tests/e2e/ui/conftest.py gives one with a browser.
- ``skyhaul_api`` and ``skyhaul_db`` (per worker): for class, module and function setup.
- ``suite_drones`` (per class): drones in the class's own namespace.
- ``suite_actors`` (per class): users the class owns.

Everything else is wiring. Scope follows cost; "session" means one per xdist worker.
"""

from __future__ import annotations

import os
import secrets
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from http import HTTPStatus

import httpx
import pytest
from skyhaul_contracts.codec import Codec

from tests.client.client import ApiSessions, Credentials, SkyhaulApi
from tests.client.edge import EdgeProbes
from tests.client.framework_log import FrameworkLog
from tests.client.models import Drone, StaffRole
from tests.client.redaction import Redactor
from tests.client.transport import ApiError, HttpTransport, StaticToken, TransportError
from tests.infra import plugins
from tests.infra.actors import ActorFactory, Actors, SharedActors
from tests.infra.copilot import ScriptedChat
from tests.infra.db.postgres_db import PostgresDb, read_only_connector
from tests.infra.db.redis_db import RedisDb
from tests.infra.drones.broker import BrokerChannel
from tests.infra.drones.factory import DroneFactory
from tests.infra.drones.fake import FakeDrone
from tests.infra.drones.fleet import FakeFleet
from tests.infra.drones.radio import DroneRadio
from tests.infra.events.hub import Events
from tests.infra.missions import MissionWaits
from tests.infra.namespace import Namespace, NamespaceCleaner, NamespaceFactory, Namespaces
from tests.infra.settings import Settings, SettingsError
from tests.infra.sim.control import ScopedSimulator, SimulatorControl
from tests.infra.skyhaul import Databases, Skyhaul
from tests.infra.visitor import Visitors
from tests.infra.waiting import Waiter
from tests.infra.workspace import DroneFactories, StaffWorkspace


def pytest_addoption(parser: pytest.Parser) -> None:
    plugins.add_options(parser)


# trylast: Allure has set up its writer by then, and it is replaced with the redacting one.
@pytest.hookimpl(trylast=True)
def pytest_configure(config: pytest.Config) -> None:
    plugins.install(config)


# --- artifacts and configuration ---------------------------------------------------------


@pytest.fixture(scope="session")
def redactor(pytestconfig: pytest.Config) -> Redactor:
    return pytestconfig.stash[plugins.ARTIFACTS].redactor


@pytest.fixture(scope="session")
def framework_log(pytestconfig: pytest.Config) -> FrameworkLog:
    return pytestconfig.stash[plugins.ARTIFACTS].log


@pytest.fixture(scope="session")
def settings(redactor: Redactor) -> Settings:
    try:
        loaded = Settings.from_env(os.environ)
    except SettingsError as exc:
        pytest.fail(str(exc), pytrace=False)
    redactor.register(*loaded.secret_values())
    return loaded


@pytest.fixture(scope="session")
def waiter(settings: Settings, redactor: Redactor) -> Waiter:
    return Waiter(timeout=settings.timeouts.poll, redact=redactor.redact)


# --- the API and the actors -------------------------------------------------------------


@pytest.fixture(scope="session")
def api_sessions(
    settings: Settings, framework_log: FrameworkLog, redactor: Redactor
) -> Iterator[ApiSessions]:
    timeout = settings.timeouts.http
    with (
        httpx.Client(base_url=settings.api_url, timeout=timeout) as client,
        httpx.Client(base_url=settings.web_url, timeout=timeout) as web,
    ):
        sessions = ApiSessions(client, framework_log, redactor, copilot_origin=web)
        try:
            readiness = sessions.health().readiness()
        except (ApiError, TransportError) as exc:
            pytest.fail(
                f"the stack at {settings.api_url} is not healthy: {exc}. Run 'make e2e-up'.",
                pytrace=False,
            )
        if readiness.status_code != HTTPStatus.OK:
            pytest.fail(
                f"the stack at {settings.api_url} is not ready: {readiness.data.checks}. "
                "Run 'make e2e-up'.",
                pytrace=False,
            )
        yield sessions


@pytest.fixture(scope="session")
def edge_probes(
    settings: Settings, framework_log: FrameworkLog, redactor: Redactor
) -> Iterator[EdgeProbes]:
    """The two origins, each with its own connection pool, closed with the worker."""
    timeout = settings.timeouts.http
    with (
        httpx.Client(base_url=settings.api_url, timeout=timeout) as api_origin,
        httpx.Client(base_url=settings.web_url, timeout=timeout) as web_origin,
    ):
        yield EdgeProbes(api_origin, web_origin, framework_log)


@pytest.fixture(scope="session")
def worker_tag() -> str:
    """Random per worker and run: it keeps users and namespaces unique on a reused stack."""
    return secrets.token_hex(3)


@pytest.fixture(scope="session")
def actor_factory(
    settings: Settings, api_sessions: ApiSessions, redactor: Redactor, worker_tag: str
) -> ActorFactory:
    bootstrap = api_sessions.sign_in(Credentials(settings.admin_email, settings.admin_password))
    return ActorFactory(bootstrap.api.users, api_sessions, redactor, worker_tag)


@pytest.fixture(scope="session")
def shared_actors(actor_factory: ActorFactory) -> Iterator[SharedActors]:
    shared = SharedActors(actor_factory)
    yield shared
    shared.retire()


@pytest.fixture
def actors(shared_actors: SharedActors, actor_factory: ActorFactory) -> Iterator[Actors]:
    of_this_test = Actors(shared_actors, actor_factory)
    yield of_this_test
    of_this_test.retire_new()


@pytest.fixture(scope="class")
def suite_actors(shared_actors: SharedActors, actor_factory: ActorFactory) -> Iterator[Actors]:
    """Users a class shares: ``suite_actors.new(role)``, retired when the class is done.
    A test signs in as one with ``skyhaul.as_user`` and never changes the user."""
    of_this_class = Actors(shared_actors, actor_factory)
    yield of_this_class
    of_this_class.retire_new()


@pytest.fixture(scope="session")
def skyhaul_api(shared_actors: SharedActors) -> SkyhaulApi:
    """The worker's admin, for class and module setup and server-side checks."""
    return shared_actors.get(StaffRole.ADMIN).api


# --- the databases and the simulator ----------------------------------------------------


@pytest.fixture(scope="session")
def skyhaul_db(settings: Settings, framework_log: FrameworkLog) -> Iterator[Databases]:
    """Named, read-only queries on Postgres and Redis."""
    timeout = settings.timeouts.http
    postgres = PostgresDb(read_only_connector(settings.database_url, timeout), framework_log)
    redis_db = RedisDb.from_url(settings.redis_url, framework_log, timeout)
    yield Databases(postgres, redis_db)
    postgres.close()
    redis_db.close()


@pytest.fixture(scope="session")
def simulator(
    settings: Settings, framework_log: FrameworkLog, waiter: Waiter
) -> Iterator[SimulatorControl]:
    with httpx.Client(base_url=settings.sim_url, timeout=settings.timeouts.http) as client:
        token = StaticToken(settings.sim_control_token)
        yield SimulatorControl(HttpTransport(client, framework_log, token=token), waiter)


# --- namespaces and their drones ----------------------------------------------------------


@pytest.fixture(scope="session")
def namespace_factory(worker_tag: str, worker_id: str) -> NamespaceFactory:
    return NamespaceFactory(worker_tag, worker_id)


@pytest.fixture(scope="session")
def namespaces(
    namespace_factory: NamespaceFactory,
    simulator: SimulatorControl,
    skyhaul_db: Databases,
    skyhaul_api: SkyhaulApi,
) -> Namespaces:
    cleaner = NamespaceCleaner(simulator, skyhaul_db.postgres, skyhaul_api.drones)
    return Namespaces(namespace_factory, cleaner)


@pytest.fixture(scope="session")
def codec() -> Codec:
    return Codec()  # thread-safe: one for the worker


@pytest.fixture(scope="session")
def drone_factory_for(
    skyhaul_api: SkyhaulApi,
    simulator: SimulatorControl,
    waiter: Waiter,
    settings: Settings,
    codec: Codec,
    redactor: Redactor,
    framework_log: FrameworkLog,
) -> DroneFactories:
    """A factory for one namespace. Leaving it switches its fake drones off."""

    def make_drone(drone: Drone, radio: DroneRadio) -> FakeDrone:
        timeout = settings.timeouts.event
        return FakeDrone(drone, radio, codec, redact=redactor.redact, command_timeout=timeout)

    def make_radio(namespace: Namespace) -> DroneRadio:
        # A namespace is unique across workers and runs, and so is the queue named after it.
        timeout = settings.timeouts.http
        channel = BrokerChannel(
            settings.broker_url, namespace.name, codec, framework_log, timeout=timeout
        )
        return DroneRadio(channel, timeout=timeout, redact=redactor.redact)

    @contextmanager
    def owned(namespace: Namespace) -> Iterator[DroneFactory]:
        fakes = FakeFleet(lambda: make_radio(namespace), make_drone)
        try:
            yield DroneFactory(
                namespace,
                skyhaul_api.drones,
                skyhaul_api.alerts,
                ScopedSimulator(simulator, namespace.name),
                waiter,
                fakes=fakes,
                launch_timeout=settings.timeouts.slow_operation,
            )
        finally:
            fakes.close()

    return owned


@pytest.fixture
def staff_workspace(
    namespaces: Namespaces, drone_factory_for: DroneFactories, simulator: SimulatorControl
) -> Iterator[StaffWorkspace]:
    """``skyhaul.drones`` and ``skyhaul.sim``: a namespace new for every test and every
    rerun, opened by the first use and emptied afterwards even when the test failed. A test
    that does not use them (a visitor's) resets and cleans nothing. Torn down after the
    browser tabs and the live events, so a page never watches its drones being removed."""
    workspace = StaffWorkspace(namespaces, drone_factory_for, simulator)
    yield workspace
    workspace.close()


@pytest.fixture(scope="class")
def suite_namespace(namespaces: Namespaces) -> Iterator[Namespace]:
    """For data a class shares: set up once, emptied at class teardown even when tests
    failed. A rerun of one test keeps it, because the class is not set up again."""
    with namespaces.owned() as fresh:
        yield fresh


@pytest.fixture(scope="class")
def suite_drones(
    suite_namespace: Namespace, drone_factory_for: DroneFactories
) -> Iterator[DroneFactory]:
    with drone_factory_for(suite_namespace) as drones:
        yield drones


# --- the live events ----------------------------------------------------------------------


@pytest.fixture
def live_events(
    settings: Settings,
    framework_log: FrameworkLog,
    redactor: Redactor,
    # Not used here: set up first, so a listener is closed before its actor is retired and
    # its drones are removed.
    actors: Actors,
    staff_workspace: StaffWorkspace,
) -> Iterator[Events]:
    events = Events(
        settings.api_url, log=framework_log, redact=redactor.redact, timeouts=settings.timeouts
    )
    yield events
    events.close()


@pytest.fixture(scope="session")
def fake_llm_transport(settings: Settings, framework_log: FrameworkLog) -> Iterator[HttpTransport]:
    with httpx.Client(base_url=settings.fake_llm_url, timeout=settings.timeouts.http) as client:
        yield HttpTransport(
            client, framework_log, token=StaticToken(settings.fake_llm_control_token)
        )


@pytest.fixture
def scripted_chat(fake_llm_transport: HttpTransport) -> Iterator[ScriptedChat]:
    with ExitStack() as cleanup:
        yield ScriptedChat(fake_llm_transport, cleanup)


# --- the facade ---------------------------------------------------------------------------


@pytest.fixture
def skyhaul(
    actors: Actors,
    skyhaul_db: Databases,
    staff_workspace: StaffWorkspace,
    live_events: Events,
    waiter: Waiter,
    api_sessions: ApiSessions,
    skyhaul_api: SkyhaulApi,
    edge_probes: EdgeProbes,
    scripted_chat: ScriptedChat,
    settings: Settings,
) -> Iterator[Skyhaul]:
    facade = Skyhaul(
        actors=actors,
        db=skyhaul_db,
        workspace=staff_workspace,
        visitors=Visitors(api_sessions, waiter, timeout=settings.timeouts.slow_operation),
        events=live_events,
        waiter=waiter,
        sessions=api_sessions.session_probe(),
        edge=edge_probes,
        scripted_chat=scripted_chat,
        missions=MissionWaits(
            skyhaul_api.missions, waiter, timeout=settings.timeouts.slow_operation
        ),
    )
    yield facade
    # After a failure too.
    facade.close()
