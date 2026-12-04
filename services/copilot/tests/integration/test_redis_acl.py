"""Exercise the deployed Redis ACL using the same startup script as Compose."""

import secrets
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
import redis
from skyhaul_copilot.budgets import PACIFIC, ChatBudgets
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


@pytest.fixture
def pool() -> Iterator[ThreadPoolExecutor]:
    with ThreadPoolExecutor(max_workers=12) as executor:
        yield executor


def test_visitor_budget_is_atomic_across_workers(
    copilot_cache: redis.Redis, pool: ThreadPoolExecutor
) -> None:
    owner = uuid4()
    budgets = [ChatBudgets(copilot_cache) for _ in range(12)]

    results = list(pool.map(lambda budget: budget.visitor(owner), budgets))

    assert results.count(0) == 5
    assert all(0 <= retry <= 60 for retry in results)


def test_minute_window_uses_redis_time(copilot_cache: redis.Redis) -> None:
    owner = uuid4()
    seconds, micros = copilot_cache.time()
    current = seconds * 1000 + micros // 1000
    # Five requests thirty seconds ago. Use the server timestamp so the test works
    # regardless of host time and never sleeps until a boundary.
    copilot_cache.zadd(
        f"copilot:budget:visitor:{owner}:minute",
        {str(index): current - 30_000 for index in range(5)},
    )

    assert 0 < ChatBudgets(copilot_cache).visitor(owner) <= 30


def test_global_budget_is_shared_by_two_workers(copilot_cache: redis.Redis) -> None:
    first_worker = ChatBudgets(copilot_cache, gemini_limits=(1, 10))
    second_worker = ChatBudgets(copilot_cache, gemini_limits=(1, 10))
    assert first_worker.gemini()

    assert not second_worker.gemini()


def test_daily_budget_returns_seconds_to_pacific_midnight(copilot_cache: redis.Redis) -> None:
    owner = uuid4()
    seconds, _ = copilot_cache.time()
    day = datetime.fromtimestamp(seconds, PACIFIC).date()
    tomorrow = datetime.combine(day + timedelta(days=1), time.min, PACIFIC)
    copilot_cache.set(f"copilot:budget:visitor:{owner}:day:{day}", 30)
    expected = int(tomorrow.timestamp()) - seconds

    assert expected - 1 <= ChatBudgets(copilot_cache).visitor(owner) <= expected


def test_spent_previous_pacific_day_does_not_block_today(copilot_cache: redis.Redis) -> None:
    owner = uuid4()
    seconds, _ = copilot_cache.time()
    previous = datetime.fromtimestamp(seconds, PACIFIC).date() - timedelta(days=1)
    copilot_cache.set(f"copilot:budget:visitor:{owner}:day:{previous}", 30)

    assert ChatBudgets(copilot_cache).visitor(owner) == 0
