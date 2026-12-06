"""Mission names and soft removal (ADR 0023): ``name``, ``deleted_at`` and ``deleted_by`` on
missions. Existing rows keep no name and stay visible. skyhaul_api already has UPDATE on
missions (0005), so no grant changes.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("missions", sa.Column("name", sa.String(), nullable=True))
    op.add_column("missions", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("missions", sa.Column("deleted_by", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key(
        "fk_missions_deleted_by_users", "missions", "users", ["deleted_by"], ["id"]
    )


def downgrade() -> None:
    op.drop_constraint("fk_missions_deleted_by_users", "missions", type_="foreignkey")
    op.drop_column("missions", "deleted_by")
    op.drop_column("missions", "deleted_at")
    op.drop_column("missions", "name")
