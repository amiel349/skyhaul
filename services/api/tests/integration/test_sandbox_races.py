"""The three sandbox races of m3b-sandboxes section 5, on real Postgres (Testcontainers) with
a fake simulator: concurrent starts by one user, a stop during a start, and two reapers.

They coordinate through barriers, events and the fake's held calls, never by sleeping.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from api_support.skyhaul_client import Actor
from flask import Flask
from skyhaul_api.clock import app_clock
from skyhaul_api.database import SESSIONS_KEY
from skyhaul_api.sandbox import area as geo
from skyhaul_api.sandbox.reaper import Reaper
from skyhaul_fleet_core.models import Drone, RefreshToken, Role, Sandbox, SandboxState, User
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .conftest import Sandboxes

pytestmark = pytest.mark.integration

S = SandboxState


def test_concurrent_starts_by_one_user_give_one_202_and_one_409(
    sandboxes: Sandboxes, make_actor: Callable[[Role], Actor], db_session: Session
) -> None:
    visitor = make_actor(Role.VISITOR)
    clients = [visitor.client.independent() for _ in range(2)]
    barrier = threading.Barrier(2)

    def start(index: int) -> int:
        barrier.wait()
        return clients[index].sandbox.start({"drone_count": 1}).status_code

    # The winner stays STARTING until both answered, so the loser can never see a RUNNING
    # sandbox (which would be a New simulation, not a race).
    sandboxes.control.hold_spawn(1)
    with ThreadPoolExecutor(2) as pool:
        statuses = sorted(pool.map(start, range(2)))
    sandboxes.control.release()
    sandboxes.settle()

    assert statuses == [202, 409]
    rows = db_session.scalars(select(Sandbox).where(Sandbox.user_id == visitor.user.id)).all()
    assert [r.state for r in rows] == [S.RUNNING]
    assert len(sandboxes.control.spawns) == 1


def test_a_stop_during_a_start_wins_and_leaves_nothing_in_the_simulator(
    sandboxes: Sandboxes, make_actor: Callable[[Role], Actor], db_session: Session
) -> None:
    visitor = make_actor(Role.VISITOR)
    sandboxes.control.hold_spawn(2)  # the second drone's spawn is in flight
    namespace = visitor.client.sandbox.start({"drone_count": 3}).get_json()["namespace"]
    sandboxes.control.wait_held()

    stopping = visitor.client.sandbox.stop()
    assert stopping.status_code == 202
    assert stopping.get_json()["state"] == "STOPPING"
    # Let the stop reset the namespace first, then let the late spawn land after it.
    sandboxes.control.wait_for(lambda fake: namespace in fake.resets)
    sandboxes.control.release()
    sandboxes.settle()

    db_session.expire_all()
    stopped = db_session.scalars(select(Sandbox).where(Sandbox.namespace == namespace)).one()
    assert (stopped.state, stopped.error) == (S.STOPPED, None)
    # The starter saw it lost, spawned nothing more and reset after its late spawn.
    assert [ns for ns, _ in sandboxes.control.spawns] == [namespace, namespace]
    assert sandboxes.control.drones.get(namespace) is None
    drones = select(func.count()).select_from(Drone).where(Drone.namespace == namespace)
    assert db_session.scalar(drones) == 0


def test_two_reapers_one_acts(
    sandboxes: Sandboxes,
    api_app: Flask,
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
        api_app.extensions["skyhaul.engine"],
        api_app.extensions[SESSIONS_KEY],
        api_app.extensions["skyhaul.redis"],
        every_s=3600,
        clock=app_clock(api_app),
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
