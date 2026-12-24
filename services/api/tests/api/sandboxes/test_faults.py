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
from http import HTTPStatus

import pytest
from api_environment.skyhaul import SkyhaulWithSandboxes
from skyhaul_fleet_core.models import AuditEntry, Sandbox, SandboxState
from sqlalchemy import func, select, update

from tests.client.client import SkyhaulApi
from tests.client.models import Sandbox as Run
from tests.client.models import SandboxState as RunState
from tests.client.models import Waypoint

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


def _running_sandbox(skyhaul: SkyhaulWithSandboxes, api: SkyhaulApi) -> Run:
    """The caller's new one-drone sandbox, once it is RUNNING."""
    run = api.sandbox.start(drone_count=1).data
    skyhaul.sandboxes.settle()
    current = api.sandbox.current().data
    assert (current.namespace, current.state) == (run.namespace, RunState.RUNNING)
    return current


def _faults_sent(skyhaul: SkyhaulWithSandboxes, drone_id: str) -> list[dict[str, object]]:
    """What the simulator was sent for ``drone_id`` (the module's fake is shared)."""
    return [body for drone, body in skyhaul.sandboxes.simulator.faults if drone == drone_id]


def test_each_action_injects_its_fixed_fault_counts_as_activity_and_is_audited(
    skyhaul_with_sandboxes: SkyhaulWithSandboxes,
) -> None:
    skyhaul = skyhaul_with_sandboxes
    visitor = skyhaul.new_visitor()
    run = _running_sandbox(skyhaul, visitor.api)
    (drone_id,) = run.drone_ids
    skyhaul.sandboxes.idle_for(run.namespace, timedelta(minutes=5))

    for action in ACTIONS:
        assert visitor.api.sandbox.fault(drone_id, action).status_code == HTTPStatus.ACCEPTED

    assert _faults_sent(skyhaul, drone_id) == list(SENT)
    with skyhaul.db.session() as db:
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


def test_a_fault_for_another_visitors_drone_is_404(
    skyhaul_with_sandboxes: SkyhaulWithSandboxes,
) -> None:
    skyhaul = skyhaul_with_sandboxes
    visitor, other = skyhaul.new_visitor(), skyhaul.new_visitor()
    _running_sandbox(skyhaul, visitor.api)
    (foreign,) = _running_sandbox(skyhaul, other.api).drone_ids

    response = visitor.api.sandbox.fault(foreign, "NACK_NEXT")

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.error == "not_found"
    assert foreign not in str(response)
    assert _faults_sent(skyhaul, foreign) == []


def test_a_fault_for_a_sandbox_that_is_stopping_is_404(
    skyhaul_with_sandboxes: SkyhaulWithSandboxes,
) -> None:
    skyhaul = skyhaul_with_sandboxes
    visitor = skyhaul.new_visitor()
    run = _running_sandbox(skyhaul, visitor.api)
    (drone_id,) = run.drone_ids
    with skyhaul.db.session() as db:
        db.execute(
            update(Sandbox)
            .where(Sandbox.namespace == run.namespace)
            .values(state=SandboxState.STOPPING)
        )
        db.commit()

    response = visitor.api.sandbox.fault(drone_id, "NACK_NEXT")

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.error == "not_found"
    assert _faults_sent(skyhaul, drone_id) == []


def test_an_unknown_action_is_422_and_reaches_nothing(
    skyhaul_with_sandboxes: SkyhaulWithSandboxes,
) -> None:
    skyhaul = skyhaul_with_sandboxes
    visitor = skyhaul.new_visitor()
    (drone_id,) = _running_sandbox(skyhaul, visitor.api).drone_ids

    response = visitor.api.sandbox.fault(drone_id, "GPS_DRIFT")

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.error == "validation_failed"
    assert "action" in response.fields
    assert _faults_sent(skyhaul, drone_id) == []


def test_six_faults_a_minute_per_sandbox_then_429_and_a_stop_clears_the_counter(
    skyhaul_with_sandboxes: SkyhaulWithSandboxes,
) -> None:
    skyhaul = skyhaul_with_sandboxes
    visitor = skyhaul.new_visitor()
    run = _running_sandbox(skyhaul, visitor.api)
    (drone_id,) = run.drone_ids

    for _ in range(FAULTS_A_MINUTE):
        assert visitor.api.sandbox.fault(drone_id, "NACK_NEXT").status_code == HTTPStatus.ACCEPTED
    limited = visitor.api.sandbox.fault(drone_id, "NACK_NEXT")

    assert limited.status_code == HTTPStatus.TOO_MANY_REQUESTS
    assert limited.error == "rate_limited"
    assert "retry-after" in limited.headers
    assert len(_faults_sent(skyhaul, drone_id)) == FAULTS_A_MINUTE
    assert any(":faults" in key for key in skyhaul.redis.sandbox_limits(run.namespace))
    assert visitor.api.sandbox.stop().status_code == HTTPStatus.ACCEPTED
    skyhaul.sandboxes.settle()
    assert skyhaul.redis.sandbox_limits(run.namespace) == []


def test_a_sandbox_rename_is_counted_with_its_other_mission_writes_and_ends_429(
    skyhaul_with_sandboxes: SkyhaulWithSandboxes,
) -> None:
    skyhaul = skyhaul_with_sandboxes
    visitor = skyhaul.new_visitor()
    (drone_id,) = _running_sandbox(skyhaul, visitor.api).drone_ids
    waypoint = Waypoint(lat=32.07, lon=34.8, altitude_m=30.0)
    planned = visitor.api.missions.create(drone_id, [waypoint], start=False).data.mission

    # The creation spent one of the 20 writes a minute.
    for n in range(MISSION_WRITES_A_MINUTE - 1):
        assert visitor.api.missions.rename(planned.id, f"Run {n}").status_code == HTTPStatus.OK
    for n in range(6):
        response = visitor.api.missions.rename(planned.id, f"Late {n}")
        assert response.status_code == HTTPStatus.TOO_MANY_REQUESTS
        assert response.error == "rate_limited"
