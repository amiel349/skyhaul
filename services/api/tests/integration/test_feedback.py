"""Feedback on real Postgres and Redis (issue 230): any role sends it, nothing identifying is
stored, the limits hold, only the admin reads and deletes it, and a reaper pass purges old rows.

The database is shared by the whole session, so each test finds its own rows by a unique
marker in the message."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from api_support.skyhaul_client import Actor
from jsonschema import Draft202012Validator
from skyhaul_fleet_core.models import Feedback, Role
from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from .conftest import Sandboxes

pytestmark = pytest.mark.integration

CONTEXT = {
    "route": "fleet",
    "app_version": "1.4.0",
    "copilot_mode": "simple",
    "sandbox_state": "RUNNING",
}


def marker() -> str:
    return f"feedback-{uuid.uuid4().hex[:12]}"


def stored(db_session: Session, text: str) -> list[Feedback]:
    db_session.expire_all()
    return list(db_session.scalars(select(Feedback).where(Feedback.message.contains(text))))


@pytest.mark.parametrize("role", list(Role))
def test_any_role_stores_a_rating_and_a_message(
    role: Role, make_actor: Callable[[Role], Actor], db_session: Session
) -> None:
    sender, text = make_actor(role), marker()

    sent = sender.client.feedback.send({"rating": 4, "message": f"  {text}\nnice  "})

    assert sent.status_code == 201
    (row,) = stored(db_session, text)
    assert (row.rating, row.message, row.role) == (4, f"{text}\nnice", role.value)


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"message": "   "}, "message"),
        ({"rating": None, "message": None}, "message"),
        ({"message": "x" * 1001}, "message"),
        ({"rating": 6}, "rating"),
        ({"rating": 3, "context": {"copilot_mode": "gpt"}}, "context.copilot_mode"),
        ({"rating": 3, "user_id": "someone"}, "user_id"),
        ({"message": "a\x00b"}, "message"),
        ({"rating": 3, "context": {"route": "fleet\x00"}}, "context.route"),
    ],
)
def test_an_empty_or_invalid_feedback_is_refused_and_not_stored(
    body: dict[str, Any], field: str, dispatcher: Actor, db_session: Session
) -> None:
    before = db_session.scalar(select(Feedback.id).order_by(Feedback.created_at.desc()).limit(1))

    refused = dispatcher.client.feedback.send(body)

    assert refused.status_code == 422
    assert field in refused.get_json()["fields"]
    db_session.expire_all()
    after = db_session.scalar(select(Feedback.id).order_by(Feedback.created_at.desc()).limit(1))
    assert after == before


def test_the_row_keeps_the_context_and_nothing_that_identifies_the_sender(
    make_actor: Callable[[Role], Actor], db_session: Session, contract: dict[str, Any]
) -> None:
    visitor, text = make_actor(Role.VISITOR), marker()

    sent = visitor.client.feedback.send({"message": text, "context": CONTEXT})

    assert sent.status_code == 201
    schema = contract["components"]["schemas"]["Feedback"]
    Draft202012Validator({**schema, "components": contract["components"]}).validate(sent.get_json())
    (row,) = stored(db_session, text)
    assert (row.route, row.app_version, row.copilot_mode, row.sandbox_state) == tuple(
        CONTEXT.values()
    )
    columns = {column["name"] for column in inspect(db_session.get_bind()).get_columns("feedback")}
    assert columns == {
        "id",
        "created_at",
        "rating",
        "message",
        "role",
        "route",
        "app_version",
        "copilot_mode",
        "sandbox_state",
    }
    assert str(visitor.user.id) not in sent.get_data(as_text=True)


def test_a_user_sends_at_most_three_an_hour_and_an_ip_ten_a_day(
    make_actor: Callable[[Role], Actor],
) -> None:
    sender = make_actor(Role.VISITOR)
    own = [sender.client.feedback.send({"rating": 5}).status_code for _ in range(4)]
    office = {"REMOTE_ADDR": "198.51.100.23"}
    shared = [
        make_actor(Role.VISITOR).client.feedback.send({"rating": 5}, environ_base=office)
        for _ in range(11)
    ]

    assert own == [201, 201, 201, 429]
    assert [r.status_code for r in shared] == [201] * 10 + [429]
    assert shared[-1].get_json()["error"] == "rate_limited"
    assert "Retry-After" in shared[-1].headers


@pytest.mark.parametrize("role", [Role.VIEWER, Role.DISPATCHER, Role.VISITOR])
def test_only_the_admin_lists_and_deletes_feedback(
    role: Role, make_actor: Callable[[Role], Actor], admin: Actor, db_session: Session
) -> None:
    other, text = make_actor(role), marker()
    assert other.client.feedback.send({"message": text}).status_code == 201
    (row,) = stored(db_session, text)

    assert other.client.feedback.list().status_code == 403
    assert other.client.feedback.delete(row.id).status_code == 403
    listed = admin.client.feedback.list(query={"limit": 200}).get_json()["items"]
    assert any(item["message"] == text for item in listed)
    assert admin.client.feedback.delete(row.id).status_code == 204
    assert admin.client.feedback.delete(row.id).status_code == 404
    assert stored(db_session, text) == []


def test_a_reaper_pass_deletes_feedback_older_than_ninety_days(
    sandboxes: Sandboxes, db_session: Session
) -> None:
    now = datetime.now(UTC)
    old, recent = marker(), marker()
    db_session.add_all(
        [
            Feedback(message=old, role="visitor", created_at=now - timedelta(days=91)),
            Feedback(message=recent, role="visitor", created_at=now - timedelta(days=89)),
        ]
    )
    db_session.commit()

    assert sandboxes.reaper.run_once() is True

    assert (stored(db_session, old), len(stored(db_session, recent))) == ([], 1)
