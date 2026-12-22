"""The sandbox manager (ADR 0019, m3b-sandboxes sections 5 and 6): start, stop and restart a
user's own simulation (a visitor's, or an admin's since #111), and inject its fixed faults.
Every request-side call takes the owner's user id, never a namespace from the request. The
only code that talks to the simulator (through ``control``).

Rules every path follows:

- State changes only by conditional update (``UPDATE ... WHERE id = :id AND state IN
  (...)``); zero rows means another actor won, and the loser stops. Never check-then-write.
- The row is written (STARTING) before any simulator call, so no simulator namespace exists
  without a row. No database lock or transaction is held across an HTTP call.
- Capacity is checked and the row inserted in one transaction under
  ``pg_advisory_xact_lock``, so two API processes never both take the last drones.
- Every starter database write first takes ``FOR SHARE`` on the sandbox row and checks it is
  still STARTING: a stop's move to STOPPING waits for it, so its later row purge always sees
  what the starter wrote, and a starter that lost never writes again.
- Stop: STOPPING, then reset the simulator namespace (retried on 503), delete its Redis keys,
  delete its rows, then STOPPED (or FAILED when the stop carries a failure code). Every step
  is idempotent. Rolling back a failed start is this same stop.
- ``Sandbox.error`` is a fixed ``SandboxError`` code. Simulator text, URLs and the control
  token never reach a row, a response or a log line.
"""

from __future__ import annotations

import json
import logging
import random
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Final

import redis
from flask import Flask
from psycopg.errors import UniqueViolation
from skyhaul_fleet_core.keys import (
    EVENTS_CHANNEL,
    STOPPED_NAMESPACE_TTL_S,
    namespace_drone_state_pattern,
    sandbox_limit_pattern,
    stopped_namespace_key,
)
from skyhaul_fleet_core.models import (
    FAILED_SANDBOX_ERRORS,
    LIVE_SANDBOX_STATES,
    Drone,
    Sandbox,
    SandboxError,
    SandboxState,
)
from skyhaul_fleet_core.namespaces import namespace_of
from skyhaul_fleet_core.transitions import SANDBOX_TRANSITIONS, allowed_from
from sqlalchemy import ColumnElement, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from skyhaul_api import tenancy
from skyhaul_api.audit.service import record
from skyhaul_api.errors import ApiError
from skyhaul_api.sandbox import area as geo
from skyhaul_api.sandbox.control import ControlClient, ControlError, FaultAction
from skyhaul_api.sandbox.heartbeats import wait_for_heartbeats
from skyhaul_api.sandbox.worker import SandboxWorker

log = logging.getLogger(__name__)

SANDBOX_UPDATED: Final = "sandbox.updated"
SYSTEM_ACTOR: Final = "system:sandbox"
LIVE_INDEX: Final = "uq_sandboxes_live_user"
# Advisory lock keys (any fixed 64-bit values; one per purpose, cluster-wide).
CAPACITY_LOCK: Final = 0x5348_5342_0001
ACTIVITY_EVERY: Final = timedelta(seconds=30)
REDIS_DELETE_BATCH: Final = 500

S = SandboxState


@dataclass(frozen=True)
class StartOptions:
    """A validated ``SandboxStart``: positions already checked against the demo area."""

    drone_count: int
    positions: list[dict[str, float]] | None
    patrols: bool


def sandbox_active() -> ApiError:
    return ApiError(409, "sandbox_active", "The sandbox is starting or stopping; try again soon.")


def sandbox_capacity() -> ApiError:
    return ApiError(503, "sandbox_capacity", "All sandboxes are in use; try again later.")


def simulator_unavailable() -> ApiError:
    return ApiError(503, "simulator_unavailable", "The simulator did not respond; try again.")


