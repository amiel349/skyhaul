"""The fleet_core migrations on a real Postgres (#24)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from skyhaul_fleet_core.missions import live_alerts
from skyhaul_fleet_core.models import Alert
from sqlalchemy import Engine, inspect, text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.orm import Session

pytestmark = pytest.mark.integration

TABLES = {
    "users",
    "drones",
    "missions",
    "mission_events",
    "commands",
    "alerts",
    "telemetry",
    "audit_log",
    "sandboxes",
}


def _schema(engine: Engine) -> dict[str, object]:
    """Tables, columns, indexes and enum types: enough to see that a migration changed nothing."""
    inspector = inspect(engine)
    with engine.connect() as connection:
        indexes = connection.execute(
            text("SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public'")
        ).all()
        enums = connection.execute(
            text("SELECT typname FROM pg_type WHERE typtype = 'e' ORDER BY typname")
        ).all()
    return {
        "columns": {
            table: [(c["name"], str(c["type"])) for c in inspector.get_columns(table)]
            for table in inspector.get_table_names()
        },
        "indexes": sorted(indexes),
        "enums": enums,
    }


def test_migrations_create_every_m2_table(engine: Engine) -> None:
    assert set(inspect(engine).get_table_names()) >= TABLES


def test_downgrade_upgrade_and_repeat_upgrade_succeed_without_drift(
    engine: Engine, alembic_cfg: Config
) -> None:
    at_head = _schema(engine)

    command.downgrade(alembic_cfg, "base")
    assert not TABLES & set(inspect(engine).get_table_names())
    command.upgrade(alembic_cfg, "head")
    assert _schema(engine) == at_head

    command.upgrade(alembic_cfg, "head")  # already at head: a no-op
    assert _schema(engine) == at_head

    command.check(alembic_cfg)  # raises if the models and the migrations differ


@pytest.fixture
def old_alert(engine: Engine, alembic_cfg: Config) -> Iterator[uuid.UUID]:
    """An alert written at revision 0006, before alerts could be removed; its rows are deleted
    after the test, also a failed one."""
    command.downgrade(alembic_cfg, "0006")
    alert_id = uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(
            text("INSERT INTO drones (id, name, home_lat, home_lon) VALUES ('mig-d001', 'D', 0, 0)")
        )
        connection.execute(
            text(
                "INSERT INTO alerts (id, drone_id, code, severity, message, source, raised_at) "
                "VALUES (:id, 'mig-d001', 'LOW_BATTERY', 'WARNING', 'm', 'DRONE', now())"
            ),
            {"id": alert_id},
        )
    yield alert_id
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM alerts WHERE drone_id = 'mig-d001'"))
        connection.execute(text("DELETE FROM drones WHERE id = 'mig-d001'"))


def test_the_alert_removal_migration_keeps_existing_alerts_live(
    engine: Engine, alembic_cfg: Config, old_alert: uuid.UUID
) -> None:
    command.upgrade(alembic_cfg, "head")

    with Session(engine) as session:
        assert session.scalars(live_alerts().where(Alert.id == old_alert)).one().id == old_alert


NAMESPACED = ("drones", "missions", "alerts", "commands")


@pytest.fixture
def old_rows(engine: Engine, alembic_cfg: Config) -> Iterator[dict[str, uuid.UUID]]:
    """A user, drone, mission, alert and command written at revision 0007, before namespaces;
    deleted after the test, also a failed one."""
    command.downgrade(alembic_cfg, "0007")
    rows = {
        "user": uuid.uuid4(),
        "mission": uuid.uuid4(),
        "alert": uuid.uuid4(),
        "cmd": uuid.uuid4(),
    }
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO users (id, email, password_hash, role) "
                "VALUES (:user, 'ns-mig@example.com', 'x', 'viewer')"
            ),
            rows,
        )
        connection.execute(
            text(
                "INSERT INTO drones (id, name, home_lat, home_lon) VALUES ('nsmig-d001', 'D', 0, 0)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO missions (id, drone_id, state, waypoints, correlation_id, created_by) "
                "VALUES (:mission, 'nsmig-d001', 'PLANNED', '[]', :mission, :user)"
            ),
            rows,
        )
        connection.execute(
            text(
                "INSERT INTO alerts (id, drone_id, code, severity, message, source, raised_at) "
                "VALUES (:alert, 'nsmig-d001', 'LOW_BATTERY', 'WARNING', 'm', 'DRONE', now())"
            ),
            rows,
        )
        connection.execute(
            text(
                "INSERT INTO commands (id, drone_id, type, payload, correlation_id, status, "
                "requested_by) VALUES (:cmd, 'nsmig-d001', 'LAND', '{}', :cmd, 'SENT', :user)"
            ),
            rows,
        )
    yield rows
    with engine.begin() as connection:
        for table in ("commands", "alerts", "missions"):
            connection.execute(text(f"DELETE FROM {table} WHERE drone_id = 'nsmig-d001'"))  # noqa: S608
        connection.execute(text("DELETE FROM drones WHERE id = 'nsmig-d001'"))
        # Since 0009 only visitor rows can be deleted, by any role.
        connection.execute(text("UPDATE users SET role = 'visitor' WHERE id = :user"), rows)
        connection.execute(text("DELETE FROM users WHERE id = :user"), rows)


def test_the_namespace_migration_backfills_from_the_drone_id_and_adds_the_visitor_role(
    engine: Engine, alembic_cfg: Config, old_rows: dict[str, uuid.UUID]
) -> None:
    command.upgrade(alembic_cfg, "head")
    with engine.connect() as connection:
        for table in NAMESPACED:
            column = "id" if table == "drones" else "drone_id"
            namespaces = connection.scalars(
                text(f"SELECT namespace FROM {table} WHERE {column} = 'nsmig-d001'")  # noqa: S608
            ).all()
            assert namespaces == ["nsmig"], table
        assert (
            "visitor"
            in connection.scalars(text("SELECT unnest(enum_range(NULL::user_role))::text")).all()
        )
    # Generated, so never written by code; and a namespace is at most 16 characters.
    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO drones (id, name, home_lat, home_lon) "
                "VALUES ('abcdefghijklmnopq-d001', 'D', 0, 0)"
            )
        )
    with pytest.raises(ProgrammingError), engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO drones (id, namespace, name, home_lat, home_lon) "
                "VALUES ('nsmig-d002', 'other', 'D', 0, 0)"
            )
        )
