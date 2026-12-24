"""Proposals and confirm: a flight is a card until the visitor presses Confirm, and then copilot
sends exactly the card's steps to the fleet with the visitor's token, each once. What copilot
sent is what the fake fleet recorded."""

import uuid
from collections.abc import Callable
from http import HTTPStatus

import pytest
from copilot_fakes.fake_fleet import Visitor, drone, mission

from tests.client.refusal import refused

from .conftest import Copilot, Options, actions, closed_port

pytestmark = pytest.mark.integration

TO_AZRIELI = "Send drone 1 to Azrieli"
AZRIELI = {"lat": 32.074, "lon": 34.7912, "altitude_m": 40.0}


def _propose(copilot: Copilot, visitor: Visitor, text: str = TO_AZRIELI) -> str:
    return str(copilot.as_(visitor).say(text)["proposal_id"])


def _on_patrol(copilot: Copilot) -> Visitor:
    """Flying an active mission."""
    visitor = copilot.visitor()
    patrol = mission(visitor.own, "ACTIVE")
    visitor.missions = [patrol]
    visitor.drones = [
        drone(visitor.own, flight_state="FLYING", armed=True, mission_id=patrol["id"])
    ]
    return visitor


def test_confirm_creates_and_starts_a_one_stop_mission(copilot: Copilot) -> None:
    visitor = copilot.visitor()
    proposal = _propose(copilot, visitor)

    copilot.as_(visitor).confirm_answer(proposal)

    (sent,) = visitor.writes()
    assert (sent.path, sent.body) == (
        "missions",
        {
            "drone_id": visitor.own,
            "start": True,
            "expected_flight_state": "LANDED",
            "waypoints": [AZRIELI],
        },
    )


def test_confirm_sends_each_step_once_with_its_idempotency_key_and_the_callers_token(
    copilot: Copilot,
) -> None:
    visitor = copilot.visitor()
    proposal = _propose(copilot, visitor)

    copilot.as_(visitor).confirm_answer(proposal)

    (sent,) = visitor.writes()
    assert sent.idempotency_key == f"copilot-{uuid.UUID(proposal).hex}-0"
    assert sent.authorization == visitor.authorization


def test_confirm_accepts_a_proposal_whose_estimate_changed(copilot: Copilot) -> None:
    visitor = copilot.visitor()
    visitor.drones = [
        drone(
            visitor.own,
            home={"lat": 32.065, "lon": 34.7912},
            position={
                "lat": 32.065,
                "lon": 34.7912,
                "altitude_m": 0.0,
                "heading_deg": 0,
                "ground_speed_mps": 0,
            },
            cruise_mps=5.0,
        )
    ]
    proposal = _propose(copilot, visitor)
    # The drone drifted 100 m: a new estimate, but the same operation.
    visitor.state(visitor.own)["position"]["lat"] = 32.0659  # type: ignore[index]

    reply = copilot.as_(visitor).confirm_answer(proposal)

    assert len(reply["accepted"]) == 1


def test_another_user_can_neither_read_nor_use_a_proposal(copilot: Copilot) -> None:
    owner = copilot.visitor()
    other = copilot.visitor(namespace=owner.namespace, drones=list(owner.drones))
    proposal = _propose(copilot, owner)

    with refused(HTTPStatus.NOT_FOUND):
        copilot.as_(other).confirm(proposal)
    copilot.as_(owner).confirm_answer(proposal)

    assert (other.writes(), len(owner.writes())) == ([], 1)


def test_a_used_proposal_is_gone(copilot: Copilot) -> None:
    visitor = copilot.visitor()
    proposal = _propose(copilot, visitor)
    copilot.as_(visitor).confirm_answer(proposal)

    with refused(HTTPStatus.NOT_FOUND):
        copilot.as_(visitor).confirm(proposal)
    assert len(visitor.writes()) == 1


def test_confirm_refuses_when_the_flight_steps_changed(copilot: Copilot) -> None:
    visitor = copilot.visitor()
    proposal = _propose(copilot, visitor)
    visitor.state(visitor.own)["flight_state"] = "HOVERING"

    with refused(HTTPStatus.CONFLICT, "proposal_changed"):
        copilot.as_(visitor).confirm(proposal)
    assert visitor.writes() == []


def test_confirm_refuses_when_another_mission_became_active(copilot: Copilot) -> None:
    visitor = _on_patrol(copilot)
    proposal = _propose(copilot, visitor)
    other = mission(visitor.own, "ACTIVE")
    visitor.missions = [other]
    visitor.state(visitor.own)["mission_id"] = other["id"]

    with refused(HTTPStatus.CONFLICT, "proposal_changed"):
        copilot.as_(visitor).confirm(proposal)
    assert visitor.writes() == []


def test_a_patrol_proposal_shows_its_steps_in_order(copilot: Copilot) -> None:
    reply = copilot.as_(_on_patrol(copilot)).say(TO_AZRIELI)

    assert [step["operation"] for step in reply["steps"]] == ["abort_return_home", "goto"]
    assert "patrol" in reply["steps"][0]["description"]
    assert "Azrieli Towers" in reply["steps"][1]["description"]


def test_confirming_a_patrol_aborts_it_before_the_goto(copilot: Copilot) -> None:
    visitor = _on_patrol(copilot)
    proposal = _propose(copilot, visitor)

    copilot.as_(visitor).confirm_answer(proposal)

    assert [sent.path for sent in visitor.writes()] == [
        f"missions/{visitor.missions[0]['id']}/abort",
        f"drones/{visitor.own}/commands",
    ]


