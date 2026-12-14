"""The derived MISSION_FAILED alert (issue 283).

A failed mission raises one WARNING alert on its drone. The row is keyed on its mission: its
``msg_id`` is a uuid5 of the mission id, so the unique ``msg_id`` keeps it to one per mission.
``uq_alerts_open_derived`` (one open derived alert per drone and code, for LINK_LOST) is
narrowed to rows without a ``msg_id``, so a drone's second failed mission still raises its
own alert while the first one is open.

Postgres cannot drop an enum value, so a downgrade deletes the MISSION_FAILED rows and keeps
the value; downgrading 0001 drops the whole type.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-14
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEX = "uq_alerts_open_derived"


def _open_derived(where: str) -> None:
    op.drop_index(INDEX, table_name="alerts")
    op.create_index(
        INDEX, "alerts", ["drone_id", "code"], unique=True, postgresql_where=sa.text(where)
    )


def upgrade() -> None:
    # Added but not used in this transaction, which Postgres allows.
    op.execute("ALTER TYPE alert_code ADD VALUE IF NOT EXISTS 'MISSION_FAILED'")
    _open_derived("source = 'DERIVED' AND msg_id IS NULL AND cleared_at IS NULL")


def downgrade() -> None:
    op.execute("DELETE FROM alerts WHERE code::text = 'MISSION_FAILED'")
    _open_derived("source = 'DERIVED' AND cleared_at IS NULL")
