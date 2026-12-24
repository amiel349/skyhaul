"""A start or cancel that lost to a removal, against real Postgres: the service functions are
called directly on a stale object, which a request cannot do. The missions that fly, with both
services running, are E2E's (tests/e2e/ui/test_missions.py); the transition table and the link-loss
detector are unit tests. Everything else of missions over HTTP, the pushes included, is in
services/api/tests/api/missions (phase 4 of docs/architecture/test-architecture.md).

Deferred to #19 (light test mode): alert dedup under redelivery storms (the ingestor's test), a
late MISSION_STATUS after FAILED, the 60 s dispatch timeout end to end (covered on Postgres in
the ingestor tests).
"""

from __future__ import annotations

import secrets
import uuid
from collections.abc import Callable, Iterator
from http import HTTPStatus

import pytest
from flask import Flask
from skyhaul_api.errors import ApiError
from skyhaul_api.missions import service
from skyhaul_api.tenancy import principal_for
from skyhaul_fleet_core.models import Drone, Mission, MissionState, Role, User
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from stack_support import Stack

pytestmark = [pytest.mark.integration, pytest.mark.timeout(180)]

HOME = (32.0, 34.8)


def waypoint(north_m: float, altitude_m: float = 10.0) -> dict[str, float]:
    return {"lat": HOME[0] + north_m / 111_000, "lon": HOME[1], "altitude_m": altitude_m}


NAMESPACE = f"m{secrets.token_hex(3)}"
REMOVER = f"{NAMESPACE}-d007"  # its missions are removed under a stale start or cancel


@pytest.fixture(scope="module")
def drones(stack: Stack) -> None:
    """Registers the drones of this module as rows."""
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


def planned(session: Session, user: User) -> Mission:
    """A PLANNED mission of ``user``'s, as ``POST /missions`` stores one, loaded in
    ``session``: what a request holds when another one removes the mission."""
    mission = Mission(
        drone_id=REMOVER,
        state=MissionState.PLANNED,
        waypoints=[waypoint(30)],
        correlation_id=uuid.uuid4(),
        created_by=user.id,
    )
    session.add(mission)
    session.commit()
    session.refresh(mission)
    return mission


@pytest.mark.usefixtures("drones")
@pytest.mark.parametrize("move", ["start", "cancel"])
def test_a_start_or_cancel_that_lost_to_a_removal_is_404_not_a_stale_409(
    api_app: Flask,
    make_user: Callable[[Role], User],
    session: Session,
    move: str,
) -> None:
    dispatcher = make_user(Role.DISPATCHER)
    stale = planned(session, dispatcher)
    caller = principal_for(dispatcher)
    with api_app.app_context(), Session(session.get_bind()) as remover:
        service.remove(remover, caller, stale.id)

        with pytest.raises(ApiError) as lost:
            getattr(service, move)(session, caller, stale)

    assert lost.value.status == HTTPStatus.NOT_FOUND
