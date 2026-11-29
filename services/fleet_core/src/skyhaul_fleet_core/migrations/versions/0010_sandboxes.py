"""Sandboxes of the public demo (ADR 0019): the ``sandboxes`` table and the grants the sandbox
manager needs.

- ``sandboxes``: one row per simulation, written before any simulator call. A partial unique
  index allows one non-terminal sandbox (STARTING, RUNNING, STOPPING) per user; the reaper
  reads by ``(state, last_activity_at)``. ``error`` holds a fixed ``SandboxError`` code only.
  The row goes with its user (``ON DELETE CASCADE``) when the visitor is pruned.
- skyhaul_api gets SELECT, INSERT and UPDATE on ``sandboxes``, and DELETE on ``drones``,
  ``missions``, ``mission_events``, ``alerts`` and ``commands``: a stop deletes the
  namespace's rows (sandbox drones are never soft-deleted; their namespace is never reused).
  A ``BEFORE DELETE`` trigger on each of those tables refuses, for skyhaul_api, any row
  outside a sandbox namespace, so the grant can never remove a staff fleet row. The owner
  (migrations, tests) is not restricted.

Revision ID: 0010
Revises: 0009
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SANDBOX_STATES = ("STARTING", "RUNNING", "STOPPING", "STOPPED", "FAILED")
SANDBOX_ERRORS = (
    "heartbeat_timeout",
    "simulator_error",
    "operation_timeout",
    "idle_expired",
    "simulator_lost",
)
SANDBOX_NAMESPACE = "^sb[a-z2-7]{10}$"
# Tables whose rows a stop deletes, with the expression that gives a row's namespace.
PURGED = {
    "drones": "OLD.namespace",
    "missions": "OLD.namespace",
    "alerts": "OLD.namespace",
    "commands": "OLD.namespace",
    "mission_events": "(SELECT namespace FROM missions WHERE id = OLD.mission_id)",
}

GUARD_FUNCTION = """
CREATE FUNCTION {table}_delete_sandbox_only() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF current_user = 'skyhaul_api' AND COALESCE({namespace}, '') !~ '{pattern}' THEN
    RAISE EXCEPTION 'only sandbox rows may be deleted' USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN OLD;
END $$
"""


def _if_api_role(statements: list[str]) -> str:
    body = "\n".join(f"    {statement};" for statement in statements)
    return (
        "DO $$ BEGIN\n"
        "  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'skyhaul_api') THEN\n"
        f"{body}\n"
        "  END IF;\n"
        "END $$"
    )


def upgrade() -> None:
    timestamp = sa.DateTime(timezone=True)
    state = postgresql.ENUM(*SANDBOX_STATES, name="sandbox_state", create_type=False)
    state.create(op.get_bind())
    errors = ", ".join(f"'{code}'" for code in SANDBOX_ERRORS)
    op.create_table(
        "sandboxes",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("namespace", sa.Text(), nullable=False),
        sa.Column("state", state, nullable=False),
        sa.Column("drone_count", sa.Integer(), nullable=False),
        sa.Column("options", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", timestamp, server_default=sa.func.now(), nullable=False),
        sa.Column("last_activity_at", timestamp, server_default=sa.func.now(), nullable=False),
        sa.Column("state_changed_at", timestamp, server_default=sa.func.now(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.CheckConstraint(
            f"namespace ~ '{SANDBOX_NAMESPACE}'", name=op.f("ck_sandboxes_namespace")
        ),
        sa.CheckConstraint("drone_count BETWEEN 1 AND 10", name=op.f("ck_sandboxes_drone_count")),
        sa.CheckConstraint(
            f"error IS NULL OR error IN ({errors})", name=op.f("ck_sandboxes_error")
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_sandboxes_user_id_users", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_sandboxes"),
        sa.UniqueConstraint("namespace", name="uq_sandboxes_namespace"),
    )
    op.create_index(
        "uq_sandboxes_live_user",
        "sandboxes",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("state IN ('STARTING', 'RUNNING', 'STOPPING')"),
    )
    op.create_index(
        "ix_sandboxes_state_last_activity_at", "sandboxes", ["state", "last_activity_at"]
    )
    op.create_index(
        "ix_sandboxes_user_id_created_at", "sandboxes", ["user_id", sa.text("created_at DESC")]
    )
    for table, namespace in PURGED.items():
        op.execute(
            GUARD_FUNCTION.format(table=table, namespace=namespace, pattern=SANDBOX_NAMESPACE)
        )
        op.execute(
            f"CREATE TRIGGER {table}_delete_sandbox_only BEFORE DELETE ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION {table}_delete_sandbox_only()"
        )
    op.execute(
        _if_api_role(
            [
                "GRANT SELECT, INSERT, UPDATE ON sandboxes TO skyhaul_api",
                *(f"GRANT DELETE ON {table} TO skyhaul_api" for table in PURGED),
            ]
        )
    )


def downgrade() -> None:
    op.execute(
        _if_api_role(
            [
                "REVOKE ALL ON sandboxes FROM skyhaul_api",
                *(f"REVOKE DELETE ON {table} FROM skyhaul_api" for table in PURGED),
            ]
        )
    )
    for table in PURGED:
        op.execute(f"DROP TRIGGER {table}_delete_sandbox_only ON {table}")
        op.execute(f"DROP FUNCTION {table}_delete_sandbox_only()")
    op.drop_table("sandboxes")
    postgresql.ENUM(name="sandbox_state").drop(op.get_bind())
