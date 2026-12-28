"""The sandbox reaper against real Postgres and Redis with a fake simulator (#85, ADR 0019,
m3b-sandboxes section 5): its sweeps, the visitors it prunes, the clock it judges silence on,
two reapers on one database (one acts), the feedback older than 90 days it purges (issue
230) and the audit ips older than 90 days it clears (migration 0014). The reaper is a
background job no request reaches, so it is called here as a function (``run_once``); every
rule a request shows is in the API layer (``tests/api/sandboxes/``, ``tests/api/feedback/``),
and the pure parts are in ``test_sandbox_units.py``.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
import redis
from skyhaul_api.clock import app_clock
from skyhaul_api.database import SESSIONS_KEY
from skyhaul_api.sandbox import area as geo
from skyhaul_api.sandbox.control import FAULT_BODIES, FaultAction
from skyhaul_api.sandbox.reaper import Reaper
from skyhaul_contracts.message import format_ts
from skyhaul_fleet_core.clock import FakeClock
from skyhaul_fleet_core.keys import (
    drone_state_key,
    namespace_drone_state_pattern,
    sandbox_limit_pattern,
    stopped_namespace_key,
)
from skyhaul_fleet_core.models import (
    AuditEntry,
    Feedback,
    RefreshToken,
    Role,
    Sandbox,
    SandboxState,
    User,
)
from sqlalchemy import select, update
from sqlalchemy.orm import Session
from stack_support import Stack

from .conftest import Sandboxes

pytestmark = pytest.mark.integration

S = SandboxState


def row(session: Session, namespace: str) -> Sandbox:
    session.expire_all()
    return session.scalars(select(Sandbox).where(Sandbox.namespace == namespace)).one()


def exists(session: Session, model: type[User] | type[Sandbox], row_id: uuid.UUID) -> bool:
    return session.scalar(select(model.id).where(model.id == row_id)) is not None


def add_sandbox(
    session: Session,
    user: User,
    state: SandboxState,
    drone_count: int = 1,
    *,
    age: timedelta = timedelta(0),
) -> Sandbox:
    """A sandbox row as the manager leaves it, ``age`` old (activity and state change)."""
    when = datetime.now(UTC) - age
    sandbox = Sandbox(
        user_id=user.id,
        namespace=geo.new_namespace(),
        state=state,
        drone_count=drone_count,
        options={"positions": [], "patrols": False},
        last_activity_at=when,
        state_changed_at=when,
    )
    session.add(sandbox)
    session.commit()
    return sandbox


@pytest.fixture
def visitor_session(
    make_user: Callable[[Role], User], db_session: Session
) -> Callable[[bool], User]:
    """A visitor whose session family is live, or has ended (then only a live sandbox, or
    fleet rows pointing at them, keep them from being pruned)."""

    def make(live: bool) -> User:
        user = make_user(Role.VISITOR)
        issued = datetime.now(UTC) - (timedelta(minutes=1) if live else timedelta(hours=3))
        db_session.add(
            RefreshToken(
                user_id=user.id,
                family_id=uuid.uuid4(),
                token_hash=uuid.uuid4().bytes,
                csrf_hash=b"x",
                issued_at=issued,
                expires_at=issued + timedelta(hours=2),
            )
        )
        db_session.commit()
        return user

    return make


def test_one_reaper_pass_runs_all_four_sweeps_then_prunes_finished_visitors(
    sandboxes: Sandboxes,
    db_session: Session,
    visitor_session: Callable[[bool], User],
    stack: Stack,
) -> None:
    def sandbox(state: SandboxState, age: timedelta) -> Sandbox:
        return add_sandbox(db_session, visitor_session(True), state, age=age)

    idle = sandbox(S.RUNNING, timedelta(minutes=11))
    stuck = sandbox(S.STARTING, timedelta(minutes=3))
    lost = sandbox(S.RUNNING, timedelta(minutes=2))
    ended = sandbox(S.STOPPED, timedelta(minutes=1))
    fresh = sandbox(S.RUNNING, timedelta(minutes=2))
    old_beat = json.dumps(format_ts(datetime.now(UTC) - timedelta(seconds=90)))
    client = redis.Redis.from_url(stack.redis_url)
    client.hset(drone_state_key(f"{lost.namespace}-d001"), "last_heartbeat_at", old_beat)
    client.close()
    sandboxes.control.heartbeat(f"{fresh.namespace}-d001")
    gone = visitor_session(False).id  # session over, no sandbox: pruned
    kept_user = visitor_session(False)
    kept = kept_user.id
    kept_sandbox = add_sandbox(db_session, kept_user, S.STOPPING).id  # session over, sandbox live

    assert sandboxes.reaper.run_once() is True

    def outcome(of: Sandbox) -> tuple[SandboxState, str | None]:
        current = row(db_session, of.namespace)
        return current.state, current.error

    assert outcome(idle) == (S.STOPPED, "idle_expired")
    assert outcome(stuck) == (S.FAILED, "operation_timeout")
    assert outcome(lost) == (S.STOPPED, "simulator_lost")
    assert outcome(ended) == (S.STOPPED, None)
    assert outcome(fresh) == (S.RUNNING, None)
    # Every stop reset its namespace, and the recently ended run was reset again.
    resets = set(sandboxes.control.resets)
    assert {idle.namespace, stuck.namespace, lost.namespace, ended.namespace} <= resets
    assert fresh.namespace not in resets
    db_session.expire_all()
    assert not exists(db_session, User, gone)
    assert exists(db_session, User, kept)

    # Once that sandbox is terminal the next pass prunes its visitor; the row goes with them.
    db_session.execute(update(Sandbox).where(Sandbox.id == kept_sandbox).values(state=S.FAILED))
    db_session.commit()
    assert sandboxes.reaper.run_once() is True
    db_session.expire_all()
    assert not exists(db_session, User, kept)
    assert not exists(db_session, Sandbox, kept_sandbox)


def test_a_one_drone_sandbox_under_the_visitors_link_loss_is_not_stopped_by_the_reaper(
    sandboxes: Sandboxes, make_user: Callable[[Role], User], db_session: Session, stack: Stack
) -> None:
    """#86: LINK_LOSS_30S silences the only drone for 30 s, plus up to one heartbeat period
    and the ingest delay. The reaper's simulator_lost rule must not take that for a lost
    simulator."""
    sandbox = add_sandbox(db_session, make_user(Role.VISITOR), S.RUNNING, age=timedelta(minutes=2))
    link_loss_s = FAULT_BODIES[FaultAction.LINK_LOSS_30S]["duration_s"]
    assert isinstance(link_loss_s, int)
    silent_since = datetime.now(UTC) - timedelta(seconds=link_loss_s + 5)
    client = redis.Redis.from_url(stack.redis_url)
    client.hset(
        drone_state_key(f"{sandbox.namespace}-d001"),
        "last_heartbeat_at",
        json.dumps(format_ts(silent_since)),
    )
    client.close()

    assert sandboxes.reaper.run_once() is True
    current = row(db_session, sandbox.namespace)
    assert (current.state, current.error) == (S.RUNNING, None)
    assert sandbox.namespace not in sandboxes.control.resets


def test_the_reaper_judges_silence_on_the_apps_clock(
    sandboxes: Sandboxes,
    visitor_session: Callable[[bool], User],
    db_session: Session,
    stack: Stack,
) -> None:
    """A heartbeat is lost after 60 s of the clock the reaper was given: the test moves that
    clock, and the heartbeat stays where it was."""
    clock = FakeClock(wall_start=datetime.now(UTC))
    reaper = Reaper(
        sandboxes.manager,
        sandboxes.app.extensions["skyhaul.engine"],
        sandboxes.app.extensions[SESSIONS_KEY],
        sandboxes.app.extensions["skyhaul.redis"],
        every_s=3600,
        clock=clock,
    )
    sandbox = add_sandbox(db_session, visitor_session(True), S.RUNNING, age=timedelta(minutes=2))
    client = redis.Redis.from_url(stack.redis_url)
    client.hset(
        drone_state_key(f"{sandbox.namespace}-d001"),
        "last_heartbeat_at",
        json.dumps(format_ts(clock.utcnow())),
    )
    client.close()

    assert reaper.run_once() is True
    assert row(db_session, sandbox.namespace).state is S.RUNNING

    clock.advance(59)
    assert reaper.run_once() is True
    assert row(db_session, sandbox.namespace).state is S.RUNNING

    clock.advance(2)
    assert reaper.run_once() is True
    current = row(db_session, sandbox.namespace)
    assert (current.state, current.error) == (S.STOPPED, "simulator_lost")


def test_an_admins_idle_sandbox_is_expired_like_a_visitors_and_its_counters_go_too(
    sandboxes: Sandboxes, make_user: Callable[[Role], User], db_session: Session, stack: Stack
) -> None:
    """#111: idle expiry is the same for an admin's sandbox, and the reaper's stop deletes the
    sandbox's limiter keys as the owner's stop does. Their activity keeping it alive is the
    API layer's."""
    sandbox = add_sandbox(db_session, make_user(Role.ADMIN), S.RUNNING, age=timedelta(minutes=11))
    client = redis.Redis.from_url(stack.redis_url)
    pattern = sandbox_limit_pattern(sandbox.namespace)
    # The fault bucket as the limiter keeps it, under its own prefix.
    client.set(f"skyhaul:ratelimit/rl:sbx:{sandbox.namespace}:faults/1/minute", 1)
    assert list(client.scan_iter(match=pattern))

    assert sandboxes.reaper.run_once() is True

    stopped = row(db_session, sandbox.namespace)
    assert (stopped.state, stopped.error) == (S.STOPPED, "idle_expired")
    assert sandbox.namespace in sandboxes.control.resets
    assert not list(client.scan_iter(match=pattern))
    client.close()


