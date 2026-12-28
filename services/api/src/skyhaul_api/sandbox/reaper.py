"""The sandbox reaper (ADR 0019): one thread per API process, every 30 s, doing work only while
it holds ``pg_try_advisory_lock(reaper key)``, so one instance acts cluster-wide. Each pass:

1. stops RUNNING sandboxes idle for ``SANDBOX_IDLE_S`` (``idle_expired``);
2. rolls back STARTING or STOPPING rows older than 2 minutes (``operation_timeout``): an API
   process died mid-operation, or a step keeps failing;
3. stops RUNNING sandboxes whose drones have had no heartbeat for 60 s (``simulator_lost``,
   e.g. the simulator restarted); twice a visitor's 30 s link loss, so cutting the only
   drone's link never ends the run;
4. runs the stop steps again for sandboxes that ended in the last 5 minutes, which removes a
   drone a losing starter spawned or a state the ingestor wrote after the stop;
5. prunes visitor users whose session is over (``auth.visitors.prune``); staff, an admin
   with a sandbox included, are never pruned;
6. deletes feedback older than 90 days (``feedback.store.prune``, issue 230);
7. clears the client ip of audit entries older than 90 days, at most 1000 a pass
   (``audit.service.clear_old_ips``, a database function: the API may not UPDATE audit_log).

Every stop is a conditional update that names its reason in the WHERE clause, so an owner's
activity or another stop in between wins. The lock is session-level on a connection of its
own in autocommit mode: no transaction stays open while the sweeps call the simulator.
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timedelta
from typing import Final

import redis
from skyhaul_contracts.message import parse_ts
from skyhaul_fleet_core.clock import Clock
from skyhaul_fleet_core.keys import drone_state_key
from skyhaul_fleet_core.models import Sandbox, SandboxError, SandboxState
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from skyhaul_api.audit import service as audit
from skyhaul_api.auth import visitors
from skyhaul_api.feedback import store as feedback
from skyhaul_api.sandbox import area as geo
from skyhaul_api.sandbox.manager import SandboxManager

log = logging.getLogger(__name__)

REAPER_LOCK: Final = 0x5348_5342_0002
STALE_AFTER: Final = timedelta(minutes=2)
# Twice the visitor's LINK_LOSS_30S: a one-drone sandbox whose only link is cut must survive.
LOST_AFTER: Final = timedelta(seconds=60)
REPEAT_STOP_FOR: Final = timedelta(minutes=5)

S = SandboxState


class Reaper:
    def __init__(
        self,
        manager: SandboxManager,
        engine: Engine,
        sessions: sessionmaker[Session],
        redis_client: redis.Redis,
        every_s: float,
        clock: Clock,
    ) -> None:
        self._clock = clock
        self._manager = manager
        self._engine = engine
        self._sessions = sessions
        self._redis = redis_client
        self._every_s = every_s
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="sandbox-reaper", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(5)

    def _run(self) -> None:
        while not self._stop.wait(self._every_s):
            try:
                self.run_once()
            except Exception:  # a database outage must not end the reaper
                log.exception("sandbox reaper pass failed")

    def run_once(self) -> bool:
        """One pass if this instance gets the lock. False when another instance holds it."""
        with self._engine.connect() as raw:
            connection = raw.execution_options(isolation_level="AUTOCOMMIT")
            if not connection.scalar(select(func.pg_try_advisory_lock(REAPER_LOCK))):
                return False
            try:
                self.sweep()
            finally:
                connection.scalar(select(func.pg_advisory_unlock(REAPER_LOCK)))
        return True

    def sweep(self) -> None:
        for name, step in (
            ("idle", self._stop_idle),
            ("stale", self._roll_back_stale),
            ("lost", self._stop_lost),
            ("repeat", self._repeat_stops),
            ("prune", self._prune_visitors),
            ("feedback", self._prune_feedback),
            ("audit-ip", self._clear_audit_ips),
        ):
            try:
                step()
            except Exception:  # one failing sweep must not skip the others
                log.exception("sandbox reaper sweep %s failed", name)

    def _rows(self, *conditions: object) -> list[Sandbox]:
        with self._sessions() as session:
            return list(session.scalars(select(Sandbox).where(*conditions)))  # type: ignore[arg-type]

    def _stop_idle(self) -> None:
        idle = Sandbox.last_activity_at < func.now() - timedelta(seconds=self._manager.idle_s)
        for sandbox in self._rows(Sandbox.state == S.RUNNING, idle):
            self._manager.stop_if(sandbox.id, SandboxError.IDLE_EXPIRED, idle)

    def _roll_back_stale(self) -> None:
        stale = Sandbox.state_changed_at < func.now() - STALE_AFTER
        for sandbox in self._rows(Sandbox.state.in_((S.STARTING, S.STOPPING)), stale):
            self._manager.take_over(sandbox.id)

    def _stop_lost(self) -> None:
        settled = Sandbox.state_changed_at < func.now() - LOST_AFTER
        running = self._rows(Sandbox.state == S.RUNNING, settled)
        now = self._clock.utcnow()
        for sandbox in running:
            if not self._all_silent(sandbox, now):
                continue
            self._manager.stop_if(
                sandbox.id, SandboxError.SIMULATOR_LOST, Sandbox.state == S.RUNNING
            )

    def _all_silent(self, sandbox: Sandbox, now: datetime) -> bool:
        """No drone of the sandbox has a heartbeat newer than 60 s (or any state at all)."""
        ids = geo.drone_ids(sandbox.namespace, sandbox.drone_count)
        pipe = self._redis.pipeline(transaction=False)
        for drone_id in ids:
            pipe.hget(drone_state_key(drone_id), "last_heartbeat_at")
        for raw in pipe.execute():
            if raw is None:
                continue
            try:
                heard_at = parse_ts(json.loads(raw))
            except (ValueError, TypeError):
                continue
            if now - heard_at < LOST_AFTER:
                return False
        return True

    def _repeat_stops(self) -> None:
        recent = Sandbox.state_changed_at > func.now() - REPEAT_STOP_FOR
        for sandbox in self._rows(Sandbox.state.in_((S.STOPPED, S.FAILED)), recent):
            self._manager.stop_again(sandbox.namespace)

    def _prune_feedback(self) -> None:
        with self._sessions() as session:
            deleted = feedback.prune(session, self._clock.utcnow())
            session.commit()
        if deleted:
            log.info("pruned %d feedback rows past retention", deleted)

    def _clear_audit_ips(self) -> None:
        with self._sessions() as session:
            cleared = audit.clear_old_ips(session)
            session.commit()
        if cleared:
            log.info("cleared the ip of %d audit entries past 90 days", cleared)

    def _prune_visitors(self) -> None:
        with self._sessions() as session:
            deleted = visitors.prune(session, self._clock.utcnow())
            session.commit()
        if deleted:
            log.info("pruned %d visitor users", deleted)
