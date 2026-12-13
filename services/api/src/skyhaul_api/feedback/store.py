"""Retention of feedback (issue 230): rows older than ``RETENTION`` are deleted by the
sandbox reaper (``skyhaul_api.sandbox.reaper``)."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Final

from skyhaul_fleet_core.models import Feedback
from sqlalchemy import delete
from sqlalchemy.orm import Session

RETENTION: Final = timedelta(days=90)


def prune(session: Session, now: datetime) -> int:
    """Delete feedback older than ``RETENTION``; the number deleted."""
    result = session.execute(delete(Feedback).where(Feedback.created_at < now - RETENTION))
    return int(getattr(result, "rowcount", 0) or 0)
