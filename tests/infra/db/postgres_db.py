"""Named, read-only Postgres queries, to verify what the API does not show.

The session is read-only (``default_transaction_read_only``), and the role is the API's,
which has no DELETE or TRUNCATE. Tests call named queries and never write SQL. A query that
must write would get its own session and a comment saying why (none exists today).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final, LiteralString

import psycopg
from psycopg.rows import DictRow, dict_row

from tests.infra.artifacts.framework_log import FrameworkLog
from tests.infra.artifacts.redaction import Secret

Connection = psycopg.Connection[DictRow]


class DbError(Exception):
    """A query failed. The message names the query, never the connection string."""


@dataclass(frozen=True)
class DroneRow:
    id: str
    name: str
    namespace: str
    deleted: bool


@dataclass(frozen=True)
class CommandRow:
    status: str
    correlation_id: str
    requested_by: str


@dataclass(frozen=True)
class MissionRow:
    state: str
    deleted: bool


@dataclass(frozen=True)
class AuditRow:
    action: str
    outcome: str
    actor_user_id: str | None
    request_id: str | None


@dataclass(frozen=True)
class NamespaceRows:
    """How many rows a namespace owns in the tables that hold a simulation's data, deleted
    ones included."""

    drones: int
    missions: int
    commands: int
    alerts: int


@dataclass(frozen=True)
class SandboxRow:
    state: str
    drone_count: int


_DRONE: Final = """
    SELECT id, name, namespace, deleted_at IS NOT NULL AS deleted FROM drones WHERE id = %s
"""
_LIVE_DRONES: Final = """
    SELECT id FROM drones WHERE namespace = %s AND deleted_at IS NULL ORDER BY id
"""
_NAMESPACE_ROWS: Final = """
    SELECT
        (SELECT count(*) FROM drones WHERE namespace = n.name) AS drones,
        (SELECT count(*) FROM missions WHERE namespace = n.name) AS missions,
        (SELECT count(*) FROM commands WHERE namespace = n.name) AS commands,
        (SELECT count(*) FROM alerts WHERE namespace = n.name) AS alerts
    FROM (SELECT %s::text AS name) AS n
"""
_SANDBOX: Final = """
    SELECT state::text, drone_count FROM sandboxes WHERE namespace = %s
"""
_COMMAND: Final = """
    SELECT status::text, correlation_id::text, requested_by::text FROM commands WHERE id = %s
"""
_MISSION: Final = """
    SELECT state::text, deleted_at IS NOT NULL AS deleted FROM missions WHERE id = %s
"""
_COMMAND_AUDIT: Final = """
    SELECT action, outcome, actor_user_id::text, data->>'request_id' AS request_id
    FROM audit_log WHERE target_type = 'command' AND target_id = %s ORDER BY id
"""
_REFRESH_REFUSAL: Final = """
    SELECT data->>'reason' AS reason FROM audit_log
    WHERE action = 'auth.refresh' AND outcome = 'failure' AND data->>'request_id' = %s
"""


def read_only_connector(url: Secret, timeout: float) -> Callable[[], Connection]:
    def connect() -> Connection:
        options = f"-c default_transaction_read_only=on -c statement_timeout={int(timeout * 1000)}"
        # autocommit: each query sees the latest commit, and no transaction is left open.
        return psycopg.connect(
            url.reveal(),
            autocommit=True,
            connect_timeout=max(1, int(timeout)),
            options=options,
            row_factory=dict_row,
        )

    return connect


class PostgresDb:
    def __init__(self, connect: Callable[[], Connection], log: FrameworkLog) -> None:
        self._connect = connect
        self._log = log
        self._connection: Connection | None = None

    def drone(self, drone_id: str) -> DroneRow | None:
        rows = self._query("drone", _DRONE, drone_id)
        return DroneRow(**rows[0]) if rows else None

    def live_drone_ids(self, namespace: str) -> tuple[str, ...]:
        """The namespace's drones that are not soft-deleted (namespace cleanup)."""
        return tuple(row["id"] for row in self._query("live_drone_ids", _LIVE_DRONES, namespace))

    def namespace_rows(self, namespace: str) -> NamespaceRows:
        """What a namespace still owns: every row counts, soft-deleted ones too. All zero
        for a namespace that never existed, so check that data existed first."""
        (row,) = self._query("namespace_rows", _NAMESPACE_ROWS, namespace)
        return NamespaceRows(**row)

    def sandbox(self, namespace: str) -> SandboxRow | None:
        """The simulation's own row. It stays, in a final state, after the simulation ends."""
        rows = self._query("sandbox", _SANDBOX, namespace)
        return SandboxRow(**rows[0]) if rows else None

    def command(self, command_id: str) -> CommandRow | None:
        rows = self._query("command", _COMMAND, command_id)
        return CommandRow(**rows[0]) if rows else None

    def mission(self, mission_id: str) -> MissionRow | None:
        """A mission's row, soft-deleted or not: the API never returns a deleted one."""
        rows = self._query("mission", _MISSION, mission_id)
        return MissionRow(**rows[0]) if rows else None

    def command_audit(self, command_id: str) -> tuple[AuditRow, ...]:
        rows = self._query("command_audit", _COMMAND_AUDIT, command_id)
        return tuple(AuditRow(**row) for row in rows)

    def refresh_refusal_reason(self, request_id: str) -> str | None:
        """Why the server refused a session refresh: only its audit log says."""
        rows = self._query("refresh_refusal_reason", _REFRESH_REFUSAL, request_id)
        return str(rows[0]["reason"]) if rows else None

    def close(self) -> None:
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    def _query(self, name: str, statement: LiteralString, value: str) -> list[dict[str, Any]]:
        try:
            if self._connection is None or self._connection.closed:
                self._connection = self._connect()
            rows = self._connection.execute(statement, (value,)).fetchall()
        except psycopg.Error as exc:
            # `from None`: psycopg's frames hold the connection string.
            raise DbError(f"query {name} failed: {type(exc).__name__}") from None
        self._log.record("postgres", query=name, argument=value, rows=len(rows))
        return rows