def test_a_stop_marks_the_namespace_before_it_looks_for_the_drone_state(
    sandboxes: Sandboxes, make_user: Callable[[Role], User], db_session: Session, stack: Stack
) -> None:
    """#149: the ingestor writes no state of a marked namespace. State it wrote between the
    delete and a later mark would stay."""
    sandbox = add_sandbox(db_session, make_user(Role.ADMIN), S.RUNNING, age=timedelta(minutes=11))
    mark = stopped_namespace_key(sandbox.namespace)
    state = namespace_drone_state_pattern(sandbox.namespace)
    fence = f"fence:{sandbox.namespace}"
    client = redis.Redis.from_url(stack.redis_url, decode_responses=True)

    with client.monitor() as monitor:
        assert sandboxes.reaper.run_once() is True
        client.exists(fence)
        commands: list[str] = []
        while not commands or fence not in commands[-1]:
            commands.append(monitor.next_command()["command"])

    marked = next(i for i, command in enumerate(commands) if command.startswith(f"SET {mark} "))
    looked = next(i for i, command in enumerate(commands) if f"MATCH {state} " in command)
    assert marked < looked
    assert client.ttl(mark) > 0
    client.close()


def test_the_reaper_never_prunes_an_admin_whose_session_and_sandbox_have_ended(
    sandboxes: Sandboxes,
    make_user: Callable[[Role], User],
    visitor_session: Callable[[bool], User],
    db_session: Session,
) -> None:
    """#111: pruning is for visitors only, whatever an admin's sessions and sandboxes are."""
    admin = make_user(Role.ADMIN)
    issued = datetime.now(UTC) - timedelta(days=30)
    db_session.add(
        RefreshToken(
            user_id=admin.id,
            family_id=uuid.uuid4(),
            token_hash=uuid.uuid4().bytes,
            csrf_hash=b"x",
            issued_at=issued,
            expires_at=issued + timedelta(days=7),
        )
    )
    db_session.commit()
    add_sandbox(db_session, admin, S.STOPPED, age=timedelta(hours=1))
    visitor = visitor_session(False).id  # a visitor in the same state is pruned

    assert sandboxes.reaper.run_once() is True
    db_session.expire_all()
    assert exists(db_session, User, admin.id)
    assert not exists(db_session, User, visitor)


