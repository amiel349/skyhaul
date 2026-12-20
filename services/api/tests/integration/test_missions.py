"""A start or cancel that lost to a removal, against real Postgres: the service functions are
called directly on a stale object, which a request cannot do. The missions that fly, with both
services running, are in ``test_mission_flights.py``; the transition table and the link-loss
detector are unit tests. Everything else of missions over HTTP, the pushes included, is in
services/api/tests/api/missions (phase 4 of docs/architecture/test-architecture.md).

Deferred to #19 (light test mode): alert dedup under redelivery storms (the ingestor's test), a
late MISSION_STATUS after FAILED, the 60 s dispatch timeout end to end (covered on Postgres in
the ingestor tests).
"""

from __future__ import annotations

import secrets
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from api_support.skyhaul_client import Actor
from skyhaul_api.errors import ApiError
from skyhaul_api.missions import service
from skyhaul_api.tenancy import principal_for
from skyhaul_fleet_core.models import Drone, Mission
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from stack_support import Stack

from .mission_support import HOME, waypoint

pytestmark = [pytest.mark.integration, pytest.mark.timeout(180)]

NAMESPACE = f"m{secrets.token_hex(3)}"
REMOVER = f"{NAMESPACE}-d007"  # its missions are removed under a stale start or cancel


@pytest.fixture(scope="module")
def drones(stack: Stack) -> None:
    """Registers the drones of this module as rows. Nothing answers a started mission, so it stays
    DISPATCHING (live): a test that starts one takes a drone of its own."""
    engine = create_engine(stack.database_url)
    with Session(engine) as session, session.begin():
        session.add(Drone(id=REMOVER, name="Test drone", home_lat=HOME[0], home_lon=HOME[1]))
    engine.dispose()


@pytest.fixture
def session(stack: Stack) -> Iterator[Session]:
    engine = create_engine(stack.database_url)
    with Session(engine) as session:
        yield session
    engine.dispose()


def plan(actor: Actor, drone_id: str = REMOVER, **extra: Any) -> dict[str, Any]:
    response = actor.client.mission.create(
        {"drone_id": drone_id, "waypoints": [waypoint(30)], **extra}
    )
    assert response.status_code == 201, response.json
    mission: dict[str, Any] = response.json["mission"]
    return mission


@pytest.mark.usefixtures("drones")
@pytest.mark.parametrize("move", ["start", "cancel"])
def test_a_start_or_cancel_that_lost_to_a_removal_is_404_not_a_stale_409(
    dispatcher: Actor, session: Session, move: str
) -> None:
    mission = plan(dispatcher)
    stale = session.get(Mission, uuid.UUID(mission["id"]))
    assert stale is not None
    dispatcher.client.mission.remove(mission["id"])

    with pytest.raises(ApiError) as lost:
        getattr(service, move)(session, principal_for(dispatcher.user), stale)

    assert lost.value.status == 404
