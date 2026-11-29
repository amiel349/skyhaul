"""Visitor users of the public demo (ADR 0019): created by ``POST /auth/visitor``, deleted by
``flask skyhaul prune-visitors`` once their session is over.

A visitor has the role ``visitor``, a synthetic address ``visitor-<uuid>@visitor.invalid``
(``.invalid`` is reserved, RFC 2606, so it is never a real mailbox) and no password: it can
never sign in with one. The functions never commit; the caller commits with its audit entry.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Final

from skyhaul_fleet_core.models import RefreshToken, Role, User
from sqlalchemy import ColumnElement, delete, exists, select
from sqlalchemy.orm import Session

from skyhaul_api.tenancy import referenced_by_fleet_rows

VISITOR_DOMAIN: Final = "visitor.invalid"


def visitor_email() -> str:
    return f"visitor-{uuid.uuid4()}@{VISITOR_DOMAIN}"


def create(session: Session) -> User:
    """A new visitor user, flushed so it has an id."""
    user = User(email=visitor_email(), password_hash=None, role=Role.VISITOR)
    session.add(user)
    session.flush()
    return user


def prune(session: Session, now: datetime) -> int:
    """Delete visitors with no live session family, and nothing else that still points at them
    (missions, commands, alerts: the sandbox stop of #85 deletes those first). Their refresh
    tokens go with the cascade; their audit entries stay, with ``actor_user_id`` cleared.
    Returns the number of users deleted.

    TODO(#85): also keep visitors that still have a non-terminal sandbox.
    """
    result = session.execute(
        delete(User)
        .where(
            User.role == Role.VISITOR,
            ~_has_live_family(now),
            ~referenced_by_fleet_rows(User.id),
        )
        .execution_options(synchronize_session=False)
    )
    return int(getattr(result, "rowcount", 0))


def _has_live_family(now: datetime) -> ColumnElement[bool]:
    return exists(
        select(RefreshToken.id).where(
            RefreshToken.user_id == User.id,
            RefreshToken.revoked_at.is_(None),
            RefreshToken.expires_at > now,
        )
    )
