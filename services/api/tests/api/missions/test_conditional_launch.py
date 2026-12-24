"""A conditional launch over HTTP (``expected_flight_state``): the dispatcher reviewed the
drone's flight state, and the mission is created and launched only if the drone is still in
it, with the sequence for that state (ARM and START_MISSION from LANDED). A launch the broker
did not take whole answers 503 with the mission and the commands it confirmed, and a replay of
it sends nothing again. Moved from the integration folder in phase 4 of
docs/architecture/test-architecture.md.

The drone's state is written where the ingestor keeps it (Redis), and what is published is read
with the broker listener. A real broker cannot confirm ARM and then let START_MISSION's deadline
pass on cue, so that one case runs on a scripted publisher (``skyhaul_on_script``). That the
launch never reads the state a second time is a call below HTTP, so it stays in
services/api/tests/integration/test_launch_reads_state_once.py."""

from __future__ import annotations

import secrets
import uuid
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from skyhaul_api.config import Config
from skyhaul_fleet_core.models import Command, Drone, Role
from sqlalchemy import func, select

from tests.client.client import SkyhaulApi
from tests.client.models import MissionDispatch, MissionState, Waypoint
from tests.client.response import ApiResponse

if TYPE_CHECKING:  # the fixtures' types; pytest finds the fixtures by name
    from stack_support import Stack

    from ..conftest import BrokerListener, Scripted, Skyhaul

pytestmark = pytest.mark.integration

HOME = (32.0, 34.8)
ROUTE = [Waypoint(lat=32.01, lon=34.8, altitude_m=40)]


def _add_drone_in_state(skyhaul: Skyhaul, flight_state: str | None) -> str:
    """A drone row of its own namespace, in ``flight_state`` as the ingestor last saw it (or
    with no state at all)."""
    drone_id = f"m{secrets.token_hex(3)}-d001"
    with skyhaul.database() as db:
        db.add(Drone(id=drone_id, name="Test drone", home_lat=HOME[0], home_lon=HOME[1]))
        db.commit()
    if flight_state is not None:
        skyhaul.set_live_state(drone_id, {"flight_state": flight_state})
    return drone_id


def _launch_commands(skyhaul: Skyhaul, mission_id: str) -> int:
    with skyhaul.database() as db:
        return db.scalar(
            select(func.count())
            .select_from(Command)
            .where(Command.mission_id == uuid.UUID(mission_id))
        )


def _partial_launch_headers(headers: Mapping[str, str]) -> tuple[str, str, str]:
    return (
        headers["x-mission-id"],
        headers["x-confirmed-command-ids"],
        headers["x-dispatch-uncertain"],
    )


@pytest.mark.parametrize("flight_state", ["LANDED", None], ids=["another state", "no state"])
def test_a_drone_not_in_the_reviewed_state_is_409_with_no_mission_and_no_command(
    skyhaul: Skyhaul, dispatcher: SkyhaulApi, broker: BrokerListener, flight_state: str | None
) -> None:
    drone_id = _add_drone_in_state(skyhaul, flight_state)
    broker.listen(drone_id)

    response = dispatcher.missions.create(
        drone_id, ROUTE, start=True, expected_flight_state="ARMED"
    )

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.error == "flight_state_changed"
    assert dispatcher.missions.list(drone_id=drone_id).data.items == ()
    fence = dispatcher.drones.send(drone_id, "LAND").data
    assert [p.envelope["msg_id"] for p in broker.until(fence.id)] == [fence.id]


@pytest.mark.parametrize(
    ("reviewed", "sequence"),
    [("LANDED", ["ARM", "START_MISSION"]), ("ARMED", ["START_MISSION"])],
)
def test_the_launch_publishes_the_sequence_of_the_reviewed_state(
    skyhaul: Skyhaul,
    dispatcher: SkyhaulApi,
    broker: BrokerListener,
    reviewed: str,
    sequence: list[str],
) -> None:
    drone_id = _add_drone_in_state(skyhaul, reviewed)
    broker.listen(drone_id)

    launched = dispatcher.missions.create(
        drone_id, ROUTE, start=True, expected_flight_state=reviewed
    )
    fence = dispatcher.drones.send(drone_id, "LAND").data

    assert launched.status_code == HTTPStatus.CREATED
    mission = launched.data.mission
    assert mission.state is MissionState.DISPATCHING
    published = broker.until(fence.id)[:-1]
    assert [p.routing_key for p in published] == [f"drone.{drone_id}.{t}" for t in sequence]
    payload = published[-1].envelope["payload"]
    assert isinstance(payload, dict)
    assert payload["mission_id"] == mission.id


