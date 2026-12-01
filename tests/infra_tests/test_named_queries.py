"""The named database queries a test uses to see what a simulation left behind: read-only,
and exactly the rows and keys of the namespace asked about."""

from __future__ import annotations

import fnmatch
import re
from typing import Any

import pytest

from tests.infra.artifacts.framework_log import FrameworkLog
from tests.infra.artifacts.redaction import Redactor
from tests.infra.db import postgres_db
from tests.infra.db.postgres_db import NamespaceRows, PostgresDb, SandboxRow
from tests.infra.db.redis_db import RedisDb, SandboxKeys


class FakeConnection:
    """Answers every statement with the rows it was given, and keeps what it was asked."""

    closed = False

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows
        self.executed: list[tuple[str, tuple[object, ...]]] = []

    def execute(self, statement: str, params: tuple[object, ...]) -> FakeConnection:
        self.executed.append((statement, params))
        return self

    def fetchall(self) -> list[dict[str, Any]]:
        return self.rows

    def close(self) -> None:
        self.closed = True


def _database(rows: list[dict[str, Any]]) -> tuple[PostgresDb, FakeConnection]:
    connection = FakeConnection(rows)
    log = FrameworkLog(Redactor())
    return PostgresDb(lambda: connection, log), connection  # type: ignore[arg-type,return-value]


def test_a_namespaces_rows_are_counted_in_one_statement_for_that_namespace() -> None:
    counts = {"drones": 1, "missions": 2, "commands": 3, "alerts": 0}
    database, connection = _database([counts])

    found = database.namespace_rows("sbabc")

    assert found == NamespaceRows(drones=1, missions=2, commands=3, alerts=0)
    ((statement, params),) = connection.executed
    assert params == ("sbabc",)
    for table in ("drones", "missions", "commands", "alerts"):
        assert re.search(rf"FROM {table} WHERE namespace = ", statement)
    # Soft-deleted rows count too: a namespace is empty only when nothing is left.
    assert "deleted_at" not in statement


def test_a_sandbox_row_is_found_by_its_namespace_and_none_when_there_is_none() -> None:
    database, connection = _database([{"state": "STOPPED", "drone_count": 1}])

    assert database.sandbox("sbabc") == SandboxRow(state="STOPPED", drone_count=1)
    assert connection.executed[0][1] == ("sbabc",)
    assert _database([])[0].sandbox("sbabc") is None


def test_every_named_statement_only_reads() -> None:
    statements = {
        name: value
        for name, value in vars(postgres_db).items()
        if re.fullmatch(r"_[A-Z_]+", name) and isinstance(value, str)
    }

    assert {"_NAMESPACE_ROWS", "_SANDBOX", "_DRONE", "_COMMAND"} <= set(statements)
    for name, statement in statements.items():
        assert statement.strip().upper().startswith("SELECT"), name
        assert not re.search(
            r"\b(INSERT|UPDATE|DELETE|DROP|TRUNCATE|ALTER|CREATE)\b", statement, re.I
        )


class FakeRedis:
    """Only what a read-only query may call. Anything else is an AttributeError."""

    def __init__(self, keys: list[str]) -> None:
        self._keys = keys
        self.patterns: list[str] = []

    def scan_iter(self, match: str) -> list[bytes]:
        self.patterns.append(match)
        return [key.encode() for key in self._keys if fnmatch.fnmatchcase(key, match)]


def test_the_keys_of_a_sandbox_are_its_drone_states_and_its_limiter_buckets_only() -> None:
    client = FakeRedis(
        [
            "drone:sbabcd234567-d001",
            "drone:sbabcd234567-d002",
            "drone:sbxyzw765432-d001",  # another simulation
            "drone:e1w0n1-d901",  # a staff namespace
            "LIMITER/rl:sbx:sbabcd234567:faults/6/1/minute",
            "LIMITER/rl:sbx:sbxyzw765432:faults/6/1/minute",
            "LIMITER/other",
        ]
    )
    redis_db = RedisDb(client, FrameworkLog(Redactor()))  # type: ignore[arg-type]

    found = redis_db.sandbox_keys("sbabcd234567")

    assert found == SandboxKeys(
        drone_state=("drone:sbabcd234567-d001", "drone:sbabcd234567-d002"),
        limiter=("LIMITER/rl:sbx:sbabcd234567:faults/6/1/minute",),
    )
    assert len(client.patterns) == 2  # one SCAN each, never KEYS


def test_a_namespace_that_is_not_a_sandbox_is_refused_before_anything_is_scanned() -> None:
    client = FakeRedis([])
    redis_db = RedisDb(client, FrameworkLog(Redactor()))  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="not a sandbox namespace"):
        redis_db.sandbox_keys("e1w0n1")

    assert client.patterns == []
