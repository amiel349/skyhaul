"""Writes to the drone registry."""

from __future__ import annotations

from psycopg.errors import UniqueViolation
from skyhaul_fleet_core.models import Drone
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session


class DroneIdTaken(Exception):
    """The id is registered already. Ids are global and never reused, deleted or not."""


def insert(session: Session, drone: Drone) -> None:
    """Add ``drone`` and flush it. A unique violation (the id was registered after the caller
    looked) is ``DroneIdTaken``; any other integrity error is raised as it is, so a broken
    rule is a 500, not a 409. Either way the session needs a rollback."""
    session.add(drone)
    try:
        session.flush()
    except IntegrityError as exc:
        if not isinstance(exc.orig, UniqueViolation):
            raise
        raise DroneIdTaken(drone.id) from None
