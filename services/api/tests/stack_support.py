"""The real Postgres, Redis and RabbitMQ of the API's integration and API-layer tests: the
stack's roles from deploy/postgres/initdb.d, migrated to head as ``skyhaul_owner``, and the
broker topology declared as broker-init does. One stack for the session. Tests write their
fixtures as the owner (``database_url``)."""

from __future__ import annotations

import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

import pika
from alembic import command
from pg_support import roles_postgres
from skyhaul_api.config import Config
from skyhaul_contracts.topology import declare_ingestor_queue, declare_topology
from skyhaul_fleet_core.migrate import alembic_config
from testcontainers.community.rabbitmq import RabbitMqContainer
from testcontainers.community.redis import RedisContainer

REDIS_IMAGE = "redis:7.4-alpine"
RABBITMQ_IMAGE = "rabbitmq:3.13-management-alpine"
AMQP_USER = "skyhaul-test"
# Generated per run: test credentials are never literals.
PASSWORD = secrets.token_urlsafe(18)


@dataclass(frozen=True)
class Stack:
    database_url: str = field(repr=False)  # skyhaul_owner: test fixtures and assertions
    api_database_url: str = field(repr=False)  # skyhaul_api: the app under test
    ingestor_database_url: str = field(repr=False)  # skyhaul_ingestor: the ingestor thread
    redis_url: str = field(repr=False)
    amqp_host: str
    amqp_port: int
    amqp_password: str = field(repr=False)
    rabbit: RabbitMqContainer = field(repr=False)

    def amqp(self, vhost: str = "/") -> pika.ConnectionParameters:
        return pika.ConnectionParameters(
            host=self.amqp_host,
            port=self.amqp_port,
            virtual_host=vhost,
            credentials=pika.PlainCredentials(AMQP_USER, self.amqp_password),
        )

    def config(self, **changes: object) -> Config:
        settings: dict[str, object] = {
            "database_url": self.api_database_url,
            "redis_url": self.redis_url,
            "jwt_secret": secrets.token_hex(32),
            "rabbitmq_host": self.amqp_host,
            "rabbitmq_port": self.amqp_port,
            "rabbitmq_user": AMQP_USER,
            "rabbitmq_password": self.amqp_password,
        }
        return Config(**(settings | changes))  # type: ignore[arg-type]


@contextmanager
def running_stack() -> Iterator[Stack]:
    """Starts the three containers, migrates, declares the topology; stops them at exit."""
    redis_password, amqp_password = secrets.token_hex(16), secrets.token_urlsafe(24)
    pg = roles_postgres()
    redis_container = RedisContainer(REDIS_IMAGE, password=redis_password)
    rabbit = RabbitMqContainer(RABBITMQ_IMAGE, username=AMQP_USER, password=amqp_password)
    with pg.container, redis_container, rabbit:
        url = pg.url("skyhaul_owner")
        command.upgrade(alembic_config(url), "head")
        host = redis_container.get_container_host_ip()
        port = redis_container.get_exposed_port(6379)
        stack = Stack(
            url,
            pg.url("skyhaul_api"),
            pg.url("skyhaul_ingestor"),
            f"redis://:{redis_password}@{host}:{port}/0",
            rabbit.get_container_host_ip(),
            int(rabbit.get_exposed_port(5672)),
            amqp_password,
            rabbit,
        )
        connection = pika.BlockingConnection(stack.amqp())
        declare_topology(connection.channel())  # what broker-init does in the stack
        declare_ingestor_queue(connection.channel())
        connection.close()
        yield stack
