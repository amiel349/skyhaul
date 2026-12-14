"""The mission flow (m2-design sections 6 and 8): store the mission, then launch it through
the command service: ARM (only if Redis shows the drone LANDED) and START_MISSION, pipelined
without waiting, both with the mission's ``correlation_id`` and ``mission_id``.

The API only plans, launches, cancels and asks for an abort. ACTIVE, COMPLETED, ABORTED and
FAILED come from the drone, through the ingestor.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, Final

from flask import current_app
from psycopg.errors import UniqueViolation
from skyhaul_contracts.codec import Codec
from skyhaul_fleet_core.missions import (
    ALERT_RAISED,
    MISSION_REMOVED,
    MISSION_UPDATED,
    alert_json,
    failure_reason,
    mission_json,
    raise_mission_failed,
)
from skyhaul_fleet_core.models import (
    Alert,
    Command,
    CommandStatus,
    Mission,
    MissionEvent,
    MissionState,
)
from skyhaul_fleet_core.transitions import cas_update
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from skyhaul_api import events
from skyhaul_api.audit.service import record
from skyhaul_api.commands import service as commands
from skyhaul_api.commands.publisher import CommandPublisher, Outcome
from skyhaul_api.commands.routes import CODEC_KEY, PUBLISHER_KEY
from skyhaul_api.drones.routes import live_states
from skyhaul_api.errors import ApiError
from skyhaul_api.tenancy import (
    Principal,
    find_scoped,
    not_found,
    scoped_live_missions,
    scoped_select,
    scoped_update,
)

LIVE_INDEX: Final = "uq_missions_live_drone"
KEY_INDEX: Final = "uq_missions_created_by_idempotency_key"
LAUNCH_TYPES: Final = ("ARM", "START_MISSION")
ABORT_ACTIONS: Final = ("RETURN_HOME", "LAND", "GOTO")
"""GOTO ends the mission and flies to a target instead (#272), through the payload's
abort_mission flag, which only this path sends."""
# A mission may be removed in these states; a live one (DISPATCHING, ACTIVE) must be aborted first.
REMOVABLE: Final = (
    MissionState.PLANNED,
    MissionState.COMPLETED,
    MissionState.ABORTED,
    MissionState.FAILED,
    MissionState.CANCELLED,
)


def mission_live() -> ApiError:
    return ApiError(409, "mission_live", "The drone already has a live mission.")


def lost_transition(session: Session, caller: Principal, mission: Mission) -> ApiError:
    """Why a compare-and-set moved nothing, read again: 404 if the mission was removed in
    the meantime, else the 409 for the state it is in now (not the stale one read before)."""
    session.expire(mission)
    row = find_scoped(session, Mission, mission.id, caller)
    if row is None or row.deleted_at is not None:
        return not_found(Mission)
    return illegal(row.state)


def removal_refused(state: MissionState) -> ApiError:
    return ApiError(
        409, "mission_live", f"Abort the mission before removing it: it is {state.value}."
    )


def illegal(state: MissionState) -> ApiError:
    return ApiError(409, "illegal_transition", f"Not allowed while the mission is {state.value}.")


def key_reused() -> ApiError:
    return ApiError(409, "idempotency_key_reused", "The key was used for another mission.")


def is_key_conflict(exc: IntegrityError) -> bool:
    diag = getattr(exc.orig, "diag", None)
    return isinstance(exc.orig, UniqueViolation) and (
        getattr(diag, "constraint_name", None) == KEY_INDEX
    )


def is_live_conflict(exc: IntegrityError) -> bool:
    diag = getattr(exc.orig, "diag", None)
    return isinstance(exc.orig, UniqueViolation) and (
        getattr(diag, "constraint_name", None) == LIVE_INDEX
    )


def find(session: Session, caller: Principal, mission_id: uuid.UUID) -> Mission:
    """The caller's mission; 404 if it does not exist or is in another namespace.

    Removed missions do not exist for the caller (ADR 0023). Later writes to it by id
    (``cas_update``) need no second filter: the id came from here."""
    mission = session.scalar(scoped_live_missions(caller).where(Mission.id == mission_id))
    if mission is None:
        raise not_found(Mission)
    return mission


def find_by_key(session: Session, caller: Principal, key: str) -> Mission | None:
    return session.scalars(
        scoped_live_missions(caller).where(
            Mission.created_by == caller.user.id, Mission.idempotency_key == key
        )
    ).first()


def replay(
    session: Session,
    caller: Principal,
    existing: Mission,
    drone_id: str,
    waypoints: list[dict[str, Any]],
    expected_flight_state: str | None = None,
) -> tuple[Mission, list[Command]]:
    """The original mission and its launch commands. The same key for another mission: 409."""
    if existing.drone_id != drone_id or existing.waypoints != waypoints:
        raise key_reused()
    launched = session.scalars(
        scoped_select(Command, caller)
        .where(Command.mission_id == existing.id, Command.type.in_(LAUNCH_TYPES))
        .order_by(Command.created_at)
    ).all()
    if expected_flight_state is not None:
        expected_types = LAUNCH_TYPES if expected_flight_state == "LANDED" else ("START_MISSION",)
        confirmed = [
            c for c in launched if c.status not in (CommandStatus.PENDING, CommandStatus.FAILED)
        ]
        if tuple(c.type for c in confirmed) != expected_types:
            # A replay can race the original request or observe a failed publish whose
            # broker outcome is no longer known. Never submit it again.
            raise launch_failure(existing, confirmed, uncertain=True)
    return existing, list(launched)


def create(
    session: Session,
    *,
    drone_id: str,
    waypoints: list[dict[str, Any]],
    start: bool,
    user_id: uuid.UUID,
    correlation_id: str,
    idempotency_key: str | None,
    name: str | None = None,
) -> Mission:
    """Insert the mission (PLANNED, or DISPATCHING with ``start``) and commit.
    Raises IntegrityError on a live mission or a concurrent use of the same key."""
    now = datetime.now(UTC)
    state = MissionState.DISPATCHING if start else MissionState.PLANNED
    mission = Mission(
        id=uuid.uuid4(),
        drone_id=drone_id,
        state=state,
        waypoints=waypoints,
        correlation_id=uuid.UUID(correlation_id),
        created_by=user_id,
        started_at=now if start else None,
        idempotency_key=idempotency_key,
        name=name,
    )
    session.add(mission)
    session.flush()
    add_event(session, mission, "created", {"state": state.value})
    _audit(session, "mission.create", mission, user_id, {"start": start})
    session.commit()
    return mission


def start(session: Session, caller: Principal, mission: Mission) -> None:
    """PLANNED to DISPATCHING (a CAS), committed. 409 from any other state, or when the
    drone has another live mission."""
    try:
        moved = cas_update(
            session,
            Mission,
            mission.id,
            MissionState.DISPATCHING,
            started_at=datetime.now(UTC),
        )
    except IntegrityError as exc:
        session.rollback()
        if is_live_conflict(exc):
            raise mission_live() from None
        raise
    if not moved:
        session.rollback()
        raise lost_transition(session, caller, mission)
    add_event(session, mission, "state_changed", {"state": MissionState.DISPATCHING.value})
    _audit(session, "mission.start", mission, caller.user.id)
    session.commit()
    session.refresh(mission)


def cancel(session: Session, caller: Principal, mission: Mission) -> None:
    moved = cas_update(
        session, Mission, mission.id, MissionState.CANCELLED, ended_at=datetime.now(UTC)
    )
    if not moved:
        session.rollback()
        raise lost_transition(session, caller, mission)
    add_event(session, mission, "state_changed", {"state": MissionState.CANCELLED.value})
    _audit(session, "mission.cancel", mission, caller.user.id)
    session.commit()
    session.refresh(mission)


def check_flight_state(drone_id: str, expected: str) -> None:
    state = live_states([drone_id])[0]
    if state is None or state.get("flight_state") != expected:
        raise ApiError(409, "flight_state_changed", "The drone flight state changed before launch.")


def launch_failure(mission: Mission, confirmed: list[Command], *, uncertain: bool) -> ApiError:
    return ApiError(
        503,
        "command_not_sent",
        "The broker did not confirm every launch command.",
        headers={
            "X-Mission-Id": str(mission.id),
            "X-Confirmed-Command-Ids": ",".join(str(command.id) for command in confirmed),
            "X-Dispatch-Uncertain": "true" if uncertain else "false",
        },
    )


def launch(
    session: Session, mission: Mission, user_id: uuid.UUID, expected_flight_state: str | None = None
) -> list[Command]:
    """Send ARM (if the drone is LANDED) and START_MISSION in order, without waiting for
    replies. If START_MISSION never reached the broker the mission is FAILED and this is a
    503 ``command_not_sent``."""
    if expected_flight_state is None:
        state = live_states([mission.drone_id])[0]
        arm = state is not None and state.get("flight_state") == "LANDED"
    else:
        # Fleet checked this state before creating the mission. Pin the reviewed sequence.
        arm = expected_flight_state == "LANDED"
    payloads: list[tuple[str, dict[str, Any]]] = []
    if arm:
        payloads.append(("ARM", {}))
    payloads.append(
        ("START_MISSION", {"mission_id": str(mission.id), "waypoints": mission.waypoints})
    )
    sent, outcomes = _send(session, mission, user_id, payloads)
    if outcomes[-1] is not Outcome.CONFIRMED:
        fail(session, mission, "command_not_sent")
    if expected_flight_state is not None and any(o is not Outcome.CONFIRMED for o in outcomes):
        confirmed = [c for c, o in zip(sent, outcomes, strict=True) if o is Outcome.CONFIRMED]
        uncertain = any(o in (Outcome.EXPIRED, Outcome.UNREACHABLE) for o in outcomes)
        raise launch_failure(mission, confirmed, uncertain=uncertain)
    if outcomes[-1] is not Outcome.CONFIRMED:
        raise commands.not_sent()
    return sent


def abort(
    session: Session,
    mission: Mission,
    user_id: uuid.UUID,
    action: str,
    target: dict[str, float] | None = None,
) -> Command:
    """Send RETURN_HOME, LAND or a GOTO to `target` for a live mission. It becomes ABORTED only
    when the drone's final status arrives (the ingestor)."""
    if mission.state not in (MissionState.DISPATCHING, MissionState.ACTIVE):
        raise illegal(mission.state)
    payload: dict[str, Any] = {} if target is None else {**target, "abort_mission": True}
    sent, outcomes = _send(session, mission, user_id, [(action, payload)])
    if outcomes[0] is not Outcome.CONFIRMED:
        raise commands.not_sent()
    return sent[0]


def fail(session: Session, mission: Mission, reason: str) -> None:
    """FAILED with ``reason``, and its MISSION_FAILED alert (#283), both pushed."""
    reason = failure_reason(reason)
    now = datetime.now(UTC)
    alerts: list[Alert] = []
    if cas_update(
        session, Mission, mission.id, MissionState.FAILED, failure_reason=reason, ended_at=now
    ):
        add_event(session, mission, "state_changed", {"state": "FAILED", "reason": reason})
        session.refresh(mission)
        alerts = raise_mission_failed(session, [mission], now)
    session.commit()
    session.refresh(mission)
    pushed(mission)
    for alert in alerts:
        events.push(ALERT_RAISED, alert_json(alert))


def add_event(session: Session, mission: Mission, kind: str, data: dict[str, Any]) -> None:
    session.add(MissionEvent(mission_id=mission.id, ts=datetime.now(UTC), kind=kind, data=data))


def rename(session: Session, caller: Principal, mission: Mission, name: str | None) -> Mission:
    """Set or clear the name of a mission that is not removed. A no-op for the same name."""
    if mission.name == name:
        return mission
    changed = session.execute(
        scoped_update(Mission, caller)
        .where(Mission.id == mission.id, Mission.deleted_at.is_(None))
        .values(name=name)
        .returning(Mission.id)
        .execution_options(synchronize_session=False)
    ).first()
    if changed is None:  # removed after it was read
        session.rollback()
        raise not_found(Mission)
    add_event(session, mission, "renamed", {"name": name})
    _audit(session, "mission.rename", mission, caller.user.id)
    session.commit()
    session.refresh(mission)
    return pushed(mission)


def remove(session: Session, caller: Principal, mission_id: uuid.UUID) -> None:
    """Soft-delete a PLANNED or finished mission (ADR 0023). One compare-and-set: of a delete
    and a start (or two deletes) racing on the row, exactly one wins and only it audits and
    pushes. A live mission is 409, a missing, removed or foreign one is 404. A mission that
    left a live state between the compare-and-set and the re-read is tried once more."""
    for _ in range(2):
        removed = session.execute(
            scoped_update(Mission, caller)
            .where(
                Mission.id == mission_id,
                Mission.deleted_at.is_(None),
                Mission.state.in_(REMOVABLE),
            )
            .values(deleted_at=func.now(), deleted_by=caller.user.id)
            .returning(Mission.id, Mission.drone_id, Mission.namespace)
            .execution_options(synchronize_session=False)
        ).first()
        if removed is not None:
            break
        session.rollback()
        mission = find(session, caller, mission_id)  # 404 unless it is visible and not removed
        if mission.state in (MissionState.DISPATCHING, MissionState.ACTIVE):
            raise removal_refused(mission.state)
    else:
        raise removal_refused(mission.state)
    record(
        session,
        action="mission.remove",
        outcome="success",
        actor=caller.user.id,
        target_type="mission",
        target_id=str(mission_id),
        data={"drone_id": removed.drone_id},
    )
    session.commit()
    events.push(MISSION_REMOVED, {"id": str(mission_id), "drone_id": removed.drone_id})


def pushed(mission: Mission) -> Mission:
    events.push(MISSION_UPDATED, mission_json(mission))
    return mission


def _send(
    session: Session,
    mission: Mission,
    user_id: uuid.UUID,
    payloads: list[tuple[str, dict[str, Any]]],
) -> tuple[list[Command], list[Outcome]]:
    codec: Codec = current_app.extensions[CODEC_KEY]
    publisher: CommandPublisher = current_app.extensions[PUBLISHER_KEY]
    built = [
        commands.build_message(codec, kind, mission.drone_id, payload, str(mission.correlation_id))
        for kind, payload in payloads
    ]
    stored: list[Command] = []
    for message, _ in built:
        add_event(
            session, mission, "command", {"command_id": message.msg_id, "type": message.type.value}
        )
        stored.append(
            commands.store(
                session, message, user_id=user_id, idempotency_key=None, mission_id=mission.id
            )
        )
    outcomes = commands.publish_all(publisher, built)
    settled = [
        commands.settle(session, command, outcome)
        for command, outcome in zip(stored, outcomes, strict=True)
    ]
    return settled, outcomes


def _audit(
    session: Session,
    action: str,
    mission: Mission,
    user_id: uuid.UUID,
    data: dict[str, Any] | None = None,
) -> None:
    record(
        session,
        action=action,
        outcome="success",
        actor=user_id,
        target_type="mission",
        target_id=str(mission.id),
        data={"drone_id": mission.drone_id, **(data or {})},
    )
