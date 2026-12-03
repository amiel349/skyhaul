"""Exercise the deployed Redis ACL using the same startup script as Compose."""

import secrets
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from uuid import UUID, uuid4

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


@dataclass
class Clock:
    now: datetime = field(default_factory=lambda: datetime.now(UTC))

    def read(self) -> datetime:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


def test_visitor_budget_is_atomic_across_workers(
    copilot_cache: redis.Redis, pool: ThreadPoolExecutor
) -> None:
    owner = uuid4()
    budgets = [ChatBudgets(copilot_cache) for _ in range(12)]

    results = list(pool.map(lambda budget: budget.visitor(owner), budgets))

    assert results.count(0) == 5
    assert all(0 <= retry <= 60 for retry in results)


def test_per_minute_limit_does_not_reset_at_wall_clock_minute(
    copilot_cache: redis.Redis, clock: Clock
) -> None:
    owner = uuid4()
    clock.now = clock.now.replace(second=59, microsecond=0)
    budget = ChatBudgets(copilot_cache, clock=clock.read)
    for _ in range(5):
        assert budget.visitor(owner) == 0
    clock.now += timedelta(seconds=2)

    assert budget.visitor(owner) == 58


def test_global_budget_is_shared_by_two_workers(copilot_cache: redis.Redis, clock: Clock) -> None:
    first_worker = ChatBudgets(copilot_cache, clock=clock.read, gemini_limits=(1, 10))
    second_worker = ChatBudgets(copilot_cache, clock=clock.read, gemini_limits=(1, 10))
    assert first_worker.gemini()

    assert not second_worker.gemini()


@pytest.fixture
def spent_daily_budget(copilot_cache: redis.Redis, clock: Clock) -> tuple[ChatBudgets, UUID]:
    owner, budget = uuid4(), ChatBudgets(copilot_cache, clock=clock.read)
    tomorrow = clock.now.astimezone(PACIFIC).date() + timedelta(days=1)
    clock.now = datetime.combine(tomorrow, time(23, 52), PACIFIC)
    for _ in range(6):
        for _ in range(5):
            assert budget.visitor(owner) == 0
        clock.now += timedelta(minutes=1)
    return budget, owner


def test_daily_budget_returns_seconds_to_pacific_midnight(
    spent_daily_budget: tuple[ChatBudgets, UUID],
) -> None:
    budget, owner = spent_daily_budget

    assert budget.visitor(owner) == 120


def test_daily_budget_resets_at_pacific_midnight(
    spent_daily_budget: tuple[ChatBudgets, UUID], clock: Clock
) -> None:
    budget, owner = spent_daily_budget
    clock.now += timedelta(minutes=2)

    assert budget.visitor(owner) == 0
