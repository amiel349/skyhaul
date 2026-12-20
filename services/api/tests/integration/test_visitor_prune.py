"""Pruning the visitors whose session is over (#84, ADR 0019): the ``skyhaul prune-visitors``
CLI command against real Postgres. The visitors are started over HTTP. Everything else of
visitor sessions is in services/api/tests/api/sandboxes/test_visitors.py (phase 4 of
docs/architecture/test-architecture.md)."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from api_support.fake_control import FakeControl
from api_support.skyhaul_client import SkyhaulClient
from flask import Flask
from skyhaul_fleet_core.models import (
    AuditEntry,
    Command,
    CommandStatus,
    Drone,
    RefreshToken,
    Role,
    User,
)
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session
from stack_support import Stack
from werkzeug.test import TestResponse

pytestmark = pytest.mark.integration

MakeUser = Callable[[Role], User]


@pytest.fixture
def client(stack: Stack, make_app: Callable[..., Flask]) -> Iterator[SkyhaulClient]:
    """A cookie-less client of an app with SANDBOX_ENABLED=true and a fake simulator."""
    control = FakeControl(stack.redis_url)
    app = make_app(stack.config(sandbox_enabled=True), sandbox_control=control)
    yield SkyhaulClient(app, use_cookies=False)
    control.close()


def cookie(response: TestResponse, name: str) -> str:
    header = next(h for h in response.headers.getlist("Set-Cookie") if h.startswith(f"{name}="))
    return header.split(";")[0].removeprefix(f"{name}=")


def started(response: TestResponse) -> dict[str, Any]:
    assert response.status_code == 201, response.get_json()
    body: dict[str, Any] = response.get_json()
    return body


def test_prune_visitors_deletes_only_visitors_whose_session_is_over(
    api_app: Flask, client: SkyhaulClient, make_user: MakeUser, db_session: Session
) -> None:
    def visitor() -> tuple[uuid.UUID, str, str]:
        body = started(response := client.auth.start_visitor())
        return (
            uuid.UUID(body["user"]["id"]),
            cookie(response, "skyhaul_refresh"),
            body["csrf_token"],
        )

    def expire(user_id: uuid.UUID) -> None:
        db_session.execute(
            update(RefreshToken)
            .where(RefreshToken.user_id == user_id)
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )

    live, _, _ = visitor()
    logged_out, token, csrf = visitor()
    assert client.auth.logout(token, csrf).status_code == 204
    expired, _, _ = visitor()
    expire(expired)
    # Dead, but a fleet row still points at it (the sandbox stop of #85 deletes those first).
    referenced, _, _ = visitor()
    expire(referenced)
    drone = f"prune{uuid.uuid4().hex[:8]}-d001"
    db_session.add(Drone(id=drone, name="Prune drone", home_lat=0, home_lon=0))
    db_session.flush()
    db_session.add(
        Command(
            id=uuid.uuid4(),
            drone_id=drone,
            type="LAND",
            payload={},
            correlation_id=uuid.uuid4(),
            status=CommandStatus.SENT,
            requested_by=referenced,
        )
    )
    staff = make_user(Role.VIEWER)  # commits; staff are never candidates

    result = api_app.test_cli_runner().invoke(args=["skyhaul", "prune-visitors"])
    assert result.exit_code == 0, result.output

    db_session.expire_all()
    candidates = [live, logged_out, expired, referenced, staff.id]
    remaining = set(db_session.scalars(select(User.id).where(User.id.in_(candidates))))
    assert remaining == {live, referenced, staff.id}
    tokens = select(func.count()).select_from(RefreshToken)
    assert db_session.scalar(tokens.where(RefreshToken.user_id.in_([logged_out, expired]))) == 0
    # Their audit entries stay; only the link to the deleted user is cleared.
    kept = db_session.scalars(
        select(AuditEntry).where(
            AuditEntry.action == "auth.visitor", AuditEntry.target_id == str(expired)
        )
    ).one()
    assert kept.actor_user_id is None
