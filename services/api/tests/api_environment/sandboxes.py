from __future__ import annotations

from datetime import timedelta

from flask import Flask
from seam_fakes.fake_control import FakeControl
from skyhaul_api.sandbox import SANDBOX_KEY
from skyhaul_fleet_core.models import LIVE_SANDBOX_STATES, Sandbox, SandboxState
from sqlalchemy import func, update

from tests.client.client import SkyhaulApi
from tests.client.models import Sandbox as Run
from tests.client.models import SandboxState as RunState

from .database import Database

WORKER_DRAIN_S = 20.0


class Sandboxes:
    """The sandboxes of an app that has them on, behind the API's back."""

    def __init__(self, app: Flask, simulator: FakeControl, db: Database) -> None:
        self._app = app
        self._db = db
        self.simulator = simulator
        """The fake of the simulator's control API (the ``sandbox_control`` seam): what it was
        asked (``spawns``, ``resets``, ``faults``), and the drones' first heartbeats
        (``heartbeats = False``: the test plays them with ``heartbeat(drone_id)``)."""

    def start_for(self, api: SkyhaulApi, drone_count: int = 1) -> Run:
        """The caller's new sandbox, once it is RUNNING (the fake plays the first heartbeats)."""
        started = api.sandbox.start(drone_count=drone_count).data
        self.settle()
        current = api.sandbox.current().data
        assert (current.namespace, current.state) == (started.namespace, RunState.RUNNING)
        return current

    def settle(self) -> None:
        """Wait until every sandbox start and stop begun so far has finished: the app's queue
        of sandbox jobs is drained (nothing sleeps)."""
        drained = self._app.extensions[SANDBOX_KEY].worker.drain(WORKER_DRAIN_S)
        assert drained, "sandbox jobs did not finish"

    def idle_for(self, namespace: str, idle: timedelta) -> None:
        """The sandbox's last activity moves ``idle`` into the past, by the database's clock."""
        with self._db.session() as db:
            db.execute(
                update(Sandbox)
                .where(Sandbox.namespace == namespace)
                .values(last_activity_at=func.now() - idle)
            )
            db.commit()

    def end_live(self) -> None:
        """Every live sandbox, earlier tests' too, is marked STOPPED, so the capacity sum
        across all sandboxes starts at 0."""
        with self._db.session() as db:
            db.execute(
                update(Sandbox)
                .where(Sandbox.state.in_(LIVE_SANDBOX_STATES))
                .values(state=SandboxState.STOPPED)
            )
            db.commit()
