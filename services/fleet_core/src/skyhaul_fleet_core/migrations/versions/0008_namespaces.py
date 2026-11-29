"""Namespaces (ADR 0019): ``namespace`` on drones, missions, alerts and commands, and the
``visitor`` user role.

``namespace`` is a stored generated column, ``split_part(<drone id>, '-', 1)``: adding it
backfills every existing row from its drone id, and no later insert or update can set it to
anything else (a mission, alert or command gets the namespace of its drone). Not null, indexed,
and checked against the simulator namespace pattern. ``telemetry`` is not touched.

``ALTER TYPE ... ADD VALUE`` runs inside this migration's transaction; nothing here uses the
new value, which Postgres requires. The downgrade rebuilds the enum without ``visitor`` and
fails if a visitor user still exists (it never deletes users).

No grant changes: the roles already have SELECT on these tables (0005), and a generated
column needs no INSERT or UPDATE privilege of its own.

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NAMESPACE_PATTERN = "^[a-z0-9]{1,16}$"
# Table and the column holding its drone id.
TABLES = {"drones": "id", "missions": "drone_id", "alerts": "drone_id", "commands": "drone_id"}


def upgrade() -> None:
    op.execute("ALTER TYPE user_role ADD VALUE IF NOT EXISTS 'visitor'")
    for table, drone_id in TABLES.items():
        op.add_column(
            table,
            sa.Column(
                "namespace",
                sa.Text(),
                sa.Computed(f"split_part({drone_id}, '-', 1)", persisted=True),
                nullable=False,
            ),
        )
        op.create_check_constraint(
            op.f(f"ck_{table}_namespace"), table, f"namespace ~ '{NAMESPACE_PATTERN}'"
        )
        op.create_index(f"ix_{table}_namespace", table, ["namespace"])


def downgrade() -> None:
    for table in TABLES:
        op.drop_index(f"ix_{table}_namespace", table_name=table)
        op.drop_constraint(op.f(f"ck_{table}_namespace"), table, type_="check")
        op.drop_column(table, "namespace")
    op.execute("ALTER TYPE user_role RENAME TO user_role_old")
    op.execute("CREATE TYPE user_role AS ENUM ('admin', 'dispatcher', 'viewer')")
    op.execute("ALTER TABLE users ALTER COLUMN role TYPE user_role USING role::text::user_role")
    op.execute("DROP TYPE user_role_old")
