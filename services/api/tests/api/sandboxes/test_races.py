"""Two sandbox races over HTTP (m3b-sandboxes section 5): concurrent starts by one visitor, and
a stop during a start. Moved from the integration folder in phase 4 of
docs/architecture/test-architecture.md; the third race, two reapers on one database, stays in
integration (``test_sandbox_reaper.py``), because no request reaches the reaper.

Each test has an app of its own, so the fake simulator's held call is the test's own spawn.
They coordinate through a barrier and the fake's held calls, never by sleeping."""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager
from typing import TYPE_CHECKING

import pytest
from skyhaul_api.config import Config
from skyhaul_fleet_core.models import Drone, Sandbox, SandboxState
from sqlalchemy import func, select

from tests.client.models import SandboxState as RunState
from tests.client.routes import START_SANDBOX

if TYPE_CHECKING:  # the fixtures' types; pytest finds the fixtures by name
    from ..conftest import Skyhaul

pytestmark = pytest.mark.integration

ACCEPTED, CONFLICT = 202, 409


def test_concurrent_starts_by_one_visitor_give_one_202_and_one_409(
    skyhaul_on: Callable[[Config], AbstractContextManager[Skyhaul]],
    sandbox_config: Callable[..., Config],
) -> None:
    with skyhaul_on(sandbox_config()) as skyhaul:
        visitor = skyhaul.visitor()
        barrier = threading.Barrier(2)

        def start(_: int) -> int:
            barrier.wait()
            return visitor.api.call(START_SANDBOX, body={"drone_count": 1}).status

        # The winner stays STARTING until both answered, so the loser can never see a RUNNING
        # sandbox (which would be a new simulation, not a race).
        skyhaul.simulator.hold_spawn(1)
        with ThreadPoolExecutor(2) as pool:
            statuses = sorted(pool.map(start, range(2)))
        skyhaul.simulator.release()
        skyhaul.settle()

        assert statuses == [ACCEPTED, CONFLICT]
        with skyhaul.database() as db:
            owned = select(Sandbox.state).where(Sandbox.user_id == uuid.UUID(visitor.user.id))
            assert list(db.scalars(owned)) == [SandboxState.RUNNING]
        assert len(skyhaul.simulator.spawns) == 1


def test_a_stop_during_a_start_wins_and_leaves_nothing_in_the_simulator(
    skyhaul_on: Callable[[Config], AbstractContextManager[Skyhaul]],
    sandbox_config: Callable[..., Config],
) -> None:
    with skyhaul_on(sandbox_config()) as skyhaul:
        simulator = skyhaul.simulator
        visitor = skyhaul.visitor()
        simulator.hold_spawn(2)  # the second drone's spawn is in flight
        namespace = visitor.api.sandbox.start(drone_count=3).namespace
        simulator.wait_held()

        stopping = visitor.api.sandbox.stop()

        assert stopping is not None
        assert stopping.state is RunState.STOPPING
        # Let the stop reset the namespace first, then let the late spawn land after it.
        simulator.wait_for(lambda fake: namespace in fake.resets)
        simulator.release()
        skyhaul.settle()
        stopped = visitor.api.sandbox.current()
        assert stopped is not None
        assert (stopped.state, stopped.error) == (RunState.STOPPED, None)
        # The starter saw it lost, spawned nothing more and reset after its late spawn.
        assert [spawned_in for spawned_in, _ in simulator.spawns] == [namespace, namespace]
        assert simulator.drones.get(namespace) is None
        with skyhaul.database() as db:
            drones = select(func.count()).select_from(Drone).where(Drone.namespace == namespace)
            assert db.scalar(drones) == 0
