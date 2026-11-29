"""Alert removal (ADR 0020): ``deleted_at`` and ``deleted_by`` on alerts, and the list
indexes made partial on live rows, plus one for the drone filter.

Existing rows stay visible (``deleted_at`` is null). skyhaul_api already has UPDATE on
alerts (0005), so no grant changes.

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LIVE = sa.text("deleted_at IS NULL")


def upgrade() -> None:
    op.add_column("alerts", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("alerts", sa.Column("deleted_by", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key("fk_alerts_deleted_by_users", "alerts", "users", ["deleted_by"], ["id"])
    op.drop_index("ix_alerts_cleared_at_raised_at", table_name="alerts")
    op.create_index(
        "ix_alerts_live_cleared_at_raised_at",
        "alerts",
        ["cleared_at", sa.literal_column("raised_at DESC")],
        postgresql_where=LIVE,
    )
    op.create_index(
        "ix_alerts_live_drone_id_raised_at",
        "alerts",
        ["drone_id", sa.literal_column("raised_at DESC"), sa.literal_column("id DESC")],
        postgresql_where=LIVE,
    )


def downgrade() -> None:
    op.drop_index("ix_alerts_live_drone_id_raised_at", table_name="alerts")
    op.drop_index("ix_alerts_live_cleared_at_raised_at", table_name="alerts")
    op.create_index(
        "ix_alerts_cleared_at_raised_at",
        "alerts",
        ["cleared_at", sa.literal_column("raised_at DESC")],
    )
    op.drop_constraint("fk_alerts_deleted_by_users", "alerts", type_="foreignkey")
    op.drop_column("alerts", "deleted_by")
    op.drop_column("alerts", "deleted_at")
