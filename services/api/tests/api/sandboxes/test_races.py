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
from http import HTTPStatus

import pytest
from api_environment.skyhaul import Skyhaul, SkyhaulWithSandboxes
from skyhaul_fleet_core.models import Drone, Sandbox, SandboxState
from sqlalchemy import select

from tests.client.models import SandboxState as RunState

pytestmark = pytest.mark.integration


def _sandbox_states(skyhaul: Skyhaul, user_id: str) -> list[SandboxState]:
    """The state of every sandbox the user ever had."""
    with skyhaul.db.session() as db:
        owned = select(Sandbox.state).where(Sandbox.user_id == uuid.UUID(user_id))
        return list(db.scalars(owned))


def test_concurrent_starts_by_one_visitor_give_one_202_and_one_409(
    skyhaul_with_sandboxes_on: Callable[..., AbstractContextManager[SkyhaulWithSandboxes]],
) -> None:
    with skyhaul_with_sandboxes_on() as skyhaul:
        visitor = skyhaul.new_visitor()
        barrier = threading.Barrier(2)

        def start(_: int) -> int:
            barrier.wait()
            return visitor.api.sandbox.start(drone_count=1).status_code

        # The winner stays STARTING until both answered, so the loser can never see a RUNNING
        # sandbox (which would be a new simulation, not a race).
        skyhaul.sandboxes.simulator.hold_spawn(1)
        with ThreadPoolExecutor(2) as pool:
            statuses = sorted(pool.map(start, range(2)))
        skyhaul.sandboxes.simulator.release()
        skyhaul.sandboxes.settle()

        assert statuses == [HTTPStatus.ACCEPTED, HTTPStatus.CONFLICT]
        assert _sandbox_states(skyhaul, visitor.user.id) == [SandboxState.RUNNING]
        assert len(skyhaul.sandboxes.simulator.spawns) == 1


def test_a_stop_during_a_start_wins_and_leaves_nothing_in_the_simulator(
    skyhaul_with_sandboxes_on: Callable[..., AbstractContextManager[SkyhaulWithSandboxes]],
) -> None:
    with skyhaul_with_sandboxes_on() as skyhaul:
        simulator = skyhaul.sandboxes.simulator
        visitor = skyhaul.new_visitor()
        simulator.hold_spawn(2)  # the second drone's spawn is in flight
        namespace = visitor.api.sandbox.start(drone_count=3).data.namespace
        simulator.wait_held()

        stopping = visitor.api.sandbox.stop()

        assert stopping.status_code == HTTPStatus.ACCEPTED
        assert stopping.data.state is RunState.STOPPING
        # Let the stop reset the namespace first, then let the late spawn land after it.
        simulator.wait_for(lambda fake: namespace in fake.resets)
        simulator.release()
        skyhaul.sandboxes.settle()
        stopped = visitor.api.sandbox.current().data
        assert (stopped.state, stopped.error) == (RunState.STOPPED, None)
        # The starter saw it lost, spawned nothing more and reset after its late spawn.
        assert [spawned_in for spawned_in, _ in simulator.spawns] == [namespace, namespace]
        assert simulator.drones.get(namespace) is None
        assert skyhaul.db.count_rows(Drone, namespace) == 0
