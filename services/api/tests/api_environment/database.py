from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta

from skyhaul_fleet_core.models import AuditEntry, Command, Drone, RefreshToken, Sandbox, User
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session


class Database:
    """Postgres, as the owner: for test data, and for what the API does not show. A test reads
    it through a method with a name, so that no SQL stands in the test itself. A query that one
    test file needs is a helper in that file, on ``session()``."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @contextmanager
    def session(self) -> Iterator[Session]:
        with Session(self._engine, expire_on_commit=False) as session:
            yield session

    def user(self, user_id: str) -> User:
        with self.session() as db:
            return db.get_one(User, uuid.UUID(user_id))

    def update_user(self, user_id: str, **changes: object) -> None:
        """Change a user's row behind the API's back: ``update_user(id, is_active=False)``."""
        with self.session() as db:
            user = db.get_one(User, uuid.UUID(user_id))
            for column, value in changes.items():
                setattr(user, column, value)
            db.commit()

    def delete_user(self, user_id: str) -> None:
        """Delete a visitor's row behind the API's back, as the visitor prune does. The
        database refuses to delete any other user."""
        with self.session() as db:
            db.delete(db.get_one(User, uuid.UUID(user_id)))
            db.commit()

    def stored_sessions(self, user_id: str) -> list[RefreshToken]:
        """The user's sign-in sessions, the ended ones too."""
        with self.session() as db:
            statement = select(RefreshToken).where(RefreshToken.user_id == uuid.UUID(user_id))
            return list(db.scalars(statement))

    def last_audit_id(self) -> int:
        with self.session() as db:
            return db.scalar(select(func.coalesce(func.max(AuditEntry.id), 0))) or 0

    def audit_entries(
        self,
        *,
        action: str | None = None,
        actor_id: str | None = None,
        target_id: str | None = None,
        request_id: str | None = None,
        after_id: int = 0,
    ) -> list[AuditEntry]:
        """The audit entries that match, oldest first. Name an actor, a target, a request or
        an ``after_id``: the other tests of the run write entries too."""
        statement = select(AuditEntry).where(AuditEntry.id > after_id).order_by(AuditEntry.id)
        if action is not None:
            statement = statement.where(AuditEntry.action == action)
        if actor_id is not None:
            statement = statement.where(AuditEntry.actor_user_id == uuid.UUID(actor_id))
        if target_id is not None:
            statement = statement.where(AuditEntry.target_id == target_id)
        if request_id is not None:
            statement = statement.where(AuditEntry.data["request_id"].astext == request_id)
        with self.session() as db:
            return list(db.scalars(statement))

    def count_rows(self, model: type[Drone] | type[Command], namespace: str) -> int:
        """The rows of ``model`` in the namespace: a stop or a failed start must leave none."""
        with self.session() as db:
            query = select(func.count()).select_from(model).where(model.namespace == namespace)
            return db.scalar(query) or 0

    def sandbox_idle_time(self, namespace: str) -> timedelta:
        """How long ago the sandbox's last activity was, by the database's clock."""
        with self.session() as db:
            query = select(func.now() - Sandbox.last_activity_at).where(
                Sandbox.namespace == namespace
            )
            idle: timedelta = db.scalars(query).one()
            return idle
