"""Alert removal (#69, ADR 0020) through the Flask test client on real Postgres and Redis:
one test per acceptance criterion. Pushes are recorded by a fake ``events.push``; that
``alert.removed`` reaches the right sockets is in ``test_realtime.py`` and the room unit
tests. Viewer 403 on every gated route is also walked by the permission matrix.

Deferred to #19 (light test mode): bulk removal racing a concurrent insert, Redis down at
removal, Schemathesis on the new endpoints, a load test of bulk removal on a large table.
"""

from __future__ import annotations

import json
import secrets
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from flask import Flask
from flask.testing import FlaskClient
from skyhaul_api import events
from skyhaul_api.alerts.routes import BULK_CAP, removal_candidates
from skyhaul_fleet_core.models import (
    Alert,
    AlertCode,
    AlertSeverity,
    AlertSource,
    AuditEntry,
    Drone,
    Role,
    User,
)
from sqlalchemy import Select, create_engine, select, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from .conftest import Stack, bearer

pytestmark = [pytest.mark.integration, pytest.mark.timeout(120)]

REMOVE = "/api/v1/alerts/remove"
# Alert text is data that must never reach the audit log.
MESSAGE = f"alert-text-{secrets.token_hex(4)}"

type MakeUser = Callable[[Role], User]
type TokenFor = Callable[[User], str]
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


def listed(api: FlaskClient, token: str, query: str) -> list[str]:
    response = api.get(f"/api/v1/alerts?{query}", headers=bearer(token))
    assert response.status_code == 200, response.get_json()
    return [alert["id"] for alert in response.get_json()["items"]]


def audit(db_session: Session, user: User, action: str) -> list[AuditEntry]:
    statement = select(AuditEntry).where(
        AuditEntry.actor_user_id == user.id, AuditEntry.action == action
    )
    return list(db_session.scalars(statement))


def without_request_id(data: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in data.items() if key != "request_id"}


def test_a_removed_alert_is_gone_for_everyone_and_a_repeat_is_the_same_204_without_a_trace(
    api: FlaskClient,
    make_user: MakeUser,
    token_for: TokenFor,
    db_session: Session,
    make_drone: Callable[[], str],
    pushed: Pushed,
) -> None:
    drone = make_drone()
    alert_id, other = add_alerts(db_session, drone, [("WARNING", False), ("WARNING", False)])
    dispatcher = make_user(Role.DISPATCHER)
    token, viewer = token_for(dispatcher), token_for(make_user(Role.VIEWER))
    url = f"/api/v1/alerts/{alert_id}"
    everything = {"filter": {}, "all": True}

    assert api.delete(url).status_code == 401
    assert api.post(REMOVE, json=everything).status_code == 401
    assert api.delete(url, headers=bearer(viewer)).status_code == 403
    assert api.post(REMOVE, json=everything, headers=bearer(viewer)).status_code == 403
    assert listed(api, viewer, f"drone_id={drone}") == [alert_id, other]

    first = api.delete(url, headers=bearer(token))
    repeat = api.delete(url, headers=bearer(token))
    assert (first.status_code, first.data, repeat.status_code) == (204, b"", 204)
    assert listed(api, viewer, f"drone_id={drone}") == [other]
    assert api.post(f"{url}/ack", headers=bearer(token)).status_code == 404
    assert api.delete(f"/api/v1/alerts/{uuid.uuid4()}", headers=bearer(token)).status_code == 404

    (entry,) = audit(db_session, dispatcher, "alert.remove")
    assert (entry.target_type, entry.target_id, entry.outcome) == ("alert", alert_id, "success")
    assert without_request_id(entry.data) == {"drone_id": drone, "code": "LOW_BATTERY"}
    assert pushed == [("alert.removed", {"ids": [alert_id]})]


