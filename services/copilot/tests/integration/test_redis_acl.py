"""Exercise the deployed Redis ACL using the same startup script as Compose."""

import secrets
from collections.abc import Iterator
from pathlib import Path

import pytest
import redis
from testcontainers.community.redis import RedisContainer

pytestmark = pytest.mark.integration
SCRIPT = Path(__file__).resolve().parents[4] / "deploy/redis/start.sh"


@pytest.fixture(scope="module")
def copilot_cache() -> Iterator[redis.Redis]:
    admin, password = secrets.token_hex(32), secrets.token_hex(32)
    server = RedisContainer("redis:7.4-alpine", password=admin)
    server.with_env("REDISCLI_AUTH", admin).with_env("COPILOT_REDIS_PASSWORD", password)
    server.with_volume_mapping(SCRIPT, "/start.sh", mode="ro").with_kwargs(user="redis")
    server.with_command(["sh", "/start.sh"])
    with (
        server,
        redis.Redis(
            host=server.get_container_host_ip(),
            port=server.get_exposed_port(6379),
            username="copilot",
            password=password,
        ) as client,
    ):
        yield client


def test_copilot_can_store_its_own_key(copilot_cache: redis.Redis) -> None:
    assert copilot_cache.set("copilot:probe", "ready", ex=60)


@pytest.mark.parametrize("command", ["GET", "SET"])
def test_fleet_keys_are_outside_copilot_acl(copilot_cache: redis.Redis, command: str) -> None:
    args = ["value"] if command == "SET" else []
    with pytest.raises(redis.exceptions.NoPermissionError):
        copilot_cache.execute_command(command, "drone:sim-d001", *args)


def test_copilot_cannot_list_other_users(copilot_cache: redis.Redis) -> None:
    with pytest.raises(redis.exceptions.NoPermissionError):
        copilot_cache.acl_users()