def test_a_partial_failure_keeps_the_abort_it_sent(copilot: Copilot) -> None:
    visitor = _on_patrol(copilot)
    proposal = _propose(copilot, visitor)
    visitor.override(
        f"drones/{visitor.own}/commands", HTTPStatus.SERVICE_UNAVAILABLE, method="POST"
    )

    reply = copilot.as_(visitor).confirm_answer(proposal)

    (abort,) = reply["accepted"]
    assert abort["step"]["operation"] == "abort_return_home"
    assert len(abort["command_ids"]) == 1
    assert reply["failed"]["step"]["operation"] == "goto"


def test_a_failed_first_step_reports_nothing_accepted(copilot: Copilot) -> None:
    visitor = copilot.visitor()
    visitor.state(visitor.own)["flight_state"] = "HOVERING"
    proposal = _propose(copilot, visitor)
    visitor.override(
        f"drones/{visitor.own}/commands", HTTPStatus.SERVICE_UNAVAILABLE, method="POST"
    )

    reply = copilot.as_(visitor).confirm_answer(proposal)

    assert reply["accepted"] == []
    assert reply["failed"]["step"]["operation"] == "goto"


def test_a_failed_step_stops_the_ones_after_it(copilot: Copilot) -> None:
    visitor = _on_patrol(copilot)
    proposal = _propose(copilot, visitor)
    visitor.override(
        f"missions/{visitor.missions[0]['id']}/abort", HTTPStatus.SERVICE_UNAVAILABLE, method="POST"
    )

    copilot.as_(visitor).confirm_answer(proposal)

    (sent,) = visitor.writes()
    assert sent.body == {"action": "RETURN_HOME"}


def test_planning_a_mission_does_not_launch_it(copilot: Copilot) -> None:
    visitor = copilot.visitor()
    proposal = _propose(copilot, visitor, "Plan a mission for drone 1 to Azrieli")

    reply = copilot.as_(visitor).confirm_answer(proposal)

    (sent,) = visitor.writes()
    assert sent.body["start"] is False
    assert reply["accepted"][0]["command_ids"] == []


@pytest.mark.parametrize(
    ("text", "kind"), [("Land drone 1", "LAND"), ("Return drone 1 home", "RETURN_HOME")]
)
def test_a_single_movement_sends_the_matching_command(
    copilot: Copilot, text: str, kind: str
) -> None:
    visitor = copilot.visitor()
    visitor.state(visitor.own)["flight_state"] = "HOVERING"
    proposal = _propose(copilot, visitor, text)

    copilot.as_(visitor).confirm_answer(proposal)

    (sent,) = visitor.writes()
    assert (sent.path, sent.body["type"]) == (f"drones/{visitor.own}/commands", kind)


def test_an_unknown_flight_state_proposes_no_flight(copilot: Copilot) -> None:
    visitor = copilot.visitor()
    visitor.state(visitor.own)["flight_state"] = "UNKNOWN"

    reply = copilot.as_(visitor).say(TO_AZRIELI)

    assert reply["kind"] == "text"
    assert "isn't ready" in reply["text"]


def test_two_flights_for_one_drone_are_not_proposed(copilot: Copilot) -> None:
    visitor = copilot.visitor()
    text = "Fly drone 1 to Azrieli and then Sarona"
    copilot.model.script(
        text,
        actions(
            {"type": "fly_to", "drone_id": visitor.own, "place_id": "azrieli-towers"},
            {"type": "fly_to", "drone_id": visitor.own, "place_id": "sarona-market"},
        ),
    )

    reply = copilot.as_(visitor).say(text, adult_notice_accepted=True)

    assert reply == {"kind": "text", "text": "Ask for one movement at a time for each drone."}


def _start_harbor_loop(copilot: Copilot, visitor: Visitor) -> str:
    planned = mission(visitor.own)
    visitor.missions = [planned]
    text = "Launch the harbor loop"
    copilot.model.script(text, actions({"type": "start_mission", "mission_id": planned["id"]}))
    reply = copilot.as_(visitor).say(text, adult_notice_accepted=True)
    assert reply["steps"][0]["operation"] == "start_mission"
    return str(reply["proposal_id"])


def test_confirm_starts_the_planned_mission(copilot: Copilot) -> None:
    visitor = copilot.visitor()
    proposal = _start_harbor_loop(copilot, visitor)

    reply = copilot.as_(visitor).confirm_answer(proposal)

    planned = visitor.missions[0]["id"]
    assert [sent.path for sent in visitor.writes()] == [f"missions/{planned}/start"]
    assert reply["accepted"][0]["mission_id"] == planned


def test_confirm_refuses_a_mission_that_started_since_the_card(copilot: Copilot) -> None:
    visitor = copilot.visitor()
    proposal = _start_harbor_loop(copilot, visitor)
    visitor.missions[0]["state"] = "ACTIVE"

    with refused(HTTPStatus.CONFLICT, "proposal_changed"):
        copilot.as_(visitor).confirm(proposal)
    assert visitor.writes() == []


def test_a_mission_the_fleet_does_not_show_the_caller_is_refused(copilot: Copilot) -> None:
    text = "Abort that mission"
    copilot.model.script(text, actions({"type": "abort_mission", "mission_id": str(uuid.uuid4())}))

    reply = copilot.as_(copilot.visitor()).say(text, adult_notice_accepted=True)

    assert reply == {"kind": "text", "text": "Choose a mission of your running sandbox."}


def test_without_redis_confirm_is_refused_and_sends_nothing(
    copilot: Copilot, copilot_with: Callable[[Options], Copilot]
) -> None:
    visitor = copilot.visitor()
    proposal = _propose(copilot, visitor)
    without_redis = copilot_with(Options(redis_port=closed_port()))

    answer = without_redis.as_(visitor).ask_to_confirm(proposal)

    assert (answer.status, answer.error) == (HTTPStatus.SERVICE_UNAVAILABLE, "chat_unavailable")
    assert visitor.writes() == []
