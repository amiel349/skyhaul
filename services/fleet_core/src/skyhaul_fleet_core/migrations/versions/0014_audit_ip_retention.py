"""Clear the client ip of audit entries older than 90 days (ADR 0013 amendment).

``audit_log`` stays append-only for ``skyhaul_api`` (SELECT and INSERT only, migration 0005).
The one change it may cause is this function's: a no-argument ``SECURITY DEFINER`` function,
owned by the schema owner who runs the migrations, that sets ``ip`` to NULL on at most 1000
rows older than 90 days per call and touches no other column. The 90 days and the batch are
fixed inside it, so a caller cannot widen it. ``search_path`` is pinned and every name is
schema-qualified, so no object a caller creates can stand in for one it uses. EXECUTE is
revoked from PUBLIC and granted to ``skyhaul_api`` only; the sandbox reaper calls it.

The partial index holds only rows that still have an ip, so a pass reads the rows it clears
and not every older row cleared before (measured in the PR: 10082 buffers for 500k cleared
rows with the ts index alone, 2 with this one). It is built CONCURRENTLY, so inserts go on
while it builds.

Safe to run again with no manual step. The autocommit block commits the function and its
grants before the index build, and alembic stamps 0014 only after the whole upgrade. A failed
build (it leaves an INVALID index) therefore leaves the function in place with the database
still at 0013. A rerun replaces the function (CREATE OR REPLACE, then the same REVOKE and
GRANT), drops any leftover index (DROP INDEX CONCURRENTLY IF EXISTS) and builds it again.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-28
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FUNCTION = "public.audit_log_clear_old_ips()"
INDEX = "ix_audit_log_ip_ts"

CREATE_FUNCTION = """
CREATE OR REPLACE FUNCTION public.audit_log_clear_old_ips() RETURNS integer
LANGUAGE sql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
  WITH batch AS (
    SELECT id FROM public.audit_log
    WHERE ip IS NOT NULL AND ts < now() - interval '90 days'
    ORDER BY ts
    LIMIT 1000
  ), cleared AS (
    UPDATE public.audit_log SET ip = NULL
    WHERE id IN (SELECT id FROM batch)
    RETURNING 1
  )
  SELECT count(*)::integer FROM cleared
$$
"""

# A role that does not exist (a plain test container) gets no grant, as in migration 0005.
GRANT_TO_API = f"""
DO $$ BEGIN
  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'skyhaul_api') THEN
    GRANT EXECUTE ON FUNCTION {FUNCTION} TO skyhaul_api;
  END IF;
END $$
"""


def upgrade() -> None:
    op.execute(CREATE_FUNCTION)
    # New functions are executable by PUBLIC; this runs in the same transaction, so never is.
    # Repeated on a rerun: CREATE OR REPLACE keeps the grants, this states them again.
    op.execute(f"REVOKE ALL ON FUNCTION {FUNCTION} FROM PUBLIC")
    op.execute(GRANT_TO_API)
    with op.get_context().autocommit_block():
        # A failed earlier run leaves an INVALID index under this name (see the docstring).
        op.drop_index(INDEX, table_name="audit_log", postgresql_concurrently=True, if_exists=True)
        op.create_index(
            INDEX,
            "audit_log",
            ["ts"],
            postgresql_where=sa.text("ip IS NOT NULL"),
            postgresql_concurrently=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(INDEX, table_name="audit_log", postgresql_concurrently=True)
    op.execute(f"DROP FUNCTION {FUNCTION}")
