"""Exercise alert removal through the API with real PostgreSQL and Redis.

The cases cover permissions, response bodies, persisted changes, audit entries,
and rate limits. A recorder captures emitted events for these tests.
"""

from __future__ import annotations

import json
import secrets
import threading
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from api_support.skyhaul_client import Actor, SkyhaulClient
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

# Alert text is data that must never reach the audit log.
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


def listed_alert_ids(actor: Actor, query: dict[str, str]) -> list[str]:
    response = actor.client.alert.list(query=query)
    assert response.status_code == 200, response.get_json()
    return [alert["id"] for alert in response.get_json()["items"]]


def audit(db_session: Session, actor: Actor, action: str) -> list[AuditEntry]:
    statement = select(AuditEntry).where(
        AuditEntry.actor_user_id == actor.user.id, AuditEntry.action == action
    )
    return list(db_session.scalars(statement))


def without_request_id(data: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in data.items() if key != "request_id"}


def test_a_removed_alert_is_gone_for_everyone_and_a_repeat_is_the_same_204_without_a_trace(
    api: SkyhaulClient,
    dispatcher: Actor,
    viewer: Actor,
    db_session: Session,
    make_drone: Callable[[], str],
    pushed: Pushed,
) -> None:
    drone = make_drone()
    alert_id, other = add_alerts(db_session, drone, [("WARNING", False), ("WARNING", False)])
    everything = {"filter": {}, "all": True}

    assert api.alert.remove(alert_id).status_code == 401
    assert api.alert.remove_bulk(everything).status_code == 401
    assert viewer.client.alert.remove(alert_id).status_code == 403
    assert viewer.client.alert.remove_bulk(everything).status_code == 403
    assert listed_alert_ids(viewer, {"drone_id": drone}) == [alert_id, other]

    first = dispatcher.client.alert.remove(alert_id)
    repeat = dispatcher.client.alert.remove(alert_id)
    assert (first.status_code, first.data, repeat.status_code) == (204, b"", 204)
    assert listed_alert_ids(viewer, {"drone_id": drone}) == [other]
    assert dispatcher.client.alert.acknowledge(alert_id).status_code == 404
    assert dispatcher.client.alert.remove(uuid.uuid4()).status_code == 404

    (entry,) = audit(db_session, dispatcher, "alert.remove")
    assert (entry.target_type, entry.target_id, entry.outcome) == ("alert", alert_id, "success")
    assert without_request_id(entry.data) == {"drone_id": drone, "code": "LOW_BATTERY"}
    assert pushed == [("alert.removed", {"ids": [alert_id], "namespace": namespace_of(drone)})]


def test_bulk_removal_takes_only_alerts_matching_every_field_and_audits_count_and_filter(
    admin: Actor,
    db_session: Session,
    make_drone: Callable[[], str],
    pushed: Pushed,
) -> None:
    drone, elsewhere = make_drone(), make_drone()
    newest, cleared, warning, oldest = add_alerts(
        db_session,
        drone,
        [("CRITICAL", False), ("CRITICAL", True), ("WARNING", False), ("CRITICAL", False)],
    )
    (other,) = add_alerts(db_session, elsewhere, [("CRITICAL", False)])
    criteria = {"drone_id": drone, "severity": "CRITICAL", "open": True}

    response = admin.client.alert.remove_bulk({"filter": criteria, "expected": 2})
    assert response.status_code == 200, response.get_json()
    assert response.get_json() == {"removed": 2, "capped": False}
    assert listed_alert_ids(admin, {"drone_id": drone}) == [cleared, warning]
    assert listed_alert_ids(admin, {"drone_id": elsewhere}) == [other]
    (entry,) = audit(db_session, admin, "alert.remove_bulk")
    assert entry.target_id is None
    assert without_request_id(entry.data) == {"count": 2, "capped": False, "filter": criteria}
    assert MESSAGE not in json.dumps(entry.data)
    assert pushed == [
        ("alert.removed", {"ids": [newest, oldest], "namespace": namespace_of(drone)})
    ]

    # Nothing left to match: removed 0, and no second audit entry or event.
    again = admin.client.alert.remove_bulk({"filter": criteria})
    assert again.get_json() == {"removed": 0, "capped": False}
    assert len(audit(db_session, admin, "alert.remove_bulk")) == 1
    assert len(pushed) == 1


