"""Visitor fault actions against real Postgres and Redis with a fake simulator (#86, ADR 0019,
m3b-sandboxes section 6). One test per acceptance criterion; the fixed bodies themselves, as
the HTTP client sends them and the simulator's schema takes them, are proven in
``test_sandbox_units.py``.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from typing import Any

import pytest
import redis
from api_support.skyhaul_client import Actor
from skyhaul_fleet_core.keys import sandbox_limit_pattern
from skyhaul_fleet_core.models import AuditEntry, Role, Sandbox, SandboxState
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session
from stack_support import Stack

from .conftest import Sandboxes

pytestmark = pytest.mark.integration

MakeActor = Callable[[Role], Actor]


def running(sandboxes: Sandboxes, visitor: Actor) -> dict[str, Any]:
    """The visitor's one-drone sandbox, RUNNING."""
    response = visitor.client.sandbox.start({"drone_count": 1})
    assert response.status_code == 202, response.get_json()
    sandboxes.settle()
    body: dict[str, Any] = visitor.client.sandbox.get().get_json()
    assert body["state"] == "RUNNING"
    return body


def test_each_action_injects_its_fixed_fault_counts_as_activity_and_is_audited(
    sandboxes: Sandboxes, make_actor: MakeActor, db_session: Session
) -> None:
    visitor = make_actor(Role.VISITOR)
    sandbox = running(sandboxes, visitor)
    drone = sandbox["drone_ids"][0]
    idle_since = func.now() - timedelta(minutes=5)
    db_session.execute(
        update(Sandbox)
        .where(Sandbox.namespace == sandbox["namespace"])
        .values(last_activity_at=idle_since)
    )
    db_session.commit()

    for action in ("LINK_LOSS_30S", "NACK_NEXT", "BATTERY_DRAIN"):
        response = visitor.client.sandbox.fault({"drone_id": drone, "action": action})
        assert response.status_code == 202, response.get_json()
        assert response.get_data() == b""

    assert sandboxes.control.faults == [
        (drone, {"kind": "LINK_LOSS", "duration_s": 30}),
        (drone, {"kind": "NACK_NEXT", "count": 1}),
        (drone, {"kind": "BATTERY_DRAIN", "factor": 20, "duration_s": 60}),
    ]
    db_session.expire_all()
    activity = db_session.scalar(
        select(Sandbox.last_activity_at).where(Sandbox.namespace == sandbox["namespace"])
    )
    assert activity is not None
    assert db_session.scalar(select(func.now() - activity)) < timedelta(minutes=1)
    entries = db_session.scalars(
        select(AuditEntry)
        .where(AuditEntry.action == "sandbox.fault", AuditEntry.actor_user_id == visitor.user.id)
        .order_by(AuditEntry.id)
    ).all()
    assert [(e.outcome, e.target_type, e.target_id) for e in entries] == [
        ("success", "drone", drone)
    ] * 3
    # The action only: no simulator kind, duration, factor or count.
    assert [{k: v for k, v in e.data.items() if k != "request_id"} for e in entries] == [
        {"action": "LINK_LOSS_30S"},
        {"action": "NACK_NEXT"},
        {"action": "BATTERY_DRAIN"},
    ]


def test_a_drone_outside_the_callers_running_sandbox_is_404(
    sandboxes: Sandboxes, make_actor: MakeActor, db_session: Session
) -> None:
    visitor, other = make_actor(Role.VISITOR), make_actor(Role.VISITOR)
    own = running(sandboxes, visitor)
    foreign = running(sandboxes, other)["drone_ids"][0]

    refused = visitor.client.sandbox.fault({"drone_id": foreign, "action": "NACK_NEXT"})
    assert refused.status_code == 404
    assert refused.get_json()["error"] == "not_found"
    assert foreign not in refused.get_data(as_text=True)
    # Their own drone, once the sandbox is no longer RUNNING (here: STOPPING), is 404 too.
    db_session.execute(
        update(Sandbox)
        .where(Sandbox.namespace == own["namespace"])
        .values(state=SandboxState.STOPPING)
    )
    db_session.commit()
    body = {"drone_id": own["drone_ids"][0], "action": "NACK_NEXT"}
    stopping = visitor.client.sandbox.fault(body)
    assert stopping.status_code == 404
    assert sandboxes.control.faults == []


def test_an_unknown_action_is_422_and_reaches_nothing(
    sandboxes: Sandboxes, make_actor: MakeActor
) -> None:
    visitor = make_actor(Role.VISITOR)
    drone = running(sandboxes, visitor)["drone_ids"][0]

    response = visitor.client.sandbox.fault({"drone_id": drone, "action": "GPS_DRIFT"})
    assert response.status_code == 422
    assert response.get_json()["error"] == "validation_failed"
    assert "action" in response.get_json()["fields"]
    assert sandboxes.control.faults == []


def test_six_faults_a_minute_per_sandbox_then_429_and_a_stop_clears_the_counter(
    sandboxes: Sandboxes, make_actor: MakeActor, stack: Stack
) -> None:
    visitor = make_actor(Role.VISITOR)
    sandbox = running(sandboxes, visitor)
    body = {"drone_id": sandbox["drone_ids"][0], "action": "NACK_NEXT"}

    for _ in range(6):
        assert visitor.client.sandbox.fault(body).status_code == 202
    limited = visitor.client.sandbox.fault(body)
    assert limited.status_code == 429
    assert limited.get_json()["error"] == "rate_limited"
    assert "Retry-After" in limited.headers
    assert len(sandboxes.control.faults) == 6

    client = redis.Redis.from_url(stack.redis_url)
    pattern = sandbox_limit_pattern(sandbox["namespace"])
    assert any(b":faults" in key for key in client.scan_iter(match=pattern))
    assert visitor.client.sandbox.stop().status_code == 202
    sandboxes.settle()
    assert not list(client.scan_iter(match=pattern))
    client.close()


def test_a_sandbox_rename_is_counted_with_its_other_mission_writes_and_ends_429(
    sandboxes: Sandboxes, make_actor: MakeActor
) -> None:
    visitor = make_actor(Role.VISITOR)
    sandbox = running(sandboxes, visitor)
    waypoints = [{"lat": 32.07, "lon": 34.8, "altitude_m": 30.0}]
    planned = visitor.client.mission.create(
        {"drone_id": sandbox["drone_ids"][0], "waypoints": waypoints}
    )
    assert planned.status_code == 201, planned.get_json()
    mission_id = planned.get_json()["mission"]["id"]

    statuses = [
        visitor.client.mission.rename(mission_id, f"Run {n}").status_code for n in range(25)
    ]

    # The creation spent one of the 20 writes a minute.
    assert statuses == [200] * 19 + [429] * 6
