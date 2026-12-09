"""Exercise the deployed Redis ACL using the same startup script as Compose."""

import secrets
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import redis
from skyhaul_contracts.eta import Point
from skyhaul_copilot.access import ChatError, Owner
from skyhaul_copilot.budgets import PACIFIC, ChatBudgets
from skyhaul_copilot.memory import Conversations, Turn
from skyhaul_copilot.proposals import Proposals
from skyhaul_copilot.steps import Step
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


@pytest.fixture
def scoped_proposal(copilot_cache: redis.Redis) -> tuple[Proposals, Owner, UUID]:
    owner = Owner(uuid4(), "sbaaaaaaaaaa", ("sbaaaaaaaaaa-d001",))
    store = Proposals(copilot_cache)
    proposal = store.create(
        owner,
        [{"type": "land", "drone_id": owner.drone_ids[0]}],
        (Step("land", owner.drone_ids[0], "Land sandbox drone 1 in place."),),
    )
    return store, owner, UUID(proposal["proposal_id"])


@pytest.fixture
def expire_proposal(
    copilot_cache: redis.Redis, scoped_proposal: tuple[Proposals, Owner, UUID]
) -> None:
    _, owner, proposal_id = scoped_proposal
    copilot_cache.expire(f"copilot:proposal:{owner.user_id}:{owner.namespace}:{proposal_id}", 0)


def test_proposal_expires_after_sixty_seconds(
    copilot_cache: redis.Redis, scoped_proposal: tuple[Proposals, Owner, UUID]
) -> None:
    _, owner, proposal_id = scoped_proposal

    ttl = copilot_cache.ttl(f"copilot:proposal:{owner.user_id}:{owner.namespace}:{proposal_id}")
    assert 57 <= ttl <= 60


def test_expired_proposal_returns_404(
    scoped_proposal: tuple[Proposals, Owner, UUID], expire_proposal: None
) -> None:
    store, owner, proposal_id = scoped_proposal

    with pytest.raises(ChatError) as error:
        store.take(owner, proposal_id)

    assert error.value.status == 404


def _consume(store: Proposals, owner: Owner, proposal_id: UUID) -> int:
    try:
        store.take(owner, proposal_id)
    except ChatError as exc:
        return exc.status
    return 200


def test_only_one_worker_can_consume_a_proposal(
    scoped_proposal: tuple[Proposals, Owner, UUID], pool: ThreadPoolExecutor
) -> None:
    store, owner, proposal_id = scoped_proposal
    consumers = [pool.submit(_consume, store, owner, proposal_id) for _ in range(12)]

    assert sorted(consumer.result() for consumer in consumers) == [200, *([404] * 11)]


def test_a_new_sandbox_cannot_consume_an_old_proposal(
    scoped_proposal: tuple[Proposals, Owner, UUID],
) -> None:
    store, owner, proposal_id = scoped_proposal
    restarted = Owner(owner.user_id, "sbbbbbbbbbbb", ("sbbbbbbbbbbb-d001",))

    with pytest.raises(ChatError) as exc:
        store.take(restarted, proposal_id)

    assert exc.value.status == 404


def test_a_proposal_keeps_its_clicked_point_until_confirm(copilot_cache: redis.Redis) -> None:
    owner = Owner(uuid4(), "sbaaaaaaaaaa", ("sbaaaaaaaaaa-d001",))
    store = Proposals(copilot_cache)
    pin = Point(32.0812, 34.8034)
    land = (Step("land", owner.drone_ids[0], "Land sandbox drone 1 in place."),)
    proposal = store.create(owner, [{"type": "land", "drone_id": owner.drone_ids[0]}], land, pin)

    assert store.take(owner, UUID(proposal["proposal_id"])).map_pin == pin


@pytest.fixture
def owner() -> Owner:
    return Owner(uuid4(), "sbaaaaaaaaaa", ("sbaaaaaaaaaa-d001",))


def test_memory_keeps_the_last_six_turns_with_a_ttl(
    copilot_cache: redis.Redis, owner: Owner
) -> None:
    memory = Conversations(copilot_cache)
    for index in range(8):
        memory.remember(owner, Turn(f"message {index}", "reply"))

    assert [turn.user for turn in memory.history(owner)] == [f"message {i}" for i in range(2, 8)]
    assert 895 <= copilot_cache.ttl(f"copilot:conv:{owner.user_id}:{owner.namespace}") <= 900


def test_parallel_tabs_leave_six_turns_and_a_ttl(
    copilot_cache: redis.Redis, owner: Owner, pool: ThreadPoolExecutor
) -> None:
    memories = [Conversations(copilot_cache) for _ in range(12)]

    list(pool.map(lambda memory: memory.remember(owner, Turn("tab", "reply")), memories))

    key = f"copilot:conv:{owner.user_id}:{owner.namespace}"
    assert (len(memories[0].history(owner)), copilot_cache.ttl(key) > 0) == (6, True)


def test_memory_is_private_to_the_user_and_the_sandbox(
    copilot_cache: redis.Redis, owner: Owner
) -> None:
    memory = Conversations(copilot_cache)
    memory.remember(owner, Turn("mine", "reply"))
    other_user = Owner(uuid4(), owner.namespace, owner.drone_ids)
    restarted = Owner(owner.user_id, "sbbbbbbbbbbb", ("sbbbbbbbbbbb-d001",))

    assert (memory.history(other_user), memory.history(restarted)) == ((), ())


def test_new_chat_clears_the_turns_and_can_repeat(copilot_cache: redis.Redis, owner: Owner) -> None:
    memory = Conversations(copilot_cache)
    memory.remember(owner, Turn("mine", "reply"))

    memory.clear(owner)
    memory.clear(owner)

    assert memory.history(owner) == ()
