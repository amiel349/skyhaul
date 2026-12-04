"""Verify confirmation outcomes at the Fleet HTTP boundary."""

from collections.abc import Callable, Iterator
from dataclasses import replace
from typing import Any
from uuid import uuid4

import httpx
import pytest
from skyhaul_copilot.access import ChatError
from skyhaul_copilot.proposals import execute
from skyhaul_copilot.steps import Step

DRONE = "sbaaaaaaaaaa-d001"
LANDED = Step(
    "create_and_start_mission", DRONE, "Arm and launch", ("azrieli-towers",), arms_drone=True
)
PLANNED = Step("create_mission", DRONE, "Plan only", ("azrieli-towers",))

Run = Callable[..., dict[str, Any]]


@pytest.fixture
def dispatch() -> Iterator[Run]:
    replies: list[httpx.Response | httpx.RequestError] = []

    def respond(request: httpx.Request) -> httpx.Response:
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
    return httpx.Response(409, json={"error": "flight_state_changed"})


def test_fleet_launch_precondition_conflict_expires_first_step(
    dispatch: Run, changed: httpx.Response
) -> None:
    with pytest.raises(ChatError) as error:
        dispatch((LANDED,), changed)

    assert (error.value.status, error.value.code) == (409, "proposal_changed")


@pytest.fixture
def created() -> httpx.Response:
    return httpx.Response(
        201, json={"mission": {"id": str(uuid4()), "drone_id": DRONE}, "commands": []}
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
        503,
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
    [httpx.ReadTimeout("test timeout"), httpx.Response(201, content=b"?"), httpx.Response(502)],
)
def test_unknown_dispatch_outcome_is_marked_uncertain(
    dispatch: Run, reply: httpx.Response | httpx.RequestError
) -> None:
    assert dispatch((LANDED,), reply)["failed"]["uncertain"] is True


def test_validation_rejection_is_definitive(dispatch: Run) -> None:
    assert dispatch((LANDED,), httpx.Response(422))["failed"]["uncertain"] is False


@pytest.fixture(params=[["START_MISSION"], ["ARM", "START_MISSION"]])
def unreviewed(request: pytest.FixtureRequest) -> tuple[Step, httpx.Response]:
    returned = request.param
    step = LANDED if len(returned) == 1 else replace(LANDED, arms_drone=False)
    return step, httpx.Response(
        201,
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
