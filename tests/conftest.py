"""The composition root of the E2E framework: fixtures build the object graph, and tests
never construct infrastructure classes.

Scope follows cost. Sessions here mean "one per xdist worker".
"""

from __future__ import annotations

import os
import secrets
from collections.abc import Iterator

import httpx
import pytest

from tests.infra import plugins
from tests.infra.api.client import ApiSessions, Credentials, SkyhaulApi
from tests.infra.api.models import StaffRole
from tests.infra.api.transport import ApiError, HttpTransport, StaticToken, TransportError
from tests.infra.db.postgres_db import PostgresDb, read_only_connector
from tests.infra.db.redis_db import RedisDb
from tests.infra.evidence.framework_log import FrameworkLog
from tests.infra.evidence.redaction import Redactor
from tests.infra.namespace import Namespace, NamespaceCleaner, NamespaceFactory
from tests.infra.settings import Settings, SettingsError
from tests.infra.sim.control import ScopedSimulator, SimulatorControl
from tests.infra.skyhaul import Databases, Skyhaul
from tests.infra.staff import StaffUsers
from tests.infra.waiting import Waiter


def pytest_addoption(parser: pytest.Parser) -> None:
    plugins.add_options(parser)


# trylast: Allure has set up its writer by then, and it is replaced with the redacting one.
@pytest.hookimpl(trylast=True)
def pytest_configure(config: pytest.Config) -> None:
    plugins.install(config)


# --- evidence and configuration ---------------------------------------------------------


@pytest.fixture(scope="session")
def redactor(pytestconfig: pytest.Config) -> Redactor:
    return pytestconfig.stash[plugins.EVIDENCE].redactor


@pytest.fixture(scope="session")
def framework_log(pytestconfig: pytest.Config) -> FrameworkLog:
    return pytestconfig.stash[plugins.EVIDENCE].log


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


# --- the API ----------------------------------------------------------------------------


@pytest.fixture(scope="session")
def api_sessions(
    settings: Settings, framework_log: FrameworkLog, redactor: Redactor
) -> Iterator[ApiSessions]:
    with httpx.Client(base_url=settings.api_url, timeout=settings.timeouts.http) as client:
        sessions = ApiSessions(client, framework_log, redactor)
        try:
            sessions.health().check_ready()
        except (ApiError, TransportError) as exc:
            pytest.fail(
                f"the stack at {settings.api_url} is not healthy: {exc}. Run 'make e2e-up'.",
                pytrace=False,
            )
        yield sessions


@pytest.fixture(scope="session")
def worker_tag() -> str:
    """Random per worker and run: it keeps users and namespaces unique on a reused stack."""
    return secrets.token_hex(3)


@pytest.fixture(scope="session")
def staff_users(
    settings: Settings, api_sessions: ApiSessions, redactor: Redactor, worker_tag: str
) -> Iterator[StaffUsers]:
    bootstrap = api_sessions.sign_in(Credentials(settings.admin_email, settings.admin_password))
    users = StaffUsers(bootstrap, api_sessions, redactor, worker_tag)
    yield users
    users.retire()


@pytest.fixture(scope="session")
def api(staff_users: StaffUsers) -> SkyhaulApi:
    """This worker's admin, for setup and server-side checks."""
    return staff_users.api_for(StaffRole.ADMIN)


@pytest.fixture(scope="session")
def dispatcher_api(staff_users: StaffUsers) -> SkyhaulApi:
    return staff_users.api_for(StaffRole.DISPATCHER)


# --- the databases and the simulator ----------------------------------------------------


@pytest.fixture(scope="session")
def databases(settings: Settings, framework_log: FrameworkLog) -> Iterator[Databases]:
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


# --- per test ---------------------------------------------------------------------------


@pytest.fixture(scope="session")
def namespace_factory(worker_tag: str, worker_id: str) -> NamespaceFactory:
    return NamespaceFactory(worker_tag, worker_id)


@pytest.fixture(scope="session")
def namespace_cleaner(
    simulator: SimulatorControl, databases: Databases, api: SkyhaulApi
) -> NamespaceCleaner:
    return NamespaceCleaner(simulator, databases.postgres, api.drones)


@pytest.fixture
def namespace(
    namespace_factory: NamespaceFactory, namespace_cleaner: NamespaceCleaner
) -> Iterator[Namespace]:
    """New for every test and every rerun; emptied afterwards even when the test failed."""
    fresh = namespace_factory.create()
    namespace_cleaner.prepare(fresh)
    try:
        yield fresh
    finally:
        namespace_cleaner.clean(fresh)


@pytest.fixture
def skyhaul(
    api: SkyhaulApi,
    databases: Databases,
    simulator: SimulatorControl,
    namespace: Namespace,
    waiter: Waiter,
) -> Skyhaul:
    return Skyhaul(
        api=api, db=databases, sim=ScopedSimulator(simulator, namespace.name), waiter=waiter
    )