def test_two_reapers_one_acts(
    sandboxes: Sandboxes,
    make_user: Callable[[Role], User],
    db_session: Session,
) -> None:
    """Two API processes: each has a reaper on the same database."""
    when = datetime.now(UTC) - timedelta(minutes=20)
    visitor = make_user(Role.VISITOR)
    # A live session family, so the pass does not prune the visitor (and its row) at the end.
    db_session.add(
        RefreshToken(
            user_id=visitor.id,
            family_id=uuid.uuid4(),
            token_hash=uuid.uuid4().bytes,
            csrf_hash=b"x",
            issued_at=datetime.now(UTC),
            expires_at=datetime.now(UTC) + timedelta(hours=2),
        )
    )
    idle = Sandbox(
        user_id=visitor.id,
        namespace=geo.new_namespace(),
        state=S.RUNNING,
        drone_count=1,
        options={"positions": [], "patrols": False},
        last_activity_at=when,
        state_changed_at=when,
    )
    db_session.add(idle)
    db_session.commit()
    other = Reaper(
        sandboxes.manager,
        sandboxes.app.extensions["skyhaul.engine"],
        sandboxes.app.extensions[SESSIONS_KEY],
        sandboxes.app.extensions["skyhaul.redis"],
        every_s=3600,
        clock=app_clock(sandboxes.app),
    )
    sandboxes.control.hold_resets()  # the first reaper waits inside its reset, lock held

    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(sandboxes.reaper.run_once)
        sandboxes.control.wait_held()
        assert other.run_once() is False  # the lock is taken: it does nothing
        assert sandboxes.control.resets == [idle.namespace]
        sandboxes.control.release()
        assert first.result(timeout=20) is True

    db_session.expire_all()
    assert db_session.get_one(Sandbox, idle.id).state is S.STOPPED
    assert sandboxes.control.resets.count(idle.namespace) == 2  # the stop, then its repeat


