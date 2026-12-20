"""Pruning the visitors whose session is over (#84, ADR 0019): the ``skyhaul prune-visitors``
CLI command against real Postgres. The visitors and their sessions are written as rows, as
``POST /auth/visitor`` and sign-out leave them: this layer sends no request. Starting and ending
a visitor's session over HTTP is in services/api/tests/api/sandboxes/test_visitors.py (phase 4
of docs/architecture/test-architecture.md)."""

from __future__ import annotations

import secrets
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from flask import Flask
from skyhaul_api.auth.visitors import visitor_email
from skyhaul_fleet_core.models import (
    AuditEntry,
    Command,
    CommandStatus,
    Drone,
    RefreshToken,
    Role,
    User,
)
from sqlalchemy import func, select
from sqlalchemy.orm import Session

pytestmark = pytest.mark.integration

MakeUser = Callable[[Role], User]


def visitor(db: Session, *, expires_in: timedelta, revoked: bool = False) -> uuid.UUID:
    """A visitor with one session family, as ``POST /auth/visitor`` leaves it (and its audit
    entry): its refresh token ends ``expires_in`` from now, or was revoked by a sign-out (with
    the sign-out's audit entry)."""
    now = datetime.now(UTC)
    user = User(email=visitor_email(), password_hash=None, role=Role.VISITOR)
    db.add(user)
    db.flush()
    db.add(
        RefreshToken(
            user_id=user.id,
            family_id=uuid.uuid4(),
            token_hash=secrets.token_bytes(32),
            csrf_hash=secrets.token_bytes(32),
            issued_at=now,
            expires_at=now + expires_in,
            revoked_at=now if revoked else None,
        )
    )
    for action in ("auth.visitor", "auth.logout") if revoked else ("auth.visitor",):
        db.add(
            AuditEntry(
                actor_user_id=user.id,
                action=action,
                target_type="user",
                target_id=str(user.id),
                outcome="success",
            )
        )
    db.commit()
    return user.id


def test_prune_visitors_deletes_only_visitors_whose_session_is_over(
    api_app: Flask, make_user: MakeUser, db_session: Session
) -> None:
    session_left = timedelta(hours=2)  # a visitor's session (VISITOR_SESSION_TTL_S default)
    gone = timedelta(seconds=-1)
    live = visitor(db_session, expires_in=session_left)
    logged_out = visitor(db_session, expires_in=session_left, revoked=True)
    expired = visitor(db_session, expires_in=gone)
    # Dead, but a fleet row still points at it (the sandbox stop of #85 deletes those first).
    referenced = visitor(db_session, expires_in=gone)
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