def test_bulk_removal_takes_only_alerts_matching_every_field_and_audits_count_and_filter(
    api: FlaskClient,
    make_user: MakeUser,
    token_for: TokenFor,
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
    admin = make_user(Role.ADMIN)
    token = token_for(admin)
    criteria = {"drone_id": drone, "severity": "CRITICAL", "open": True}

    response = api.post(REMOVE, json={"filter": criteria, "expected": 2}, headers=bearer(token))
    assert response.status_code == 200, response.get_json()
    assert response.get_json() == {"removed": 2, "capped": False}
    assert listed(api, token, f"drone_id={drone}") == [cleared, warning]
    assert listed(api, token, f"drone_id={elsewhere}") == [other]
    (entry,) = audit(db_session, admin, "alert.remove_bulk")
    assert entry.target_id is None
    assert without_request_id(entry.data) == {"count": 2, "capped": False, "filter": criteria}
    assert MESSAGE not in json.dumps(entry.data)
    assert pushed == [("alert.removed", {"ids": [newest, oldest]})]

    # Nothing left to match: removed 0, and no second audit entry or event.
    again = api.post(REMOVE, json={"filter": criteria}, headers=bearer(token))
    assert again.get_json() == {"removed": 0, "capped": False}
    assert len(audit(db_session, admin, "alert.remove_bulk")) == 1
    assert len(pushed) == 1


def test_a_dry_run_counts_and_changes_nothing_and_a_stale_confirmation_is_409(
    api: FlaskClient,
    make_user: MakeUser,
    token_for: TokenFor,
    db_session: Session,
    make_drone: Callable[[], str],
    pushed: Pushed,
) -> None:
    drone = make_drone()
    ids = add_alerts(db_session, drone, [("INFO", False)] * 3)
    dispatcher = make_user(Role.DISPATCHER)
    token = token_for(dispatcher)
    criteria = {"drone_id": drone}

    preview = api.post(REMOVE, json={"filter": criteria, "dry_run": True}, headers=bearer(token))
    assert preview.get_json() == {"matched": 3, "capped": False}
    stale = api.post(REMOVE, json={"filter": criteria, "expected": 2}, headers=bearer(token))
    assert (stale.status_code, stale.get_json()["error"]) == (409, "alerts_changed")

    assert listed(api, token, f"drone_id={drone}") == ids
    assert audit(db_session, dispatcher, "alert.remove_bulk") == []
    assert pushed == []


def _plan(db_session: Session, statement: Select[Any]) -> str:
    sql = statement.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    db_session.execute(text("SET LOCAL enable_seqscan = off"))
    plan = "\n".join(db_session.scalars(text(f"EXPLAIN {sql}")))
    db_session.rollback()
    return plan


def test_over_the_cap_only_the_newest_500_go_the_answer_says_capped_and_the_index_is_used(
    api: FlaskClient,
    make_user: MakeUser,
    token_for: TokenFor,
    db_session: Session,
    make_drone: Callable[[], str],
    pushed: Pushed,
) -> None:
    drone = make_drone()
    ids = add_alerts(db_session, drone, [("WARNING", False)] * (BULK_CAP + 1))
    token = token_for(make_user(Role.DISPATCHER))
    criteria = {"drone_id": drone}

    preview = api.post(REMOVE, json={"filter": criteria, "dry_run": True}, headers=bearer(token))
    assert preview.get_json() == {"matched": BULK_CAP, "capped": True}
    body = {"filter": criteria, "expected": BULK_CAP}
    assert api.post(REMOVE, json=body, headers=bearer(token)).get_json() == {
        "removed": BULK_CAP,
        "capped": True,
    }
    assert listed(api, token, f"drone_id={drone}") == [ids[-1]]
    assert pushed == [("alert.removed", {"ids": ids[:BULK_CAP]})]
    assert "ix_alerts_live_drone_id_raised_at" in _plan(db_session, removal_candidates(criteria))


def test_the_list_filters_by_severity_with_open_drone_and_a_cursor_taken_before_a_removal(
    api: FlaskClient,
    make_user: MakeUser,
    token_for: TokenFor,
    db_session: Session,
    make_drone: Callable[[], str],
    pushed: Pushed,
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
    token = token_for(make_user(Role.DISPATCHER))
    query = f"severity=CRITICAL&open=true&drone_id={drone}&limit=1"

    first = api.get(f"/api/v1/alerts?{query}", headers=bearer(token)).get_json()
    assert [alert["id"] for alert in first["items"]] == [newest]
    # The row the cursor points at is removed before the next page is read.
    assert api.delete(f"/api/v1/alerts/{newest}", headers=bearer(token)).status_code == 204
    assert listed(api, token, f"{query}&cursor={first['next_cursor']}") == [older]
    bad = api.get("/api/v1/alerts?severity=LOUD", headers=bearer(token))
    assert (bad.status_code, bad.get_json()["error"]) == (400, "bad_request")


def test_bulk_removal_answers_429_after_20_calls_a_minute_per_user(
    api: FlaskClient, make_user: MakeUser, token_for: TokenFor
) -> None:
    token = token_for(make_user(Role.DISPATCHER))
    body = {"filter": {"drone_id": f"ar{secrets.token_hex(4)}-d001"}, "dry_run": True}
    statuses = [api.post(REMOVE, json=body, headers=bearer(token)).status_code for _ in range(21)]
    assert statuses == [200] * 20 + [429]


@pytest.fixture
def owner_engine(stack: Stack) -> Iterator[Any]:
    engine = create_engine(stack.database_url)
    yield engine
    engine.dispose()


def wait_for_lock_waiters(session: Session, count: int, timeout_s: float = 10.0) -> None:
    """Until ``count`` lock requests wait (pg_locks is visible to every role)."""
    deadline = time.monotonic() + timeout_s
    query = text("SELECT count(*) FROM pg_locks WHERE NOT granted")
    while (session.scalar(query) or 0) < count:
        if time.monotonic() > deadline:
            raise AssertionError(f"timed out waiting for {count} lock waiters")
        time.sleep(0.02)


def test_two_removals_of_one_alert_at_once_write_one_audit_entry_and_send_one_event(
    api_app: Flask,
    make_user: MakeUser,
    token_for: TokenFor,
    db_session: Session,
    make_drone: Callable[[], str],
    owner_engine: Any,
    pushed: Pushed,
) -> None:
    (alert_id,) = add_alerts(db_session, make_drone(), [("WARNING", False)])
    dispatcher = make_user(Role.DISPATCHER)
    token = token_for(dispatcher)
    statuses: list[int] = []

    def remove() -> None:
        response = api_app.test_client().delete(f"/api/v1/alerts/{alert_id}", headers=bearer(token))
        statuses.append(response.status_code)

    threads = [threading.Thread(target=remove, name=f"remove-{n}") for n in range(2)]
    # Hold the row so both removals are inside their UPDATE before either can win.
    with Session(owner_engine) as holder:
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
    assert pushed == [("alert.removed", {"ids": [alert_id]})]
