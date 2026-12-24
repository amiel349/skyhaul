"""Feedback over HTTP (issue 230): any role sends it, nothing identifying is stored or answered,
the limits hold, and only the admin reads and deletes it. Moved from the integration folder in
phase 4 of docs/architecture/test-architecture.md; the 90-day purge is a reaper pass, which no
request reaches, and stays in integration (``test_sandbox_reaper.py``).

Tests with a visitor use the app with sandboxes on, the only one a visitor can start on. The
database is shared by the whole session, so each test finds its own rows by a unique message."""

from __future__ import annotations

import uuid
from http import HTTPStatus

import pytest
from api_environment.skyhaul import Skyhaul, SkyhaulWithSandboxes
from skyhaul_fleet_core.models import Feedback, Role
from sqlalchemy import inspect, select

from tests.client.client import SkyhaulApi

pytestmark = pytest.mark.integration

CONTEXT = {
    "route": "fleet",
    "app_version": "1.4.0",
    "copilot_mode": "simple",
    "sandbox_state": "RUNNING",
}
PER_USER_AN_HOUR = 3
# What the table may hold: no user id, email, address or token.
COLUMNS = {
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


def _unique_message() -> str:
    return f"feedback-{uuid.uuid4().hex[:12]}"


def _api_of_new_user(skyhaul: Skyhaul, role: Role) -> SkyhaulApi:
    """A new user of ``role``: a visit for a visitor, a sign-in for staff."""
    return skyhaul.new_visitor().api if role is Role.VISITOR else skyhaul.new_actor(role).api


def _rows_in_database(skyhaul: Skyhaul, message: str) -> list[Feedback]:
    with skyhaul.db.session() as db:
        return list(db.scalars(select(Feedback).where(Feedback.message.contains(message))))


def _table_columns(skyhaul: Skyhaul) -> set[str]:
    with skyhaul.db.session() as db:
        return {column["name"] for column in inspect(db.get_bind()).get_columns("feedback")}


def _newest_feedback_id(skyhaul: Skyhaul) -> uuid.UUID | None:
    with skyhaul.db.session() as db:
        return db.scalar(select(Feedback.id).order_by(Feedback.created_at.desc()).limit(1))


@pytest.mark.parametrize("role", list(Role))
def test_any_role_sends_feedback_and_it_is_stored(
    skyhaul_with_sandboxes: SkyhaulWithSandboxes, role: Role
) -> None:
    skyhaul, message = skyhaul_with_sandboxes, _unique_message()

    response = _api_of_new_user(skyhaul, role).feedback.send(
        {"rating": 4, "message": f"  {message}\nnice  "}
    )

    assert response.status_code == HTTPStatus.CREATED
    sent = response.data
    assert (sent.rating, sent.message, sent.role) == (4, f"{message}\nnice", role.value)
    (row,) = _rows_in_database(skyhaul, message)
    assert (row.rating, row.message, row.role) == (4, f"{message}\nnice", role.value)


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
def test_invalid_feedback_is_a_422_and_is_not_stored(
    skyhaul: Skyhaul, body: dict[str, object], field: str
) -> None:
    dispatcher = skyhaul.dispatcher
    before = _newest_feedback_id(skyhaul)

    response = dispatcher.api.feedback.send(body)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.error == "validation_failed"
    assert field in response.fields
    assert _newest_feedback_id(skyhaul) == before


def test_the_row_keeps_the_context_and_nothing_that_identifies_the_sender(
    skyhaul_with_sandboxes: SkyhaulWithSandboxes,
) -> None:
    skyhaul, message = skyhaul_with_sandboxes, _unique_message()

    visitor = skyhaul.new_visitor()

    # The answer's model allows no field the contract does not name (a user id, an email).
    sent = visitor.api.feedback.send({"message": message, "context": CONTEXT}).data

    assert sent.context.model_dump() == CONTEXT
    # Nor does any allowed field carry the sender's id.
    assert visitor.user.id not in sent.model_dump_json()
    (row,) = _rows_in_database(skyhaul, message)
    assert (row.route, row.app_version, row.copilot_mode, row.sandbox_state) == tuple(
        CONTEXT.values()
    )
    assert _table_columns(skyhaul) == COLUMNS


def test_a_user_sends_at_most_three_an_hour(skyhaul_with_sandboxes: SkyhaulWithSandboxes) -> None:
    sender = skyhaul_with_sandboxes.new_visitor().api
    for _ in range(PER_USER_AN_HOUR):
        assert sender.feedback.send({"rating": 5}).status_code == HTTPStatus.CREATED

    response = sender.feedback.send({"rating": 5})

    assert response.status_code == HTTPStatus.TOO_MANY_REQUESTS
    assert response.error == "rate_limited"
    assert "retry-after" in response.headers


def test_an_address_sends_at_most_ten_a_day_whoever_sends(skyhaul: Skyhaul) -> None:
    # Every user here is on 127.0.0.1. Each stays under their own three an hour, so the
    # eleventh is refused by the address's limit alone.
    for _ in range(3):
        sender = skyhaul.new_actor(Role.VIEWER).api
        for _ in range(3):
            assert sender.feedback.send({"rating": 5}).status_code == HTTPStatus.CREATED
    last = skyhaul.new_actor(Role.VIEWER).api
    assert last.feedback.send({"rating": 5}).status_code == HTTPStatus.CREATED  # the tenth

    response = last.feedback.send({"rating": 5})

    assert response.status_code == HTTPStatus.TOO_MANY_REQUESTS
    assert response.error == "rate_limited"
    assert "retry-after" in response.headers


@pytest.mark.parametrize("role", [Role.VIEWER, Role.DISPATCHER, Role.VISITOR])
def test_only_an_admin_may_list_or_delete_feedback(
    skyhaul_with_sandboxes: SkyhaulWithSandboxes, role: Role
) -> None:
    skyhaul, message = skyhaul_with_sandboxes, _unique_message()
    sender = _api_of_new_user(skyhaul, role)
    sent = sender.feedback.send({"message": message}).data

    listed = sender.feedback.list()
    deleted = sender.feedback.delete(sent.id)

    assert listed.status_code == HTTPStatus.FORBIDDEN
    assert listed.error == "forbidden"
    assert deleted.status_code == HTTPStatus.FORBIDDEN
    assert deleted.error == "forbidden"
    assert len(_rows_in_database(skyhaul, message)) == 1


def test_an_admin_lists_and_deletes_feedback(skyhaul: Skyhaul) -> None:
    admin = skyhaul.admin
    message = _unique_message()
    sent = admin.api.feedback.send({"message": message}).data

    assert sent in admin.api.feedback.list().data.items
    assert admin.api.feedback.delete(sent.id).status_code == HTTPStatus.NO_CONTENT

    assert admin.api.feedback.delete(sent.id).status_code == HTTPStatus.NOT_FOUND
    assert _rows_in_database(skyhaul, message) == []
