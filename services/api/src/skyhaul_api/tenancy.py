"""Namespace scoping (ADR 0019): the one choke point for ``drones``, ``missions``, ``alerts``
and ``commands``.

Every route and service query of those tables is built here.

- A visitor gets ``WHERE namespace = :ns``, or ``WHERE false`` when it has no namespace: the
  branch is on the role, never on ``namespace is None``, so a visitor without a sandbox sees
  nothing instead of everything.
- Staff (admin, dispatcher, viewer) get every namespace except the sandbox ones (the reserved
  ``sb`` prefix), plus their own sandbox's namespace when they have one (only an admin can,
  #111): ``WHERE namespace NOT LIKE 'sb%' OR namespace = :own``. No staff member ever sees
  another user's sandbox.

Lookups by id use the same filter, so another sandbox's row is 404, never 403. System paths
(the ingestor, the link watchdog, the sandbox manager's purge, the reaper, pruning) do not go
through here and still reach every namespace.

``tests/unit/test_tenancy_units.py`` fails the build when a fleet module queries these tables
anywhere but here.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Final, overload

from psycopg.errors import DeadlockDetected
from skyhaul_fleet_core.missions import live_alerts, live_missions
from skyhaul_fleet_core.models import (
    LIVE_SANDBOX_STATES,
    Alert,
    Command,
    Drone,
    Mission,
    MissionEvent,
    Role,
    Sandbox,
    User,
)
from skyhaul_fleet_core.namespaces import SANDBOX_NAMESPACE_RE, SANDBOX_PREFIX
from sqlalchemy import (
    ColumnElement,
    Select,
    SQLColumnExpression,
    Table,
    Update,
    delete,
    exists,
    false,
    or_,
    select,
    update,
)
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from skyhaul_api.auth.permissions import Permission, has_permission
from skyhaul_api.database import db
from skyhaul_api.errors import ApiError

PURGE_ATTEMPTS: Final = 4
PURGE_PAUSE_S: Final = 0.1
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
    """The caller of one request, built once by the auth guard. ``namespace`` is the
    namespace of the caller's own live sandbox, set only for a ``sandbox:use`` holder (a
    visitor, or an admin since #111), and comes from the database, never from the token."""

    user: User
    namespace: str | None = None

    @property
    def role(self) -> Role:
        return self.user.role


def is_staff(role: Role) -> bool:
    return role in STAFF_ROLES


def visitor_namespace(user_id: uuid.UUID) -> str | None:
    """The namespace of the user's non-terminal sandbox (STARTING, RUNNING or STOPPING),
    read in the current request's session; ``None`` when there is none."""
    return live_namespaces(db(), [user_id]).get(user_id)


def live_namespaces(session: Session, user_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, str]:
    """User id to the namespace of their non-terminal sandbox (at most one each, by the
    partial unique index). Users without one are absent."""
    wanted = list(user_ids)
    if not wanted:
        return {}
    rows = session.execute(
        select(Sandbox.user_id, Sandbox.namespace).where(
            Sandbox.user_id.in_(wanted), Sandbox.state.in_(LIVE_SANDBOX_STATES)
        )
    )
    return {user_id: namespace for user_id, namespace in rows}


def principal_for(user: User) -> Principal:
    if has_permission(user.role, Permission.SANDBOX_USE):
        return Principal(user, visitor_namespace(user.id))
    return Principal(user)


# Variadic: a Select is generic over its columns (SQLAlchemy 2.1), so one signature keeps the exact
# type of a one-model select and of a select of several columns alike.
@overload
def scoped[*Ts](statement: Select[*Ts], principal: Principal) -> Select[*Ts]: ...
@overload
def scoped(statement: Update, principal: Principal) -> Update: ...
def scoped(statement: Any, principal: Principal) -> Any:
    """``statement`` limited to what ``principal`` may see. A statement on no namespaced
    table is a programming error (TypeError), for staff too."""
    tables = _tenant_tables(statement)
    if is_staff(principal.role):
        for table in tables:
            statement = statement.where(_staff_view(table.c.namespace, principal.namespace))
        return statement
    if principal.namespace is None:
        return statement.where(false())
    for table in tables:
        statement = statement.where(table.c.namespace == principal.namespace)
    return statement


