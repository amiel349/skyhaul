"""Namespace scoping (ADR 0019): the one choke point for ``drones``, ``missions``, ``alerts``
and ``commands``.

Every route and service query of those tables is built here. A staff principal (admin,
dispatcher, viewer) gets the query unchanged and sees every namespace. Any other role (the
visitor) gets ``WHERE namespace = :ns``, or ``WHERE false`` when it has no namespace: the
branch is on the role, never on ``namespace is None``, so a visitor without a sandbox sees
nothing instead of everything. Lookups by id use the same filter, so another namespace's row
is 404, never 403.

``tests/test_tenancy_units.py`` fails the build when a fleet module queries these tables
anywhere but here.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Final, overload

from skyhaul_fleet_core.missions import live_alerts
from skyhaul_fleet_core.models import Alert, Command, Drone, Mission, Role, User
from sqlalchemy import (
    ColumnElement,
    Select,
    SQLColumnExpression,
    Table,
    Update,
    exists,
    false,
    or_,
    select,
    update,
)
from sqlalchemy.orm import Session

from skyhaul_api.errors import ApiError

STAFF_ROLES: Final = frozenset({Role.ADMIN, Role.DISPATCHER, Role.VIEWER})

_NAMES: Final[dict[type[Any], str]] = {
    Drone: "drone",
    Mission: "mission",
    Alert: "alert",
    Command: "command",
}
_TENANT_TABLES: Final = frozenset(model.__table__ for model in _NAMES)


@dataclass(frozen=True)
class Principal:
    """The caller of one request, built once by the auth guard. ``namespace`` is only ever
    set for a visitor, and comes from the database, never from the token."""

    user: User
    namespace: str | None = None

    @property
    def role(self) -> Role:
        return self.user.role


def is_staff(role: Role) -> bool:
    return role in STAFF_ROLES


def visitor_namespace(user_id: uuid.UUID) -> str | None:
    """The namespace of the visitor's active sandbox. There is no ``sandboxes`` table until
    the sandbox manager (#85) implements this, so no visitor has a namespace yet."""
    del user_id
    return None


def principal_for(user: User) -> Principal:
    if is_staff(user.role):
        return Principal(user)
    return Principal(user, visitor_namespace(user.id))


@overload
def scoped[T](statement: Select[T], principal: Principal) -> Select[T]: ...
@overload
def scoped(statement: Update, principal: Principal) -> Update: ...
def scoped(statement: Any, principal: Principal) -> Any:
    """``statement`` limited to what ``principal`` may see. A statement on no namespaced
    table is a programming error (TypeError), for staff too."""
    tables = _tenant_tables(statement)
    if is_staff(principal.role):
        return statement
    if principal.namespace is None:
        return statement.where(false())
    for table in tables:
        statement = statement.where(table.c.namespace == principal.namespace)
    return statement


def scoped_select[M: (Drone, Mission, Alert, Command)](
    model: type[M], principal: Principal
) -> Select[M]:
    """Every row of ``model`` the principal may see, soft-deleted and removed rows included."""
    return scoped(select(model), principal)


def scoped_live_alerts(principal: Principal) -> Select[Alert]:
    """The principal's alerts that are not removed (ADR 0020)."""
    return scoped(live_alerts(), principal)


def scoped_update(model: type[Alert] | type[Mission], principal: Principal) -> Update:
    return scoped(update(model), principal)


def find_scoped[M: (Drone, Mission, Alert, Command)](
    session: Session, model: type[M], row_id: str | uuid.UUID, principal: Principal
) -> M | None:
    """The row with this id if the principal may see it (soft-deleted and removed rows too)."""
    return session.scalar(scoped_select(model, principal).where(model.id == row_id))


def get_scoped_or_404[M: (Drone, Mission, Alert, Command)](
    session: Session, model: type[M], row_id: str | uuid.UUID, principal: Principal
) -> M:
    row = find_scoped(session, model, row_id, principal)
    if row is None:
        raise not_found(model)
    return row


def referenced_by_fleet_rows(user_id: SQLColumnExpression[uuid.UUID]) -> ColumnElement[bool]:
    """True while a mission, command or alert of any namespace points at this user. Not a
    principal's view: pruning visitors (``auth.visitors.prune``) uses it to leave alone a
    user the foreign keys still need. Nothing of these rows is read or returned."""
    return or_(
        exists(select(Mission.id).where(Mission.created_by == user_id)),
        exists(select(Command.id).where(Command.requested_by == user_id)),
        exists(
            select(Alert.id).where(
                or_(Alert.acknowledged_by == user_id, Alert.deleted_by == user_id)
            )
        ),
    )


def not_found(model: type[Any]) -> ApiError:
    return ApiError(404, "not_found", f"The {_NAMES[model]} does not exist.")


def _tenant_tables(statement: Select[Any] | Update) -> list[Table]:
    froms = [statement.table] if isinstance(statement, Update) else statement.get_final_froms()
    tables = [t for t in froms if isinstance(t, Table) and t in _TENANT_TABLES]
    if not tables:
        raise TypeError("scoped() needs a statement on drones, missions, alerts or commands")
    return tables
