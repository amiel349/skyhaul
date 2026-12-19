"""The ``alert.removed`` pushes of alert removal, and two removals of one alert at once, with
real PostgreSQL and Redis. A recorder captures the pushed events.

The list, the acknowledgement, the removals' answers, audit and rate limit moved to
services/api/tests/api/alerts in phase 4 of docs/architecture/test-architecture.md; the pushes
follow with the realtime domain, and the race stays here (a lock, not a request rule).
"""

from __future__ import annotations

import secrets
import threading
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from api_support.skyhaul_client import Actor
from skyhaul_api import events
from skyhaul_api.alerts.routes import BULK_CAP
from skyhaul_fleet_core.models import (
    Alert,
    AlertCode,
    AlertSeverity,
    AlertSource,
    AuditEntry,
    Drone,
)
from sqlalchemy import select, text
from sqlalchemy.orm import Session

pytestmark = [pytest.mark.integration, pytest.mark.timeout(120)]

# Alert text, as the ingestor stores it.
MESSAGE = f"alert-text-{secrets.token_hex(4)}"

type Pushed = list[tuple[str, dict[str, Any]]]


@pytest.fixture
def pushed(monkeypatch: pytest.MonkeyPatch) -> Pushed:
    """Every event the API pushes, instead of Redis."""
    seen: Pushed = []
    monkeypatch.setattr(events, "push", lambda event, data: seen.append((event, data)))
    return seen


@pytest.fixture
def make_drone(db_session: Session) -> Callable[[], str]:
    def make() -> str:
        drone_id = f"ar{secrets.token_hex(4)}-d001"
        db_session.add(Drone(id=drone_id, name="Test drone", home_lat=32.0, home_lon=34.8))
        db_session.commit()
        return drone_id

    return make


def add_alerts(db_session: Session, drone_id: str, specs: list[tuple[str, bool]]) -> list[str]:
    """One alert per ``(severity, cleared)``, newest first; returns their ids in that order."""
    now = datetime.now(UTC)
    rows = [
        Alert(
            drone_id=drone_id,
            code=AlertCode.LOW_BATTERY,
            severity=AlertSeverity(severity),
            message=MESSAGE,
            source=AlertSource.DRONE,
            raised_at=now - timedelta(seconds=index),
            cleared_at=now if cleared else None,
        )
        for index, (severity, cleared) in enumerate(specs)
    ]
    db_session.add_all(rows)
    db_session.commit()
    return [str(row.id) for row in rows]


def namespace_of(drone_id: str) -> str:
    return drone_id.split("-", 1)[0]


def audit(db_session: Session, actor: Actor, action: str) -> list[AuditEntry]:
    statement = select(AuditEntry).where(
        AuditEntry.actor_user_id == actor.user.id, AuditEntry.action == action
    )
    return list(db_session.scalars(statement))


def test_each_removal_pushes_one_alert_removed_and_a_removal_that_takes_nothing_pushes_nothing(
    dispatcher: Actor,
    db_session: Session,
    make_drone: Callable[[], str],
    pushed: Pushed,
) -> None:
    drone = make_drone()
    single, newest, older = add_alerts(db_session, drone, [("WARNING", False)] * 3)
    namespace = namespace_of(drone)

    assert dispatcher.client.alert.remove(single).status_code == 204
    assert dispatcher.client.alert.remove(single).status_code == 204
    criteria = {"drone_id": drone}
    dry_run = dispatcher.client.alert.remove_bulk({"filter": criteria, "dry_run": True})
    stale = dispatcher.client.alert.remove_bulk({"filter": criteria, "expected": 3})
    assert (dry_run.status_code, stale.status_code) == (200, 409)
    removed = dispatcher.client.alert.remove_bulk({"filter": criteria, "expected": 2})
    assert removed.get_json() == {"removed": 2, "capped": False}
    assert dispatcher.client.alert.remove_bulk({"filter": criteria}).status_code == 200

    assert pushed == [
        ("alert.removed", {"ids": [single], "namespace": namespace}),
        ("alert.removed", {"ids": [newest, older], "namespace": namespace}),
    ]


def test_a_capped_removal_pushes_only_the_500_alerts_it_removed(
    dispatcher: Actor,
    db_session: Session,
    make_drone: Callable[[], str],
    pushed: Pushed,
) -> None:
    drone = make_drone()
    ids = add_alerts(db_session, drone, [("WARNING", False)] * (BULK_CAP + 1))

    body = {"filter": {"drone_id": drone}, "expected": BULK_CAP}
    assert dispatcher.client.alert.remove_bulk(body).status_code == 200
    assert pushed == [("alert.removed", {"ids": ids[:BULK_CAP], "namespace": namespace_of(drone)})]


def wait_for_lock_waiters(session: Session, count: int, timeout_s: float = 10.0) -> None:
    """Until ``count`` lock requests wait (pg_locks is visible to every role)."""
    deadline = time.monotonic() + timeout_s
    query = text("SELECT count(*) FROM pg_locks WHERE NOT granted")
    while (session.scalar(query) or 0) < count:
        if time.monotonic() > deadline:
            raise AssertionError(f"timed out waiting for {count} lock waiters")
        time.sleep(0.02)


def test_two_removals_of_one_alert_at_once_write_one_audit_entry_and_send_one_event(
    dispatcher: Actor,
    db_session: Session,
    make_drone: Callable[[], str],
    pushed: Pushed,
) -> None:
    drone = make_drone()
    (alert_id,) = add_alerts(db_session, drone, [("WARNING", False)])
    statuses: list[int] = []

    def remove() -> None:
        response = dispatcher.client.independent().alert.remove(alert_id)
        statuses.append(response.status_code)

    threads = [threading.Thread(target=remove, name=f"remove-{n}") for n in range(2)]
    # Hold the row so both removals are inside their UPDATE before either can win.
    with Session(db_session.get_bind()) as holder:
        holder.execute(select(Alert.id).where(Alert.id == uuid.UUID(alert_id)).with_for_update())
        for thread in threads:
            thread.start()
        wait_for_lock_waiters(holder, 2)
        holder.rollback()
    for thread in threads:
        thread.join(timeout=10)
        assert not thread.is_alive()

    assert statuses == [204, 204]
    assert len(audit(db_session, dispatcher, "alert.remove")) == 1
    assert pushed == [("alert.removed", {"ids": [alert_id], "namespace": namespace_of(drone)})]
