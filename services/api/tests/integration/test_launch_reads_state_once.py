"""A conditional launch never reads the drone's flight state a second time: Fleet checked it
before creating the mission, and the sequence for the reviewed state is pinned, so a drone that
armed in between still gets the ARM the dispatcher reviewed. A second read cannot be timed over
HTTP, so this calls the service below it. The launch over HTTP (the 409, the sequences, the
partial launches and their replay) is in services/api/tests/api/missions/test_conditional_launch.py
(phase 4 of docs/architecture/test-architecture.md)."""

import uuid
from collections.abc import Callable

import pytest
from flask import Flask
from seam_fakes.fake_publisher import ScriptedPublisher
from skyhaul_api.commands.publisher import Outcome
from skyhaul_api.missions import service
from skyhaul_fleet_core.models import Drone, Role, User
from sqlalchemy.orm import Session
from stack_support import Stack

pytestmark = pytest.mark.integration


def test_the_launch_sends_the_reviewed_sequence_without_reading_the_state_again(
    stack: Stack,
    make_app: Callable[..., Flask],
    make_user: Callable[[Role], User],
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    publisher = ScriptedPublisher((Outcome.CONFIRMED, Outcome.CONFIRMED))
    app = make_app(stack.config(), publisher=publisher)
    drone_id = f"m{uuid.uuid4().hex[:8]}-d001"
    db_session.add(Drone(id=drone_id, name="Test drone", home_lat=32.0, home_lon=34.8))
    db_session.commit()
    user = make_user(Role.DISPATCHER)
    reads: list[list[str]] = []

    def armed_since(drone_ids: list[str]) -> list[dict[str, str]]:
        reads.append(list(drone_ids))
        return [{"flight_state": "ARMED"}]  # what a second read would see: no ARM

    monkeypatch.setattr(service, "live_states", armed_since)
    with app.app_context():
        mission = service.create(
            db_session,
            drone_id=drone_id,
            waypoints=[{"lat": 32.01, "lon": 34.8, "altitude_m": 40}],
            start=True,
            user_id=user.id,
            correlation_id=str(uuid.uuid4()),
            idempotency_key=None,
        )
        sent = service.launch(db_session, mission, user.id, expected_flight_state="LANDED")

    assert reads == []
    assert [kind for kind, _ in publisher.sent] == ["ARM", "START_MISSION"]
    assert [str(command.id) for command in sent] == [msg_id for _, msg_id in publisher.sent]