def sandbox_json(sandbox: Sandbox, idle_s: int) -> dict[str, Any]:
    """The contract's ``Sandbox``. The owner is never part of it."""
    idle_expires_at = None
    if sandbox.state is S.RUNNING:
        idle_expires_at = (sandbox.last_activity_at + timedelta(seconds=idle_s)).isoformat()
    return {
        "namespace": sandbox.namespace,
        "state": sandbox.state.value,
        "drone_count": sandbox.drone_count,
        "drone_ids": geo.drone_ids(sandbox.namespace, sandbox.drone_count),
        "patrols": bool(sandbox.options.get("patrols", False)),
        "idle_expires_at": idle_expires_at,
        "error": sandbox.error,
    }


def final_state(error: str | None) -> SandboxState:
    """Where a stop ends: FAILED for a failure code, STOPPED otherwise."""
    return S.FAILED if error in FAILED_SANDBOX_ERRORS else S.STOPPED


def _extra(sandbox: Sandbox) -> dict[str, str]:
    return {"correlation_id": str(sandbox.id), "namespace": sandbox.namespace}


class SandboxManager:
    def __init__(
        self,
        *,
        app: Flask,
        sessions: sessionmaker[Session],
        redis_client: redis.Redis,
        control: ControlClient,
        worker: SandboxWorker,
        area: geo.DemoArea,
        max_drones_total: int,
        idle_s: int,
        heartbeat_timeout_s: float,
        namespace_changed: Callable[[uuid.UUID, str], int],
    ) -> None:
        self._app = app
        self._sessions = sessions
        self._redis = redis_client
        self._control = control
        self.worker = worker
        self._area = area
        self._max_drones = max_drones_total
        self.idle_s = idle_s
        self._heartbeat_timeout_s = heartbeat_timeout_s
        self._namespace_changed = namespace_changed
        self._rng = random.Random()  # noqa: S311 - demo start points, not security relevant

    # -- request side --------------------------------------------------------------------

    @property
    def area(self) -> geo.DemoArea:
        return self._area

    def latest(self, user_id: uuid.UUID) -> Sandbox | None:
        """The user's most recent sandbox in any state."""
        with self._sessions() as session:
            return session.scalars(
                select(Sandbox)
                .where(Sandbox.user_id == user_id)
                .order_by(Sandbox.created_at.desc())
                .limit(1)
            ).first()

    def start(self, user_id: uuid.UUID, options: StartOptions) -> Sandbox:
        """New simulation: stop the user's RUNNING sandbox (synchronously: the partial unique
        index admits the new row only once the old one is terminal), then insert the new one
        as STARTING and start it in the background. 409 while one is STARTING or STOPPING,
        503 over capacity."""
        with self._sessions() as session:
            live = self._live(session, user_id)
            if live is not None and live.state is not S.RUNNING:
                raise sandbox_active()
            if live is not None:
                # Do not end the current run when the new one would not fit anyway.
                self._check_capacity(session, options.drone_count, freed=live.drone_count)
                session.rollback()
                if not self._stop_now(live, user_id):
                    raise sandbox_active()
            positions = options.positions or geo.random_positions(
                options.drone_count, self._area, self._rng
            )
            sandbox = self._insert(session, user_id, options, positions)
        # The namespace changed: a visitor's sockets reconnect into the new room, an admin's
        # move into it. Before the push, so the owner gets the STARTING event.
        self._namespace_changed(user_id, sandbox.namespace)
        self.push(sandbox)
        log.info("sandbox starting", extra=_extra(sandbox))
        self.worker.submit(self.run_start, sandbox.id)
        return sandbox

    def stop(self, user_id: uuid.UUID) -> Sandbox | None:
        """``DELETE /sandbox``: the user's live sandbox, now STOPPING, or ``None`` (204)."""
        with self._sessions() as session:
            live = self._live(session, user_id)
            if live is None:
                return None
            moved = self._begin_stop(session, live.id, None)
            if moved is None:
                session.rollback()
                current = session.get(Sandbox, live.id, populate_existing=True)
                if current is None or current.state not in LIVE_SANDBOX_STATES:
                    return None
                return current  # already STOPPING: that stop finishes it
            self._audit(session, "sandbox.stop", moved, user_id)
            session.commit()
        self.push(moved)
        self.worker.submit(self.run_stop, moved.id)
        return moved

    def touch(self, user_id: uuid.UUID) -> None:
        """Owner activity (visitor or admin): move ``last_activity_at`` of their RUNNING
        sandbox, at most every 30 s (a conditional update; a stop that won leaves nothing to
        move)."""
        with self._sessions() as session:
            moved = session.scalars(
                update(Sandbox)
                .where(
                    Sandbox.user_id == user_id,
                    Sandbox.state == S.RUNNING,
                    Sandbox.last_activity_at < func.now() - ACTIVITY_EVERY,
                )
                .values(last_activity_at=func.now())
                .returning(Sandbox)
            ).first()
            session.commit()
        if moved is not None:
            self.push(moved)

    def inject_fault(self, user_id: uuid.UUID, drone_id: str, action: FaultAction) -> None:
        """The owner's fault for one drone of their RUNNING sandbox (404 in any other state:
        while it starts or stops there is nothing to break, and 404 for any other drone: an
        admin also sees the fleet outside the sandboxes, so this check is what keeps them to
        their own). Only the action's fixed body reaches the simulator.
        503 when the simulator does not take it."""
        with self._sessions() as session:
            running = session.scalar(
                select(Sandbox.namespace).where(
                    Sandbox.user_id == user_id, Sandbox.state == S.RUNNING
                )
            )
        if running is None or namespace_of(drone_id) != running:
            raise tenancy.not_found(Drone)
        try:
            self._control.add_fault(drone_id, action)
        except ControlError as exc:
            log.warning("sandbox fault not injected: %s", exc, extra={"namespace": running})
            raise simulator_unavailable() from None

    def push(self, sandbox: Sandbox) -> None:
        """``sandbox.updated`` to ``ns:<namespace>`` and ``all``, best effort."""
        message = {"event": SANDBOX_UPDATED, "data": sandbox_json(sandbox, self.idle_s)}
        try:
            self._redis.publish(EVENTS_CHANNEL, json.dumps(message))
        except (redis.RedisError, OSError) as exc:
            log.warning("sandbox.updated not pushed (%s)", type(exc).__name__)

    # -- start ---------------------------------------------------------------------------

    def run_start(self, sandbox_id: uuid.UUID) -> None:
        """Worker job: register, spawn, wait for heartbeats, patrols, then RUNNING. Any
        failure rolls back through the stop and ends FAILED."""
        with self._app.app_context():
            try:
                self._start_steps(sandbox_id)
            except ControlError as exc:
                log.warning(
                    "sandbox start failed: %s", exc, extra={"correlation_id": str(sandbox_id)}
                )
                self._fail(sandbox_id, SandboxError.SIMULATOR_ERROR)
            except Exception:
                log.exception("sandbox start failed", extra={"correlation_id": str(sandbox_id)})
                self._fail(sandbox_id, SandboxError.SIMULATOR_ERROR)

    def _start_steps(self, sandbox_id: uuid.UUID) -> None:
        with self._sessions() as session:
            sandbox = session.get(Sandbox, sandbox_id)
        if sandbox is None or sandbox.state is not S.STARTING:
            return
        ids = geo.drone_ids(sandbox.namespace, sandbox.drone_count)
        positions: list[dict[str, float]] = sandbox.options["positions"]
        if not self._register(sandbox, ids, positions):
            return self._lost(sandbox)
        for drone_id, home in zip(ids, positions, strict=True):
            if not self._still_starting(sandbox_id):
                return self._lost(sandbox)
            if self._control.spawn(sandbox.namespace, home) != drone_id:
                raise ControlError("spawn: unexpected drone id")
        missing = wait_for_heartbeats(self._redis, ids, self._heartbeat_timeout_s)
        if missing:
            log.warning("sandbox drones sent no heartbeat in time", extra=_extra(sandbox))
            return self._fail(sandbox_id, SandboxError.HEARTBEAT_TIMEOUT)
        if sandbox.options.get("patrols") and not self._start_patrols(sandbox, ids, positions):
            return self._lost(sandbox)
        with self._sessions() as session:
            running = self._move(
                session, sandbox_id, S.RUNNING, last_activity_at=func.now(), error=None
            )
            session.commit()
        if running is None:
            return self._lost(sandbox)
        log.info("sandbox running", extra=_extra(running))
        self.push(running)

    def _register(
        self, sandbox: Sandbox, ids: list[str], positions: list[dict[str, float]]
    ) -> bool:
        """The drones' fleet rows, as the system actor, while the sandbox is still STARTING."""
        with self._sessions() as session:
            if not self._lock_starting(session, sandbox.id):
                return False
            for number, (drone_id, home) in enumerate(zip(ids, positions, strict=True), 1):
                session.add(
                    Drone(
                        id=drone_id,
                        name=f"Sandbox drone {number}",
                        home_lat=home["lat"],
                        home_lon=home["lon"],
                    )
                )
                record(
                    session,
                    action="drone.create",
                    outcome="success",
                    actor=None,
                    target_type="drone",
                    target_id=drone_id,
                    data={"actor": SYSTEM_ACTOR},
                )
            session.commit()
        return True

    def _start_patrols(
        self, sandbox: Sandbox, ids: list[str], positions: list[dict[str, float]]
    ) -> bool:
        """One patrol mission per drone, created for the owner and launched like
        ``POST /missions`` with ``start``. A launch the broker did not confirm leaves that
        mission FAILED and the run goes on."""
        from skyhaul_api.missions import service as missions  # needs the app context

        with self._sessions() as session:
            for index, (drone_id, home) in enumerate(zip(ids, positions, strict=True)):
                if not self._lock_starting(session, sandbox.id):
                    session.rollback()
                    return False
                mission = missions.create(
                    session,
                    drone_id=drone_id,
                    waypoints=geo.patrol(home, index, self._area),
                    start=True,
                    user_id=sandbox.user_id,
                    correlation_id=str(uuid.uuid4()),
                    idempotency_key=None,
                )
                try:
                    missions.launch(session, mission, sandbox.user_id)
                except ApiError:
                    log.warning("sandbox patrol not launched", extra=_extra(sandbox))
                missions.pushed(mission)
        return True

    def _fail(self, sandbox_id: uuid.UUID, error: SandboxError) -> None:
        """Roll a start back: STOPPING with the failure code, then the stop (ends FAILED)."""
        with self._sessions() as session:
            moved = self._begin_stop(session, sandbox_id, error)
            session.commit()
            current = moved or session.get(Sandbox, sandbox_id)
        if moved is not None:
            self.push(moved)
            self._finish_stop(moved, force=False)
        elif current is not None:
            self._lost(current)

    def _lost(self, sandbox: Sandbox) -> None:
        """A starter that lost to a stop creates nothing more. The stop that won deletes the
        rows; this also resets the namespace, so a drone spawned after that stop's reset does
        not linger until the reaper's next pass."""
        log.info("sandbox start lost to a stop", extra=_extra(sandbox))
        try:
            self._control.reset(sandbox.namespace)
            self._clear_redis(sandbox.namespace)
        except (ControlError, redis.RedisError, OSError) as exc:
            log.warning("cleanup after a lost start failed (%s)", type(exc).__name__)

    # -- stop ----------------------------------------------------------------------------

    def run_stop(self, sandbox_id: uuid.UUID) -> None:
        """Worker job: finish a sandbox that is STOPPING."""
        with self._sessions() as session:
            sandbox = session.get(Sandbox, sandbox_id)
        if sandbox is not None and sandbox.state is S.STOPPING:
            self._finish_stop(sandbox, force=False)

    def stop_if(
        self, sandbox_id: uuid.UUID, error: SandboxError, condition: ColumnElement[bool]
    ) -> bool:
        """The reaper's stop: STOPPING only if ``condition`` still holds in the same update
        (the owner's activity in between wins), then the stop. True if it stopped one."""
        with self._sessions() as session:
            moved = self._begin_stop(session, sandbox_id, error, condition)
            session.commit()
        if moved is None:
            return False
        log.info("sandbox stopped by the reaper: %s", error.value, extra=_extra(moved))
        self.push(moved)
        self._finish_stop(moved, force=False)
        return True

    def take_over(self, sandbox_id: uuid.UUID) -> bool:
        """The reaper's rollback of an operation older than 2 minutes (an API process died,
        or a step keeps failing): STARTING to STOPPING, ``operation_timeout`` unless the row
        has a code already, then the stop, which also runs when the simulator still fails."""
        stale = Sandbox.state_changed_at < func.now() - timedelta(minutes=2)
        with self._sessions() as session:
            moved = self._begin_stop(session, sandbox_id, SandboxError.OPERATION_TIMEOUT, stale)
            if moved is None:
                moved = session.scalars(
                    update(Sandbox)
                    .where(Sandbox.id == sandbox_id, Sandbox.state == S.STOPPING, stale)
                    .values(
                        error=func.coalesce(Sandbox.error, SandboxError.OPERATION_TIMEOUT.value)
                    )
                    .returning(Sandbox)
                ).first()
            session.commit()
        if moved is None:
            return False
        log.warning("sandbox operation timed out", extra=_extra(moved))
        self.push(moved)
        return self._finish_stop(moved, force=True)

    def stop_again(self, namespace: str) -> None:
        """The reaper's repeat of a finished stop's steps (catches a drone spawned or a state
        written after the stop). Failures are logged; the next pass tries again."""
        try:
            self._stop_steps(namespace, force=False)
        except (ControlError, redis.RedisError, OSError) as exc:
            log.warning("repeated sandbox stop failed (%s)", type(exc).__name__)

    def _stop_now(self, live: Sandbox, user_id: uuid.UUID) -> bool:
        """New simulation: stop the RUNNING sandbox in this request. False if another actor
        is stopping it or a step failed (it stays STOPPING; the reaper finishes it)."""
        with self._sessions() as session:
            moved = self._begin_stop(session, live.id, None)
            if moved is not None:
                self._audit(session, "sandbox.stop", moved, user_id)
            session.commit()
        if moved is None:
            return False
        self.push(moved)
        return self._finish_stop(moved, force=False)

    def _finish_stop(self, sandbox: Sandbox, *, force: bool) -> bool:
        """The stop steps, then STOPPING to STOPPED or FAILED. With ``force`` a simulator
        that keeps failing does not keep the row (the reaper repeats the reset for 5 min)."""
        try:
            self._stop_steps(sandbox.namespace, force=force)
        except (ControlError, redis.RedisError, OSError) as exc:
            log.warning(
                "sandbox stop failed (%s); left STOPPING", type(exc).__name__, extra=_extra(sandbox)
            )
            return False
        with self._sessions() as session:
            current = session.get(Sandbox, sandbox.id)
            target = final_state(current.error if current else sandbox.error)
            ended = self._move(session, sandbox.id, target)
            session.commit()
        if ended is not None:
            log.info("sandbox %s", ended.state.value.lower(), extra=_extra(ended))
            self.push(ended)
        return True

    def _stop_steps(self, namespace: str, *, force: bool) -> None:
        try:
            self._control.reset(namespace)
        except ControlError as exc:
            if not force:
                raise
            log.warning("sandbox reset failed (%s); deleting the rows anyway", exc)
        self._clear_redis(namespace)
        with self._sessions() as session:
            tenancy.purge_namespace(session, namespace)
            session.commit()

    def _clear_redis(self, namespace: str) -> None:
        """The namespace's ``drone:`` hashes and limiter keys (one SCAN each).
        The mark comes first: from then on the ingestor writes no state of the namespace."""
        self._redis.set(stopped_namespace_key(namespace), 1, ex=STOPPED_NAMESPACE_TTL_S)
        for pattern in (namespace_drone_state_pattern(namespace), sandbox_limit_pattern(namespace)):
            batch: list[Any] = []
            for key in self._redis.scan_iter(match=pattern, count=REDIS_DELETE_BATCH):
                batch.append(key)
                if len(batch) >= REDIS_DELETE_BATCH:
                    self._redis.delete(*batch)
                    batch.clear()
            if batch:
                self._redis.delete(*batch)

    # -- rows ----------------------------------------------------------------------------

    def _live(self, session: Session, user_id: uuid.UUID) -> Sandbox | None:
        return session.scalars(
            select(Sandbox).where(
                Sandbox.user_id == user_id, Sandbox.state.in_(LIVE_SANDBOX_STATES)
            )
        ).first()

    def _check_capacity(self, session: Session, wanted: int, freed: int = 0) -> None:
        used = session.scalar(
            select(func.coalesce(func.sum(Sandbox.drone_count), 0)).where(
                Sandbox.state.in_(LIVE_SANDBOX_STATES)
            )
        )
        if int(used or 0) - freed + wanted > self._max_drones:
            session.rollback()
            raise sandbox_capacity()

    def _insert(
        self,
        session: Session,
        user_id: uuid.UUID,
        options: StartOptions,
        positions: list[dict[str, float]],
    ) -> Sandbox:
        """Capacity check and insert in one transaction under the capacity lock."""
        session.execute(select(func.pg_advisory_xact_lock(CAPACITY_LOCK)))
        self._check_capacity(session, options.drone_count)
        sandbox = Sandbox(
            id=uuid.uuid4(),
            user_id=user_id,
            namespace=geo.new_namespace(),
            state=S.STARTING,
            drone_count=options.drone_count,
            options={"positions": positions, "patrols": options.patrols},
        )
        session.add(sandbox)
        try:
            session.flush()
        except IntegrityError as exc:
            session.rollback()
            if _is_live_conflict(exc):
                raise sandbox_active() from None
            raise
        self._audit(session, "sandbox.start", sandbox, user_id)
        session.commit()
        session.refresh(sandbox)
        return sandbox

    def _move(
        self, session: Session, sandbox_id: uuid.UUID, target: SandboxState, **values: Any
    ) -> Sandbox | None:
        """The conditional update: ``target`` only from a state the table allows."""
        return session.scalars(
            update(Sandbox)
            .where(
                Sandbox.id == sandbox_id,
                Sandbox.state.in_(allowed_from(SANDBOX_TRANSITIONS, target)),
            )
            .values(state=target, state_changed_at=func.now(), **values)
            .returning(Sandbox),
            execution_options={"populate_existing": True},
        ).first()

    def _begin_stop(
        self,
        session: Session,
        sandbox_id: uuid.UUID,
        error: SandboxError | None,
        condition: ColumnElement[bool] | None = None,
    ) -> Sandbox | None:
        """STARTING or RUNNING to STOPPING (the first error wins). The caller commits."""
        statement = (
            update(Sandbox)
            .where(
                Sandbox.id == sandbox_id,
                Sandbox.state.in_(allowed_from(SANDBOX_TRANSITIONS, S.STOPPING)),
            )
            .values(
                state=S.STOPPING,
                state_changed_at=func.now(),
                error=func.coalesce(Sandbox.error, error.value if error else None),
            )
            .returning(Sandbox)
        )
        if condition is not None:
            statement = statement.where(condition)
        return session.scalars(statement, execution_options={"populate_existing": True}).first()

    def _lock_starting(self, session: Session, sandbox_id: uuid.UUID) -> bool:
        """``FOR SHARE`` on the row until the caller commits; True while it is STARTING."""
        state = session.scalar(
            select(Sandbox.state).where(Sandbox.id == sandbox_id).with_for_update(read=True)
        )
        return state is S.STARTING

    def _still_starting(self, sandbox_id: uuid.UUID) -> bool:
        with self._sessions() as session:
            return session.scalar(select(Sandbox.state).where(Sandbox.id == sandbox_id)) is (
                S.STARTING
            )

    def _audit(self, session: Session, action: str, sandbox: Sandbox, user_id: uuid.UUID) -> None:
        record(
            session,
            action=action,
            outcome="success",
            actor=user_id,
            target_type="sandbox",
            target_id=sandbox.namespace,
            data={"drone_count": sandbox.drone_count},
        )


def _is_live_conflict(exc: IntegrityError) -> bool:
    diag = getattr(exc.orig, "diag", None)
    return isinstance(exc.orig, UniqueViolation) and (
        getattr(diag, "constraint_name", None) == LIVE_INDEX
    )
