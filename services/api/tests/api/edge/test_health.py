"""``/healthz`` and ``/readyz`` over HTTP (#24, #26), and sign-in failing closed without Redis.

Liveness is public and says nothing but ``ok``. Readiness names each dependency: the last test
brings its own Postgres, Redis and RabbitMQ, because it stops them one by one.
"""

from __future__ import annotations

import secrets
import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from dataclasses import dataclass
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from skyhaul_api.config import Config
from testcontainers.community.postgres import PostgresContainer
from testcontainers.community.rabbitmq import RabbitMqContainer
from testcontainers.community.redis import RedisContainer

from tests.client.client import ApiSessions
from tests.client.domains.health import HealthApi
from tests.client.models import Readiness, ReadinessChecks
from tests.client.redaction import Secret
from tests.client.response import ApiResponse

if TYPE_CHECKING:  # the fixture's type; pytest finds the fixture by name
    from ..conftest import Skyhaul

pytestmark = pytest.mark.integration

# Same tags as deploy/compose.yaml.
POSTGRES_IMAGE = "postgres:16-alpine"
REDIS_IMAGE = "redis:7.4-alpine"
RABBITMQ_IMAGE = "rabbitmq:3.13-management-alpine"
AMQP_USER = "skyhaul-test"
ALL_UP = ReadinessChecks(db=True, redis=True, publisher=True)
READY_WITHIN_S = 20.0


def wait_for_checks(health: HealthApi, checks: ReadinessChecks) -> ApiResponse[Readiness]:
    """The readiness response once its checks are ``checks``: the publisher connects, and finds
    the broker gone, in the background."""
    deadline = time.monotonic() + READY_WITHIN_S
    while True:
        response = health.readiness()
        if response.data.checks == checks:
            return response
        assert time.monotonic() < deadline, response.data
        time.sleep(0.2)


def test_liveness_is_ok_without_a_session_at_both_paths(skyhaul: Skyhaul) -> None:
    """The unversioned path is what the container's health check and nginx ask."""
    assert skyhaul.sessions.health().liveness().data.status == "ok"
    unversioned = skyhaul.edge.public_liveness()
    assert (unversioned.status, unversioned.state, unversioned.keys) == (
        HTTPStatus.OK,
        "ok",
        {"status"},
    )


def test_readiness_is_ready_without_a_session_when_every_dependency_answers(
    skyhaul: Skyhaul,
) -> None:
    response = wait_for_checks(skyhaul.sessions.health(), ALL_UP)

    assert response.status_code == HTTPStatus.OK
    assert response.data.status == "ready"


@dataclass
class Dependencies:
    """What the app depends on, which the test stops one by one, and the app on them."""

    sessions: ApiSessions
    postgres: PostgresContainer
    redis: RedisContainer
    rabbit: RabbitMqContainer


@pytest.fixture
def dependencies(
    sessions_on: Callable[[Config], AbstractContextManager[ApiSessions]],
) -> Iterator[Dependencies]:
    redis_password, amqp_password = secrets.token_hex(16), secrets.token_hex(16)
    postgres = PostgresContainer(POSTGRES_IMAGE, password=secrets.token_hex(16), driver="psycopg")
    redis = RedisContainer(REDIS_IMAGE, password=redis_password)
    rabbit = RabbitMqContainer(RABBITMQ_IMAGE, username=AMQP_USER, password=amqp_password)
    with postgres, redis, rabbit:
        redis_host = redis.get_container_host_ip()
        redis_port = redis.get_exposed_port(6379)
        config = Config(
            database_url=postgres.get_connection_url(),
            redis_url=f"redis://:{redis_password}@{redis_host}:{redis_port}/0",
            jwt_secret=secrets.token_hex(32),
            rabbitmq_host=rabbit.get_container_host_ip(),
            rabbitmq_port=int(rabbit.get_exposed_port(5672)),
            rabbitmq_user=AMQP_USER,
            rabbitmq_password=amqp_password,
        )
        with sessions_on(config) as sessions:
            yield Dependencies(sessions, postgres, redis, rabbit)


def assert_not_ready(sessions: ApiSessions, checks: ReadinessChecks) -> None:
    """503 with ``not_ready``, what an orchestrator reads, and the checks that failed."""
    response = sessions.health().readiness()
    assert response.status_code == HTTPStatus.SERVICE_UNAVAILABLE
    assert response.data.status == "not_ready"
    assert response.data.checks == checks


@pytest.mark.timeout(180)
def test_readiness_is_503_naming_each_dependency_that_stops_answering(
    dependencies: Dependencies,
) -> None:
    """Without Redis, sign-in fails closed too: the limiter cannot count, so it refuses rather
    than let the attempt through, and says so without quoting the password."""
    sessions = dependencies.sessions
    wait_for_checks(sessions.health(), ALL_UP)

    # The broker goes away: the publisher's connection drops and the API is unready.
    dependencies.rabbit.get_wrapped_container().stop()
    wait_for_checks(sessions.health(), ReadinessChecks(db=True, redis=True, publisher=False))
    assert_not_ready(sessions, ReadinessChecks(db=True, redis=True, publisher=False))

    dependencies.redis.get_wrapped_container().stop()
    assert_not_ready(sessions, ReadinessChecks(db=True, redis=False, publisher=False))
    password = secrets.token_urlsafe(12)
    login = sessions.anonymous().auth.login("a@example.com", Secret(password))
    assert login.status_code == HTTPStatus.SERVICE_UNAVAILABLE
    assert login.error == "rate_limit_unavailable"
    assert password not in str(login)

    dependencies.postgres.get_wrapped_container().stop()
    assert_not_ready(sessions, ReadinessChecks(db=False, redis=False, publisher=False))
