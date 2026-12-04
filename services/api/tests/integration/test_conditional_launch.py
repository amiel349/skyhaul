"""Conditional mission creation through Fleet, with the broker outcome under test control."""

import uuid
from collections.abc import Callable
from concurrent.futures import Future
from typing import Any

import pytest
from api_support.skyhaul_client import Actor
from flask import Flask
from skyhaul_api.commands.publisher import Outcome
from skyhaul_api.commands.routes import PUBLISHER_KEY
from skyhaul_api.missions import service
from skyhaul_fleet_core.models import Drone, Mission
from sqlalchemy import select
from sqlalchemy.orm import Session
from werkzeug.test import TestResponse

pytestmark = pytest.mark.integration


@pytest.fixture
def drone_id(db_session: Session) -> str:
    drone_id = f"m{uuid.uuid4().hex[:8]}-d001"
    db_session.add(Drone(id=drone_id, name="Test drone", home_lat=32.0, home_lon=34.8))
    db_session.commit()
    return drone_id


@pytest.fixture
def launch(dispatcher: Actor, drone_id: str) -> Callable[[str], TestResponse]:
    key = str(uuid.uuid4())

    def post(expected: str) -> TestResponse:
        return dispatcher.client.mission.create(
            {
                "drone_id": drone_id,
                "waypoints": [{"lat": 32.01, "lon": 34.8, "altitude_m": 40}],
                "start": True,
                "expected_flight_state": expected,
            },
            headers={"Idempotency-Key": key},
        )

    return post


@pytest.fixture
def landed(monkeypatch: pytest.MonkeyPatch) -> None:
    # Any second read would see ARMED and silently drop the reviewed ARM command.
    states = iter(["LANDED", "ARMED"])
    monkeypatch.setattr(service, "live_states", lambda ids: [{"flight_state": next(states)}])


@pytest.fixture
def broker(
    api_app: Flask, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> list[tuple[str, str]]:
    sent: list[tuple[str, str]] = []
    results = iter(request.param)

    def submit(message: Any, body: bytes) -> Future[Outcome]:
        sent.append((message.type.value, message.msg_id))
        future: Future[Outcome] = Future()
        future.set_result(next(results))
        return future

    monkeypatch.setattr(api_app.extensions[PUBLISHER_KEY], "submit", submit)
    return sent


@pytest.mark.usefixtures("landed")
def test_precondition_mismatch_creates_no_mission(
    launch: Callable[[str], TestResponse], db_session: Session, drone_id: str
) -> None:
    response = launch("ARMED")

    assert (response.status_code, response.json["error"]) == (409, "flight_state_changed")
    assert db_session.scalar(select(Mission.id).where(Mission.drone_id == drone_id)) is None


@pytest.mark.usefixtures("landed")
@pytest.mark.parametrize("broker", [(Outcome.CONFIRMED, Outcome.CONFIRMED)], indirect=True)
def test_launch_publishes_the_sequence_from_the_checked_state(
    launch: Callable[[str], TestResponse], broker: list[tuple[str, str]]
) -> None:
    assert launch("LANDED").status_code == 201
    assert [kind for kind, _ in broker] == ["ARM", "START_MISSION"]


@pytest.mark.usefixtures("landed")
@pytest.mark.parametrize(
    ("broker", "uncertain"),
    [
        ((Outcome.CONFIRMED, Outcome.UNROUTABLE), "false"),
        ((Outcome.CONFIRMED, Outcome.EXPIRED), "true"),
    ],
    indirect=["broker"],
)
def test_partial_launch_identifies_the_confirmed_command(
    launch: Callable[[str], TestResponse],
    broker: list[tuple[str, str]],
    uncertain: str,
    db_session: Session,
    drone_id: str,
) -> None:
    response = launch("LANDED")

    assert response.status_code == 503
    assert response.headers["X-Mission-Id"] == str(
        db_session.scalar(select(Mission.id).where(Mission.drone_id == drone_id))
    )
    assert response.headers["X-Confirmed-Command-Ids"] == broker[0][1]
    assert response.headers["X-Dispatch-Uncertain"] == uncertain


@pytest.mark.usefixtures("landed")
@pytest.mark.parametrize("broker", [(Outcome.CONFIRMED, Outcome.EXPIRED)], indirect=True)
def test_partial_launch_replay_returns_previous_command_without_dispatch(
    launch: Callable[[str], TestResponse], broker: list[tuple[str, str]]
) -> None:
    original = launch("LANDED")
    replay = launch("LANDED")

    assert replay.status_code == 503
    assert replay.headers["X-Mission-Id"] == original.headers["X-Mission-Id"]
    assert replay.headers["X-Confirmed-Command-Ids"] == broker[0][1]
    assert replay.headers["X-Dispatch-Uncertain"] == "true"
    assert len(broker) == 2
