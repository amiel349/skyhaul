"""A visitor's fault actions over HTTP (#86, ADR 0019, m3b-sandboxes section 6): each action
reaches the simulator as its one fixed fault, counts as activity and is audited; a drone
outside the caller's running sandbox is 404; an unknown action is 422; the sandbox's own
limits. Moved from the integration folder in phase 4 of docs/architecture/test-architecture.md.

The simulator is the fake of its control API, which records the fault bodies it was sent. The
bodies themselves, as the HTTP client sends them and the simulator's schema takes them, are
unit tests (``test_sandbox_units.py``)."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import TYPE_CHECKING

import pytest
from skyhaul_fleet_core.models import AuditEntry, Sandbox, SandboxState
from sqlalchemy import func, select, update

from tests.client.client import SkyhaulApi
from tests.client.models import Sandbox as Run
from tests.client.models import SandboxState as RunState
from tests.client.models import Waypoint
from tests.client.refusal import refused

if TYPE_CHECKING:  # the fixtures' types; pytest finds the fixtures by name
    from ..conftest import Skyhaul

pytestmark = pytest.mark.integration

ACTIONS = ("LINK_LOSS_30S", "NACK_NEXT", "BATTERY_DRAIN")
# The fixed simulator fault of each action (m3b-sandboxes section 6).
SENT = (
    {"kind": "LINK_LOSS", "duration_s": 30},
    {"kind": "NACK_NEXT", "count": 1},
    {"kind": "BATTERY_DRAIN", "factor": 20, "duration_s": 60},
)
FAULTS_A_MINUTE = 6  # per sandbox
MISSION_WRITES_A_MINUTE = 20  # per sandbox, renames included


def _running(skyhaul: Skyhaul, api: SkyhaulApi) -> Run:
    """The caller's new one-drone sandbox, once it is RUNNING."""
    run = api.sandbox.start(drone_count=1)
    skyhaul.settle()
    current = api.sandbox.current()
    assert current is not None
    assert (current.namespace, current.state) == (run.namespace, RunState.RUNNING)
    return current


def _faults(skyhaul: Skyhaul, drone_id: str) -> list[dict[str, object]]:
    """What the simulator was sent for ``drone_id`` (the module's fake is shared)."""
    return [body for drone, body in skyhaul.simulator.faults if drone == drone_id]


def test_each_action_injects_its_fixed_fault_counts_as_activity_and_is_audited(
    skyhaul_with_sandboxes: Skyhaul,
) -> None:
    skyhaul = skyhaul_with_sandboxes
    visitor = skyhaul.visitor()
    run = _running(skyhaul, visitor.api)
    (drone_id,) = run.drone_ids
    skyhaul.idle_for(run.namespace, timedelta(minutes=5))

    for action in ACTIONS:
        visitor.api.sandbox.fault(drone_id, action)  # 202 and no body

    assert _faults(skyhaul, drone_id) == list(SENT)
    with skyhaul.database() as db:
        idle = db.scalars(
            select(func.now() - Sandbox.last_activity_at).where(Sandbox.namespace == run.namespace)
        ).one()
        entries = db.scalars(
            select(AuditEntry)
            .where(
                AuditEntry.action == "sandbox.fault",
                AuditEntry.actor_user_id == uuid.UUID(visitor.user.id),
            )
            .order_by(AuditEntry.id)
        ).all()
    assert idle < timedelta(minutes=1)
    assert [(e.outcome, e.target_type, e.target_id) for e in entries] == [
        ("success", "drone", drone_id)
    ] * len(ACTIONS)
    # The action only: no simulator kind, duration, factor or count.
    assert [{k: v for k, v in e.data.items() if k != "request_id"} for e in entries] == [
        {"action": action} for action in ACTIONS
    ]


def test_a_drone_outside_the_callers_running_sandbox_is_404(
    skyhaul_with_sandboxes: Skyhaul,
) -> None:
    skyhaul = skyhaul_with_sandboxes
    visitor, other = skyhaul.visitor(), skyhaul.visitor()
    own = _running(skyhaul, visitor.api)
    (foreign,) = _running(skyhaul, other.api).drone_ids

    with refused(404, "not_found") as caught:
        visitor.api.sandbox.fault(foreign, "NACK_NEXT")
    assert foreign not in str(caught.value)

    # Their own drone, once the sandbox is no longer RUNNING (here: STOPPING), is 404 too.
    with skyhaul.database() as db:
        db.execute(
            update(Sandbox)
            .where(Sandbox.namespace == own.namespace)
            .values(state=SandboxState.STOPPING)
        )
        db.commit()
    (drone_id,) = own.drone_ids
    with refused(404, "not_found"):
        visitor.api.sandbox.fault(drone_id, "NACK_NEXT")
    assert _faults(skyhaul, foreign) == _faults(skyhaul, drone_id) == []


def test_an_unknown_action_is_422_and_reaches_nothing(skyhaul_with_sandboxes: Skyhaul) -> None:
    skyhaul = skyhaul_with_sandboxes
    visitor = skyhaul.visitor()
    (drone_id,) = _running(skyhaul, visitor.api).drone_ids

    with refused(422, "validation_failed") as caught:
        visitor.api.sandbox.fault(drone_id, "GPS_DRIFT")

    assert "action" in caught.value.fields
    assert _faults(skyhaul, drone_id) == []


def test_six_faults_a_minute_per_sandbox_then_429_and_a_stop_clears_the_counter(
    skyhaul_with_sandboxes: Skyhaul,
) -> None:
    skyhaul = skyhaul_with_sandboxes
    visitor = skyhaul.visitor()
    run = _running(skyhaul, visitor.api)
    (drone_id,) = run.drone_ids

    for _ in range(FAULTS_A_MINUTE):
        visitor.api.sandbox.fault(drone_id, "NACK_NEXT")
    with refused(429, "rate_limited") as limited:
        visitor.api.sandbox.fault(drone_id, "NACK_NEXT")

    assert "retry-after" in limited.value.headers
    assert len(_faults(skyhaul, drone_id)) == FAULTS_A_MINUTE
    assert any(":faults" in key for key in skyhaul.sandbox_limits(run.namespace))
    visitor.api.sandbox.stop()
    skyhaul.settle()
    assert skyhaul.sandbox_limits(run.namespace) == []


def test_a_sandbox_rename_is_counted_with_its_other_mission_writes_and_ends_429(
    skyhaul_with_sandboxes: Skyhaul,
) -> None:
    skyhaul = skyhaul_with_sandboxes
    visitor = skyhaul.visitor()
    (drone_id,) = _running(skyhaul, visitor.api).drone_ids
    waypoint = Waypoint(lat=32.07, lon=34.8, altitude_m=30.0)
    planned = visitor.api.missions.create(drone_id, [waypoint], start=False).data.mission

    # The creation spent one of the 20 writes a minute.
    for n in range(MISSION_WRITES_A_MINUTE - 1):
        assert visitor.api.missions.rename(planned.id, f"Run {n}").status_code == 200
    for n in range(6):
        response = visitor.api.missions.rename(planned.id, f"Late {n}")
        assert response.status_code == 429
        assert response.error == "rate_limited"
