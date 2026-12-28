"""The database roles from deploy/postgres/initdb.d plus the grants migration (#29): none is
a superuser or may create roles or databases, the owner holds the schema, audit_log is
insert-only for the API, and each service role is refused what it does not need."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from alembic import command
from pg_support import SERVICE_ROLES, RolesPostgres, roles_postgres
from skyhaul_fleet_core.migrate import alembic_config
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError, ProgrammingError

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def pg() -> Iterator[RolesPostgres]:
    pg = roles_postgres()
    with pg.container:
        command.upgrade(alembic_config(pg.url("skyhaul_owner")), "head")
        yield pg


def run(pg: RolesPostgres, role: str, sql: str) -> None:
    engine = create_engine(pg.url(role))
    try:
        with engine.begin() as conn:
            conn.execute(text(sql))
    finally:
        engine.dispose()


def refused(pg: RolesPostgres, role: str, sql: str) -> bool:
    try:
        run(pg, role, sql)
    except ProgrammingError as exc:
        return "permission denied" in str(exc.orig)
    return False


def test_no_role_is_privileged_and_the_owner_owns_the_tables(pg: RolesPostgres) -> None:
    engine = create_engine(pg.superuser_url)
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT rolname, rolsuper, rolcreaterole, rolcreatedb, rolbypassrls "
                "FROM pg_roles WHERE rolname LIKE 'skyhaul\\_%'"
            )
        ).all()
        owners = set(
            conn.scalars(
                text("SELECT DISTINCT tableowner FROM pg_tables WHERE schemaname = 'public'")
            )
        )
    engine.dispose()
    assert {row.rolname for row in rows} == set(SERVICE_ROLES)
    assert all(not any(row[1:]) for row in rows)
    assert owners == {"skyhaul_owner"}


def test_audit_log_is_insert_only_for_the_api(pg: RolesPostgres) -> None:
    run(
        pg,
        "skyhaul_api",
        "INSERT INTO audit_log (action, outcome, ts) VALUES ('test.insert', 'success', now())",
    )
    assert refused(pg, "skyhaul_api", "UPDATE audit_log SET action = 'x'")
    assert refused(pg, "skyhaul_api", "DELETE FROM audit_log")
    assert refused(pg, "skyhaul_api", "TRUNCATE audit_log")


@pytest.mark.parametrize(
    ("role", "sql"),
    [
        ("skyhaul_api", "CREATE TABLE intruder (id int)"),
        ("skyhaul_api", "TRUNCATE commands"),
        ("skyhaul_api", "DELETE FROM telemetry"),
        ("skyhaul_api", "DELETE FROM sandboxes"),
        ("skyhaul_ingestor", "CREATE TABLE intruder (id int)"),
        ("skyhaul_ingestor", "SELECT 1 FROM users"),
        ("skyhaul_ingestor", "DELETE FROM commands"),
        ("skyhaul_ingestor", "INSERT INTO audit_log (action, outcome, ts) VALUES ('a','b',now())"),
        ("skyhaul_ingestor", "UPDATE drones SET name = 'x'"),
    ],
)
def test_service_roles_are_refused_what_they_do_not_need(
    pg: RolesPostgres, role: str, sql: str
) -> None:
    assert refused(pg, role, sql)


def test_the_ingestor_may_run_telemetry_retention(pg: RolesPostgres) -> None:
    run(pg, "skyhaul_ingestor", "DELETE FROM telemetry WHERE ts < now() - interval '7 days'")


def test_the_api_may_delete_visitor_users_but_never_a_staff_user(pg: RolesPostgres) -> None:
    # Pruning visitors (0009): DELETE on users is granted, and a trigger refuses other rows.
    run(
        pg,
        "skyhaul_owner",
        "INSERT INTO users (id, email, password_hash, role) VALUES "
        "(gen_random_uuid(), 'staff-roles@example.com', 'x', 'viewer'), "
        "(gen_random_uuid(), 'v-roles@visitor.invalid', NULL, 'visitor')",
    )
    run(pg, "skyhaul_api", "DELETE FROM users WHERE email = 'v-roles@visitor.invalid'")
    with pytest.raises(DBAPIError, match="only visitor users may be deleted"):
        run(pg, "skyhaul_api", "DELETE FROM users WHERE email = 'staff-roles@example.com'")


def test_the_api_may_delete_sandbox_fleet_rows_but_never_a_staff_namespace_row(
    pg: RolesPostgres,
) -> None:
    # A sandbox stop (0010) deletes its namespace's rows; a trigger refuses any other row.
    run(
        pg,
        "skyhaul_owner",
        "INSERT INTO drones (id, name, home_lat, home_lon) VALUES "
        "('sbrolesaaaaa-d001', 'S', 0, 0), ('roles-d001', 'D', 0, 0)",
    )
    run(pg, "skyhaul_api", "DELETE FROM drones WHERE id = 'sbrolesaaaaa-d001'")
    with pytest.raises(DBAPIError, match="only sandbox rows may be deleted"):
        run(pg, "skyhaul_api", "DELETE FROM drones WHERE id = 'roles-d001'")
    run(pg, "skyhaul_owner", "DELETE FROM drones WHERE id = 'roles-d001'")  # owner unrestricted


AUDIT_COLUMNS = (
    "id",
    "actor_user_id",
    "action",
    "target_type",
    "target_id",
    "outcome",
    "ip",
    "ts",
    "data",
)
AUDIT_ROWS = (
    "SELECT id, actor_user_id, action, target_type, target_id, outcome, ip, ts, data "
    "FROM audit_log WHERE action = :action ORDER BY ts"
)


def audit_rows(pg: RolesPostgres, action: str) -> list[tuple[object, ...]]:
    engine = create_engine(pg.url("skyhaul_owner"))
    try:
        with engine.connect() as conn:
            return [tuple(row) for row in conn.execute(text(AUDIT_ROWS), {"action": action})]
    finally:
        engine.dispose()


def test_the_api_clears_the_ip_of_audit_entries_older_than_90_days_and_nothing_else(
    pg: RolesPostgres,
) -> None:
    # Migration 0014: the API's only way to change audit_log is this no-argument function.
    run(
        pg,
        "skyhaul_api",
        "INSERT INTO audit_log (action, target_type, target_id, outcome, ip, ts, data) VALUES "
        "('test.ip_retention', 'user', 'old', 'failure', '203.0.113.7', "
        " now() - interval '91 days', '{\"reason\": \"unknown\"}'), "
        "('test.ip_retention', 'user', 'recent', 'success', '203.0.113.8', "
        " now() - interval '89 days', '{}')",
    )
    old_before, recent_before = audit_rows(pg, "test.ip_retention")

    run(pg, "skyhaul_api", "SELECT audit_log_clear_old_ips()")

    old_after, recent_after = audit_rows(pg, "test.ip_retention")
    ip = AUDIT_COLUMNS.index("ip")
    assert old_after[ip] is None
    assert old_after[:ip] + old_after[ip + 1 :] == old_before[:ip] + old_before[ip + 1 :]
    assert recent_after == recent_before


def test_one_call_clears_at_most_1000_ips_oldest_first(pg: RolesPostgres) -> None:
    # The batch bounds one reaper pass on a live table; the oldest rows go first.
    run(
        pg,
        "skyhaul_api",
        "INSERT INTO audit_log (action, outcome, ip, ts) "
        "SELECT 'test.ip_batch', 'success', '203.0.113.9', "
        # Inserted newest first, so a scan in table order would not pass for oldest first.
        "       now() - interval '200 days' + (1002 - g) * interval '1 minute' "
        "FROM generate_series(1, 1001) AS g",
    )
    engine = create_engine(pg.url("skyhaul_api"))
    with engine.begin() as conn:
        cleared = conn.scalar(text("SELECT audit_log_clear_old_ips()"))
    engine.dispose()

    rows = audit_rows(pg, "test.ip_batch")
    ip = AUDIT_COLUMNS.index("ip")
    assert cleared == 1000
    assert [row[ip] is None for row in rows] == [True] * 1000 + [False]


def test_audit_log_stays_append_only_for_the_api_and_only_the_api_may_clear_ips(
    pg: RolesPostgres,
) -> None:
    assert refused(pg, "skyhaul_api", "UPDATE audit_log SET ip = NULL")
    assert refused(pg, "skyhaul_api", "DELETE FROM audit_log")
    assert refused(pg, "skyhaul_api", "TRUNCATE audit_log")
    assert refused(pg, "skyhaul_ingestor", "SELECT audit_log_clear_old_ips()")


def test_the_ip_clearing_function_runs_as_the_owner_with_a_pinned_search_path(
    pg: RolesPostgres,
) -> None:
    engine = create_engine(pg.superuser_url)
    with engine.connect() as conn:
        function = conn.execute(
            text(
                "SELECT pg_get_userbyid(proowner) AS owner, prosecdef, proconfig, pronargs, "
                "proacl::text[] AS acl FROM pg_proc WHERE proname = 'audit_log_clear_old_ips'"
            )
        ).one()
    engine.dispose()
    assert (function.owner, function.prosecdef, function.pronargs) == ("skyhaul_owner", True, 0)
    assert function.proconfig == ["search_path=pg_catalog, pg_temp"]
    # The owner, and EXECUTE for skyhaul_api; nothing for PUBLIC (an entry starting with "=").
    assert sorted(entry.split("=")[0] for entry in function.acl) == ["skyhaul_api", "skyhaul_owner"]