def _staff_view(column: ColumnElement[str], own: str | None) -> ColumnElement[bool]:
    """Every namespace but the sandbox ones, and the caller's own sandbox if any."""
    outside_sandboxes = ~column.startswith(SANDBOX_PREFIX)
    return outside_sandboxes if own is None else or_(outside_sandboxes, column == own)


def scoped_select[M: (Drone, Mission, Alert, Command)](
    model: type[M], principal: Principal
) -> Select[M]:
    """Every row of ``model`` the principal may see, soft-deleted and removed rows included."""
    return scoped(select(model), principal)


def scoped_live_missions(principal: Principal) -> Select[Mission]:
    """The principal's missions that are not removed (ADR 0023)."""
    return scoped(live_missions(), principal)


def scoped_live_mission_events(principal: Principal) -> Select[*tuple[Any, ...]]:
    """Events of the principal's missions that are not removed (ADR 0023): one row per event
    (``id``, ``mission_id``, ``ts``, ``kind``, ``data``) with its mission's ``mission_name``,
    ``drone_id`` and ``namespace``. Scoped on the mission, which holds the namespace."""
    statement = live_missions().with_only_columns(
        MissionEvent.id,
        MissionEvent.mission_id,
        MissionEvent.ts,
        MissionEvent.kind,
        MissionEvent.data,
        Mission.name.label("mission_name"),
        Mission.drone_id,
        Mission.namespace,
    )
    return scoped(statement.where(MissionEvent.mission_id == Mission.id), principal)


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
        exists(
            select(Mission.id).where(
                or_(Mission.created_by == user_id, Mission.deleted_by == user_id)
            )
        ),
        exists(select(Command.id).where(Command.requested_by == user_id)),
        exists(
            select(Alert.id).where(
                or_(Alert.acknowledged_by == user_id, Alert.deleted_by == user_id)
            )
        ),
    )


def purge_sandbox(sessions: sessionmaker[Session], namespace: str) -> int:
    """``purge_namespace`` in its own transaction, tried again when Postgres ends it to break
    a deadlock with the ingestor. The pause lets the ingestor's transaction finish."""
    for _ in range(PURGE_ATTEMPTS - 1):
        try:
            with sessions.begin() as session:
                return purge_namespace(session, namespace)
        except OperationalError as exc:
            if not isinstance(exc.orig, DeadlockDetected):
                raise
        time.sleep(PURGE_PAUSE_S)
    with sessions.begin() as session:
        return purge_namespace(session, namespace)


def purge_namespace(session: Session, namespace: str) -> int:
    """Delete every row of a sandbox namespace (the sandbox stop, ADR 0019): mission events,
    commands, alerts, missions, drones, in foreign-key order. Not a principal's view: only
    the sandbox manager calls it, and only with a sandbox namespace (the database refuses any
    other for the API role too). Idempotent. The caller commits. Returns the drones deleted.

    It locks the rows first (#319): the ingestor may still store what the old run's drones
    sent, and a row it adds after its table was emptied would fail the delete of its mission
    or drone. The locks wait for such a writer and hold off the next, whose insert then fails
    its foreign key. The two can still deadlock, whatever the order here: a flush of the
    ingestor locks rows in the order its messages came. ``purge_sandbox`` retries that."""
    if not SANDBOX_NAMESPACE_RE.fullmatch(namespace):
        raise ValueError("not a sandbox namespace")
    for model in (Command, Mission, Drone):
        rows = select(model.id).where(model.namespace == namespace).order_by(model.id)
        session.execute(rows.with_for_update())
    missions = select(Mission.id).where(Mission.namespace == namespace)
    session.execute(delete(MissionEvent).where(MissionEvent.mission_id.in_(missions)))
    session.execute(delete(Command).where(Command.namespace == namespace))
    session.execute(delete(Alert).where(Alert.namespace == namespace))
    session.execute(delete(Mission).where(Mission.namespace == namespace))
    result = session.execute(delete(Drone).where(Drone.namespace == namespace))
    return int(getattr(result, "rowcount", 0))


def not_found(model: type[Any]) -> ApiError:
    return ApiError(404, "not_found", f"The {_NAMES[model]} does not exist.")


def _tenant_tables(statement: Select[Any] | Update) -> list[Table]:
    froms = [statement.table] if isinstance(statement, Update) else statement.get_final_froms()
    tables = [t for t in froms if isinstance(t, Table) and t in _TENANT_TABLES]
    if not tables:
        raise TypeError("scoped() needs a statement on drones, missions, alerts or commands")
    return tables