def test_a_dry_run_counts_and_changes_nothing_and_a_stale_confirmation_is_409(
    dispatcher: Actor,
    db_session: Session,
    make_drone: Callable[[], str],
    pushed: Pushed,
) -> None:
    drone = make_drone()
    ids = add_alerts(db_session, drone, [("INFO", False)] * 3)
    criteria = {"drone_id": drone}

    preview = dispatcher.client.alert.remove_bulk({"filter": criteria, "dry_run": True})
    assert preview.get_json() == {"matched": 3, "capped": False}
    stale = dispatcher.client.alert.remove_bulk({"filter": criteria, "expected": 2})
    assert (stale.status_code, stale.get_json()["error"]) == (409, "alerts_changed")

    assert listed_alert_ids(dispatcher, {"drone_id": drone}) == ids
    assert audit(db_session, dispatcher, "alert.remove_bulk") == []
    assert pushed == []


def test_bulk_removal_caps_results_at_the_newest_500_alerts(
    dispatcher: Actor,
    db_session: Session,
    make_drone: Callable[[], str],
    pushed: Pushed,
) -> None:
    drone = make_drone()
    ids = add_alerts(db_session, drone, [("WARNING", False)] * (BULK_CAP + 1))
    criteria = {"drone_id": drone}

    preview = dispatcher.client.alert.remove_bulk({"filter": criteria, "dry_run": True})
    assert preview.get_json() == {"matched": BULK_CAP, "capped": True}
    body = {"filter": criteria, "expected": BULK_CAP}
    assert dispatcher.client.alert.remove_bulk(body).get_json() == {
        "removed": BULK_CAP,
        "capped": True,
    }
    assert listed_alert_ids(dispatcher, {"drone_id": drone}) == [ids[-1]]
    assert pushed == [("alert.removed", {"ids": ids[:BULK_CAP], "namespace": namespace_of(drone)})]


def test_the_list_filters_by_severity_with_open_drone_and_a_cursor_taken_before_a_removal(
    dispatcher: Actor,
    db_session: Session,
    make_drone: Callable[[], str],
) -> None:
    drone, elsewhere = make_drone(), make_drone()
    newest, _warning, older, _cleared, _oldest = add_alerts(
        db_session,
        drone,
        [
            ("CRITICAL", False),
            ("WARNING", False),
            ("CRITICAL", False),
            ("CRITICAL", True),
            ("CRITICAL", False),
        ],
    )
    add_alerts(db_session, elsewhere, [("CRITICAL", False)])
    query = {"severity": "CRITICAL", "open": "true", "drone_id": drone, "limit": "1"}

    first = dispatcher.client.alert.list(query=query).get_json()
    assert [alert["id"] for alert in first["items"]] == [newest]
    # The row the cursor points at is removed before the next page is read.
    assert dispatcher.client.alert.remove(newest).status_code == 204
    assert listed_alert_ids(dispatcher, {**query, "cursor": first["next_cursor"]}) == [older]
    bad = dispatcher.client.alert.list(query={"severity": "LOUD"})
    assert (bad.status_code, bad.get_json()["error"]) == (400, "bad_request")


def test_bulk_removal_answers_429_after_20_calls_a_minute_per_user(dispatcher: Actor) -> None:
    body = {"filter": {"drone_id": f"ar{secrets.token_hex(4)}-d001"}, "dry_run": True}
    statuses = [dispatcher.client.alert.remove_bulk(body).status_code for _ in range(21)]
    assert statuses == [200] * 20 + [429]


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
