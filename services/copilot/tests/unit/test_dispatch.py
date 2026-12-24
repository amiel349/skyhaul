"""Verify confirmation outcomes at the Fleet HTTP boundary."""

import json
from collections.abc import Callable, Iterator
from dataclasses import replace
from http import HTTPStatus
from typing import Any
from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest
import redis
from skyhaul_copilot.access import ChatError, Owner
from skyhaul_copilot.proposals import Proposals, execute
from skyhaul_copilot.steps import Step

DRONE = "sbaaaaaaaaaa-d001"
LANDED = Step(
    "create_and_start_mission", DRONE, "Arm and launch", ("azrieli-towers",), arms_drone=True
)
PLANNED = Step("create_mission", DRONE, "Plan only", ("azrieli-towers",))

Run = Callable[..., dict[str, Any]]


@pytest.fixture
def sent() -> list[httpx.Request]:
    return []


@pytest.fixture
def dispatch(sent: list[httpx.Request]) -> Iterator[Run]:
    replies: list[httpx.Response | httpx.RequestError] = []

    def respond(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        reply = replies.pop(0)
        if isinstance(reply, httpx.RequestError):
            raise reply
        return reply

    with httpx.Client(base_url="http://fleet/", transport=httpx.MockTransport(respond)) as client:

        def run(
            steps: tuple[Step, ...], *responses: httpx.Response | httpx.RequestError
        ) -> dict[str, Any]:
            replies.extend(responses)
            return execute(client, uuid4(), steps)

        yield run


@pytest.fixture
def changed() -> httpx.Response:
    return httpx.Response(HTTPStatus.CONFLICT, json={"error": "flight_state_changed"})


def test_fleet_launch_precondition_conflict_expires_first_step(
    dispatch: Run, changed: httpx.Response
) -> None:
    with pytest.raises(ChatError) as error:
        dispatch((LANDED,), changed)

    assert (error.value.status, error.value.code) == (HTTPStatus.CONFLICT, "proposal_changed")


@pytest.fixture
def created() -> httpx.Response:
    return httpx.Response(
        HTTPStatus.CREATED,
        json={"mission": {"id": str(uuid4()), "drone_id": DRONE}, "commands": []},
    )


def test_late_precondition_conflict_preserves_earlier_step(
    dispatch: Run, changed: httpx.Response, created: httpx.Response
) -> None:
    result = dispatch((PLANNED, LANDED), created, changed)

    assert result["accepted"][0]["mission_id"] == created.json()["mission"]["id"]
    assert result["failed"]["step"] == LANDED.card()
    assert result["failed"]["uncertain"] is False


@pytest.fixture(params=[False, True])
def partial(request: pytest.FixtureRequest) -> httpx.Response:
    return httpx.Response(
        HTTPStatus.SERVICE_UNAVAILABLE,
        headers={
            "X-Mission-Id": str(uuid4()),
            "X-Confirmed-Command-Ids": str(uuid4()),
            "X-Dispatch-Uncertain": str(request.param).lower(),
        },
    )


def test_failed_launch_preserves_confirmed_command_ids(
    dispatch: Run, partial: httpx.Response
) -> None:
    failed = dispatch((LANDED,), partial)["failed"]

    assert (failed["mission_id"], failed["command_ids"], failed["uncertain"]) == (
        partial.headers["X-Mission-Id"],
        [partial.headers["X-Confirmed-Command-Ids"]],
        partial.headers["X-Dispatch-Uncertain"] == "true",
    )


@pytest.mark.parametrize(
    "reply",
    [
        httpx.ReadTimeout("test timeout"),
        httpx.Response(HTTPStatus.CREATED, content=b"?"),
        httpx.Response(HTTPStatus.BAD_GATEWAY),
    ],
)
def test_unknown_dispatch_outcome_is_marked_uncertain(
    dispatch: Run, reply: httpx.Response | httpx.RequestError
) -> None:
    assert dispatch((LANDED,), reply)["failed"]["uncertain"] is True


def test_validation_rejection_is_definitive(dispatch: Run) -> None:
    assert (
        dispatch((LANDED,), httpx.Response(HTTPStatus.UNPROCESSABLE_ENTITY))["failed"]["uncertain"]
        is False
    )


@pytest.fixture(params=[["START_MISSION"], ["ARM", "START_MISSION"]])
def unreviewed(request: pytest.FixtureRequest) -> tuple[Step, httpx.Response]:
    returned = request.param
    step = LANDED if len(returned) == 1 else replace(LANDED, arms_drone=False)
    return step, httpx.Response(
        HTTPStatus.CREATED,
        json={
            "mission": {"id": str(uuid4()), "drone_id": DRONE},
            "commands": [
                {"id": str(uuid4()), "type": kind, "drone_id": DRONE} for kind in returned
            ],
        },
    )


def test_unreviewed_launch_sequence_is_never_accepted(
    dispatch: Run, unreviewed: tuple[Step, httpx.Response]
) -> None:
    step, response = unreviewed
    assert dispatch((step,), response)["failed"]["uncertain"] is True


TAKEOFF = Step("takeoff", DRONE, "Arm and take off", arms_drone=True)
MISSION = uuid4()
START = Step("start_mission", DRONE, "Launch the planned mission", mission_id=MISSION)


def command(kind: str) -> httpx.Response:
    return httpx.Response(
        HTTPStatus.ACCEPTED, json={"id": str(uuid4()), "type": kind, "drone_id": DRONE}
    )


def test_a_takeoff_from_the_ground_sends_arm_then_takeoff_with_their_own_keys(
    dispatch: Run, sent: list[httpx.Request]
) -> None:
    result = dispatch((TAKEOFF,), command("ARM"), command("TAKEOFF"))

    bodies = [json.loads(request.content) for request in sent]
    assert bodies == [
        {"type": "ARM", "payload": {}},
        {"type": "TAKEOFF", "payload": {"altitude_m": 40.0}},
    ]
    keys = [request.headers["Idempotency-Key"] for request in sent]
    assert keys[0] == keys[1] + "-arm"
    assert len(result["accepted"][0]["command_ids"]) == 2


def test_a_failed_takeoff_after_arm_reports_the_arm_command(dispatch: Run) -> None:
    arm = command("ARM")

    failed = dispatch((TAKEOFF,), arm, httpx.Response(HTTPStatus.SERVICE_UNAVAILABLE))["failed"]

    assert (failed["command_ids"], failed["uncertain"]) == ([arm.json()["id"]], True)


@pytest.mark.parametrize("kinds", [["START_MISSION"], ["ARM", "START_MISSION"]])
def test_starting_a_planned_mission_accepts_the_launch_fleet_chose(
    dispatch: Run, sent: list[httpx.Request], kinds: list[str]
) -> None:
    started = httpx.Response(
        HTTPStatus.ACCEPTED,
        json={
            "mission": {"id": str(MISSION), "drone_id": DRONE},
            "commands": [{"id": str(uuid4()), "type": k, "drone_id": DRONE} for k in kinds],
        },
    )

    result = dispatch((START,), started)

    (request,) = sent
    assert request.url.path == f"/missions/{MISSION}/start"
    assert result["accepted"][0]["mission_id"] == str(MISSION)


def test_a_rate_limit_part_way_keeps_the_accepted_steps(dispatch: Run) -> None:
    speeds = tuple(Step("set_speed", DRONE, f"Speed {n}", speed_mps=float(n)) for n in range(1, 4))

    result = dispatch(
        speeds,
        command("SET_SPEED"),
        command("SET_SPEED"),
        httpx.Response(HTTPStatus.TOO_MANY_REQUESTS),
    )

    assert len(result["accepted"]) == 2
    assert result["failed"]["reason"] == "The fleet API rate limit was reached."
    assert result["failed"]["uncertain"] is False


def test_a_stored_point_outside_the_demo_area_is_refused_on_take() -> None:
    record = {
        "actions": [{"type": "fly_to", "drone_id": DRONE, "place_id": "map-pin"}],
        "steps": [],
        "map_pin": {"lat": 0.0, "lon": 0.0},
    }
    cache = Mock(spec=redis.Redis)
    cache.getdel.return_value = json.dumps(record).encode()

    with pytest.raises(ChatError) as error:
        Proposals(cache).take(Owner(uuid4(), "sbaaaaaaaaaa", (DRONE,)), uuid4())

    assert error.value.status == HTTPStatus.SERVICE_UNAVAILABLE
