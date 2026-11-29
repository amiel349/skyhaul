"""Visitor users (ADR 0019): ``users.password_hash`` nullable, only for visitors, and the
deletion of dead visitor rows by ``flask skyhaul prune-visitors``.

- ``password_hash`` may be null, with ``CHECK (password_hash IS NOT NULL OR role =
  'visitor')``: a staff user always has a password, a visitor never needs one.
- skyhaul_api gets DELETE on ``users`` (until now it had none), for pruning. A ``BEFORE
  DELETE`` trigger refuses to delete any row that is not a visitor, so even this grant can
  never remove a staff user. Refresh tokens go with the cascade (0006).
- ``audit_log.actor_user_id`` becomes ``ON DELETE SET NULL``: the entries of a pruned visitor
  stay (``target_id`` still names the user), only the link to the deleted row is cleared. The
  referential action runs as the table owner, so skyhaul_api still has no UPDATE on
  ``audit_log``.

The downgrade fails if a user without a password exists (it never deletes users).

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-29
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

AUDIT_FK = "fk_audit_log_actor_user_id_users"

GUARD_FUNCTION = """
CREATE FUNCTION users_delete_visitors_only() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.role IS DISTINCT FROM 'visitor' THEN
    RAISE EXCEPTION 'only visitor users may be deleted' USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN OLD;
END $$
"""

GUARD_TRIGGER = (
    "CREATE TRIGGER users_delete_visitors_only BEFORE DELETE ON users "
    "FOR EACH ROW EXECUTE FUNCTION users_delete_visitors_only()"
)


def _if_api_role(statement: str) -> str:
    return (
        "DO $$ BEGIN\n"
        "  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'skyhaul_api') THEN\n"
        f"    {statement};\n"
        "  END IF;\n"
        "END $$"
    )


def upgrade() -> None:
    op.alter_column("users", "password_hash", nullable=True)
    op.create_check_constraint(
        op.f("ck_users_password_or_visitor"),
        "users",
        "password_hash IS NOT NULL OR role = 'visitor'",
    )
    op.execute(GUARD_FUNCTION)
    op.execute(GUARD_TRIGGER)
    op.drop_constraint(AUDIT_FK, "audit_log", type_="foreignkey")
    op.create_foreign_key(
        AUDIT_FK, "audit_log", "users", ["actor_user_id"], ["id"], ondelete="SET NULL"
    )
    op.execute(_if_api_role("GRANT DELETE ON users TO skyhaul_api"))


def downgrade() -> None:
    op.execute(_if_api_role("REVOKE DELETE ON users FROM skyhaul_api"))
    op.drop_constraint(AUDIT_FK, "audit_log", type_="foreignkey")
    op.create_foreign_key(AUDIT_FK, "audit_log", "users", ["actor_user_id"], ["id"])
    op.execute("DROP TRIGGER users_delete_visitors_only ON users")
    op.execute("DROP FUNCTION users_delete_visitors_only()")
    op.drop_constraint(op.f("ck_users_password_or_visitor"), "users", type_="check")
    op.alter_column("users", "password_hash", nullable=False)
