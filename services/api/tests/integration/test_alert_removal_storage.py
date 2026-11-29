"""Verify that PostgreSQL can use the index for bulk alert removal."""

import pytest
from skyhaul_api.alerts.routes import removal_candidates
from skyhaul_api.tenancy import Principal
from skyhaul_fleet_core.models import Role, User
from sqlalchemy import text
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

pytestmark = pytest.mark.integration


def test_bulk_removal_candidates_can_use_the_live_drone_alert_index(db_session: Session) -> None:
    staff = Principal(User(role=Role.DISPATCHER))
    candidates = removal_candidates(staff, {"drone_id": "index-d001"})
    sql = candidates.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})

    # A sequential scan can be cheaper with few rows. Check that the index is usable.
    db_session.execute(text("SET LOCAL enable_seqscan = off"))
    plan = "\n".join(db_session.scalars(text(f"EXPLAIN {sql}")))

    assert "ix_alerts_live_drone_id_raised_at" in plan