def test_a_start_mission_the_broker_returned_is_503_naming_the_confirmed_arm(
    skyhaul_on: Callable[[Config], AbstractContextManager[Skyhaul]],
    stack: Stack,
    vhost_without_queues: str,
    broker_without_queues: BrokerListener,
) -> None:
    # Only ARM has a queue on this vhost: the broker confirms it and returns START_MISSION.
    with skyhaul_on(stack.config(rabbitmq_vhost=vhost_without_queues)) as skyhaul:
        dispatcher = skyhaul.actor(Role.DISPATCHER).api
        drone_id = _add_drone_in_state(skyhaul, "LANDED")
        broker_without_queues.listen(drone_id, only="ARM")

        response = dispatcher.missions.create(
            drone_id, ROUTE, start=True, expected_flight_state="LANDED"
        )

        assert response.status_code == HTTPStatus.SERVICE_UNAVAILABLE
        assert response.error == "command_not_sent"
        (mission,) = dispatcher.missions.list(drone_id=drone_id).data.items
        arm = broker_without_queues.next()
        assert arm.routing_key == f"drone.{drone_id}.ARM"
        assert _partial_launch_headers(response.headers) == (
            mission.id,
            arm.envelope["msg_id"],
            "false",
        )
        assert (mission.state, mission.failure_reason) == (MissionState.FAILED, "command_not_sent")


def test_a_replay_of_a_partial_launch_answers_the_same_503_and_sends_nothing_again(
    skyhaul_on: Callable[[Config], AbstractContextManager[Skyhaul]],
    stack: Stack,
    vhost_without_queues: str,
    broker_without_queues: BrokerListener,
) -> None:
    with skyhaul_on(stack.config(rabbitmq_vhost=vhost_without_queues)) as skyhaul:
        missions = skyhaul.actor(Role.DISPATCHER).api.missions
        drone_id = _add_drone_in_state(skyhaul, "LANDED")
        broker_without_queues.listen(drone_id, only="ARM")
        key = secrets.token_hex(8)

        def launch() -> ApiResponse[MissionDispatch]:
            return missions.create(
                drone_id, ROUTE, start=True, idempotency_key=key, expected_flight_state="LANDED"
            )

        original, replay = launch(), launch()

        for response in (original, replay):
            assert response.status_code == HTTPStatus.SERVICE_UNAVAILABLE
            assert response.error == "command_not_sent"
        mission_id, confirmed, uncertain = _partial_launch_headers(original.headers)
        assert uncertain == "false"  # the broker returned START_MISSION: it was never sent
        # The replay cannot know what the broker did with what it never confirmed.
        assert _partial_launch_headers(replay.headers) == (mission_id, confirmed, "true")
        assert _launch_commands(skyhaul, mission_id) == 2  # ARM and START_MISSION, once


def test_a_start_mission_whose_deadline_passed_is_503_and_marked_uncertain(
    skyhaul_on_script: Callable[..., AbstractContextManager[Scripted]],
) -> None:
    with skyhaul_on_script("confirmed", "expired") as scripted:
        dispatcher = scripted.skyhaul.actor(Role.DISPATCHER).api
        drone_id = _add_drone_in_state(scripted.skyhaul, "LANDED")

        response = dispatcher.missions.create(
            drone_id, ROUTE, start=True, expected_flight_state="LANDED"
        )

        assert response.status_code == HTTPStatus.SERVICE_UNAVAILABLE
        assert response.error == "command_not_sent"
        (mission,) = dispatcher.missions.list(drone_id=drone_id).data.items
        assert [kind for kind, _ in scripted.sent] == ["ARM", "START_MISSION"]
        assert _partial_launch_headers(response.headers) == (
            mission.id,
            scripted.sent[0][1],
            "true",
        )
        assert (mission.state, mission.failure_reason) == (MissionState.FAILED, "command_not_sent")
