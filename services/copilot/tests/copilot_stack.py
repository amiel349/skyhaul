"""Redis for the copilot's integration and API-layer tests, as Compose runs it: the ACL written
by ``deploy/redis/start.sh``, so copilot connects as its own ``copilot`` user and is refused
the fleet's keys. One container for the session; tests isolate by unique users."""

from __future__ import annotations

import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import redis
from testcontainers.community.redis import RedisContainer

SCRIPT = Path(__file__).resolve().parents[3] / "deploy/redis/start.sh"
IMAGE = "redis:7.4-alpine"


@dataclass(frozen=True)
class CopilotRedis:
    host: str
    port: int
    password: str = field(repr=False)
    """The ``copilot`` user's password."""
    admin_password: str = field(repr=False, default="")
    """The ``default`` user's, for a test that clears what earlier tests left."""

    def client(self) -> redis.Redis:
        """A client as the ``copilot`` user, as the service connects."""
        return redis.Redis(
            host=self.host, port=self.port, username="copilot", password=self.password
        )

    def flush(self) -> None:
        """Remove every key, as the ``default`` user: budgets, proposals and memory of earlier
        tests (the global model budget is shared by every visitor)."""
        with redis.Redis(host=self.host, port=self.port, password=self.admin_password) as admin:
            admin.flushall()


@contextmanager
def copilot_redis() -> Iterator[CopilotRedis]:
    admin, password = secrets.token_hex(32), secrets.token_hex(32)
    server = RedisContainer(IMAGE, password=admin)
    server.with_env("REDISCLI_AUTH", admin).with_env("COPILOT_REDIS_PASSWORD", password)
    server.with_volume_mapping(SCRIPT, "/start.sh", mode="ro").with_kwargs(user="redis")
    server.with_command(["sh", "/start.sh"])
    with server:
        yield CopilotRedis(
            server.get_container_host_ip(), int(server.get_exposed_port(6379)), password, admin
        )
