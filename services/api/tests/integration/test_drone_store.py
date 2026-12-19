"""``drones.store.insert`` on real Postgres: only a unique violation is ``DroneIdTaken`` (the
route's 409); any other integrity error stays an error (a 500). The route looks the id up
first, so a request reaches the unique violation only in a race; these tests call the
function directly instead of patching ``Session.flush`` (phase 3 of
docs/architecture/test-architecture.md)."""

from __future__ import annotations

import uuid

import pytest
from psycopg.errors import CheckViolation
from skyhaul_api.drones.store import DroneIdTaken, insert
from skyhaul_fleet_core.models import Drone
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

pytestmark = pytest.mark.integration


def _drone(drone_id: str) -> Drone:
    return Drone(id=drone_id, name="Store drone", home_lat=52.1, home_lon=4.3)


def _count(session: Session, drone_id: str) -> int:
    return session.scalar(select(func.count()).where(Drone.id == drone_id)) or 0


def test_an_id_registered_meanwhile_is_drone_id_taken(db_session: Session) -> None:
    drone_id = f"st-{uuid.uuid4().hex[:8]}"
    insert(db_session, _drone(drone_id))
    db_session.commit()

    with pytest.raises(DroneIdTaken):
        insert(db_session, _drone(drone_id))
    db_session.rollback()
    assert _count(db_session, drone_id) == 1


def test_another_broken_rule_is_raised_as_it_is(db_session: Session) -> None:
    drone_id = "NotADroneId"  # the drone_id check refuses it; the API's schema never sends it
    with pytest.raises(IntegrityError) as raised:
        insert(db_session, _drone(drone_id))
    assert isinstance(raised.value.orig, CheckViolation)
    db_session.rollback()
    assert _count(db_session, drone_id) == 0
