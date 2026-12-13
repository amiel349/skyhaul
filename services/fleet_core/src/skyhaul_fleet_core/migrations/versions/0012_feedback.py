"""Visitor feedback (issue 230): the ``feedback`` table.

No user id, email, IP or token is stored, so the row does not reference ``users`` and
outlives a pruned visitor. skyhaul_api gets SELECT, INSERT and DELETE: it stores feedback,
lists it for the admin, deletes it on request and purges rows older than 90 days.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MESSAGE_MAX = 1000
COPILOT_MODES = ("simple", "gemini")


def _if_api_role(statement: str) -> str:
    return (
        "DO $$ BEGIN\n"
        "  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'skyhaul_api') THEN\n"
        f"    {statement};\n"
        "  END IF;\n"
        "END $$"
    )


def upgrade() -> None:
    modes = ", ".join(f"'{mode}'" for mode in COPILOT_MODES)
    op.create_table(
        "feedback",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("rating", sa.Integer(), nullable=True),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("route", sa.Text(), nullable=True),
        sa.Column("app_version", sa.Text(), nullable=True),
        sa.Column("copilot_mode", sa.Text(), nullable=True),
        sa.Column("sandbox_state", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "rating IS NULL OR rating BETWEEN 1 AND 5", name=op.f("ck_feedback_rating")
        ),
        sa.CheckConstraint(
            f"message IS NULL OR char_length(message) BETWEEN 1 AND {MESSAGE_MAX}",
            name=op.f("ck_feedback_message"),
        ),
        sa.CheckConstraint(
            "rating IS NOT NULL OR message IS NOT NULL", name=op.f("ck_feedback_not_empty")
        ),
        sa.CheckConstraint(
            f"copilot_mode IS NULL OR copilot_mode IN ({modes})",
            name=op.f("ck_feedback_copilot_mode"),
        ),
    )
    op.create_index("ix_feedback_created_at", "feedback", [sa.text("created_at DESC")])
    op.execute(_if_api_role("GRANT SELECT, INSERT, DELETE ON feedback TO skyhaul_api"))


def downgrade() -> None:
    op.execute(_if_api_role("REVOKE ALL ON feedback FROM skyhaul_api"))
    op.drop_table("feedback")