def test_a_reaper_pass_deletes_feedback_older_than_ninety_days(
    sandboxes: Sandboxes, db_session: Session
) -> None:
    """Issue 230: feedback is kept 90 days."""
    now = datetime.now(UTC)
    old, recent = (f"feedback-{uuid.uuid4().hex[:12]}" for _ in range(2))
    db_session.add_all(
        [
            Feedback(message=old, role="visitor", created_at=now - timedelta(days=91)),
            Feedback(message=recent, role="visitor", created_at=now - timedelta(days=89)),
        ]
    )
    db_session.commit()

    assert sandboxes.reaper.run_once() is True

    db_session.expire_all()
    kept = db_session.scalars(select(Feedback.message).where(Feedback.message.in_([old, recent])))
    assert list(kept) == [recent]


def test_a_reaper_pass_clears_the_ip_of_audit_entries_older_than_ninety_days(
    sandboxes: Sandboxes, db_session: Session
) -> None:
    """The audit log keeps a client ip for 90 days, like feedback (migration 0014)."""
    now = datetime.now(UTC)
    marker = f"test.ip-{uuid.uuid4().hex[:12]}"
    db_session.add_all(
        AuditEntry(action=marker, outcome="success", ip="203.0.113.7", ts=now - timedelta(days=age))
        for age in (91, 89)
    )
    db_session.commit()

    assert sandboxes.reaper.run_once() is True

    db_session.expire_all()
    ips = db_session.execute(
        select(AuditEntry.ts, AuditEntry.ip).where(AuditEntry.action == marker)
    )
    assert [ip and str(ip) for _, ip in sorted(ips)] == [None, "203.0.113.7"]
