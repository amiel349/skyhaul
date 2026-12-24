"""The point the visitor picked with Pick on map: accepted only inside the demo area, shown to
the model only as the place map-pin, and flown to with its own coordinates (ADR 0025)."""

import json
from collections.abc import Callable
from http import HTTPStatus
from pathlib import Path

import pytest
from copilot_fakes.fake_fleet import Visitor, drone

from .conftest import Copilot, Options, actions, answer

pytestmark = pytest.mark.integration

PIN = {"lat": 32.0812, "lon": 34.8034}
OUTSIDE = "Pick a point inside the demo area."
NO_PIN = "Pick a point with Pick on map first, then ask again."


def _fly_here(visitor: Visitor) -> dict[str, object]:
    return {"type": "fly_to", "drone_id": visitor.own, "place_id": "map-pin"}


@pytest.mark.parametrize(
    "point",
    [
        {"lat": 32.2, "lon": 34.8},
        {"lat": 32.08, "lon": 34.78},
        {"lat": "32.08", "lon": 34.8},
        {"lat": True, "lon": 34.8},
        {"lat": 32.08},
        {"lat": 32.08, "lon": 34.8, "alt": 40},
        [32.08, 34.8],
        None,
    ],
    ids=["north", "west", "string", "boolean", "no-lon", "extra-key", "list", "null"],
)
def test_a_map_point_must_be_a_lat_lon_pair_inside_the_demo_area(
    copilot: Copilot, point: object
) -> None:
    content = json.dumps({"text": "Fly drone 1 here", "map_point": point}).encode()

    answer_ = copilot.as_(copilot.visitor()).send_raw(content, watch=[OUTSIDE])

    assert (answer_.status, answer_.error, answer_.mentioned) == (
        HTTPStatus.UNPROCESSABLE_ENTITY,
        "invalid_message",
        {OUTSIDE},
    )


def test_a_refused_map_point_uses_none_of_the_visitors_budget(
    copilot_with: Callable[[Options], Copilot],
) -> None:
    copilot = copilot_with(Options(visitor_limits=(1, 30)))
    client = copilot.as_(copilot.visitor())
    outside = json.dumps({"text": "Fly drone 1 here", "map_point": {"lat": 32.2, "lon": 34.8}})
    refusals = [client.send_raw(outside.encode()).status for _ in range(2)]

    reply = client.say("Is it landed?")

    assert (refusals, reply["kind"]) == (
        [HTTPStatus.UNPROCESSABLE_ENTITY, HTTPStatus.UNPROCESSABLE_ENTITY],
        "text",
    )


@pytest.mark.parametrize(
    "number", [b"NaN", b"Infinity", b"1" + b"0" * 400], ids=["nan", "infinity", "huge"]
)
def test_a_map_point_coordinate_must_be_a_finite_number(copilot: Copilot, number: bytes) -> None:
    content = b'{"text":"Fly drone 1 here","map_point":{"lat":' + number + b',"lon":34.8}}'

    answer_ = copilot.as_(copilot.visitor()).send_raw(content)

    assert answer_.status == HTTPStatus.UNPROCESSABLE_ENTITY


def test_a_point_on_the_demo_area_edge_is_accepted(copilot: Copilot) -> None:
    bounds = json.loads(Path("contracts/geo/demo-area.v1.json").read_text())["bounds"]
    corner = {"lat": bounds["lat_max"], "lon": bounds["lon_min"]}

    reply = copilot.as_(copilot.visitor()).say("Is it landed?", map_point=corner)

    assert reply["kind"] == "text"


def test_the_model_sees_the_picked_point_only_as_the_place_map_pin(copilot: Copilot) -> None:
    visitor = copilot.visitor()
    visitor.drones = [
        drone(
            visitor.own,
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
    copilot.model.script("How far is it to here?", answer("About 2 km."))

    copilot.as_(visitor).say("How far is it to here?", adult_notice_accepted=True, map_point=PIN)

    facts = copilot.model.sandbox_data("How far is it to here?")
    pin = next(place for place in facts["places"] if place["id"] == "map-pin")
    assert set(pin) == {"id", "name", "aliases", "closest_drone"}
    assert "map-pin" in facts["drones"][0]["to_places"]
    sent = json.dumps(copilot.model.calls("How far is it to here?"))
    assert not any(str(coordinate) in sent for coordinate in PIN.values())


def test_without_a_map_point_the_model_gets_no_map_pin(copilot: Copilot) -> None:
    copilot.model.script("Is it landed?", answer("Yes."))

    copilot.as_(copilot.visitor()).say("Is it landed?", adult_notice_accepted=True)

    assert "map-pin" not in json.dumps(copilot.model.sandbox_data("Is it landed?"))


def test_a_flight_to_the_map_pin_shows_the_point_and_flies_to_it(copilot: Copilot) -> None:
    visitor = copilot.visitor()
    copilot.model.script("Fly drone 1 here", actions(_fly_here(visitor)))

    reply = copilot.as_(visitor).say("Fly drone 1 here", adult_notice_accepted=True, map_point=PIN)
    copilot.as_(visitor).confirm_answer(str(reply["proposal_id"]))

    (step,) = reply["steps"]
    assert "the point you picked on the map (32.0812, 34.8034)" in step["description"]
    (sent,) = visitor.writes()
    assert sent.body["waypoints"] == [{**PIN, "altitude_m": 40.0}]


def test_a_planned_mission_can_stop_at_the_map_pin(copilot: Copilot) -> None:
    visitor = copilot.visitor()
    text = "Plan Sarona then here for drone 1"
    stops = ["sarona-market", "map-pin"]
    copilot.model.script(
        text, actions({"type": "plan_mission", "drone_id": visitor.own, "place_ids": stops})
    )

    reply = copilot.as_(visitor).say(text, adult_notice_accepted=True, map_point=PIN)
    copilot.as_(visitor).confirm_answer(str(reply["proposal_id"]))

    (sent,) = visitor.writes()
    assert sent.body["waypoints"][1] == {**PIN, "altitude_m": 40.0}


def test_the_map_pin_without_a_map_point_asks_for_a_click(copilot: Copilot) -> None:
    visitor = copilot.visitor()
    copilot.model.script("Fly drone 1 there again", actions(_fly_here(visitor)))

    reply = copilot.as_(visitor).say("Fly drone 1 there again", adult_notice_accepted=True)

    assert reply == {"kind": "text", "text": NO_PIN}


def test_memory_keeps_the_map_pin_but_never_the_point(copilot: Copilot) -> None:
    visitor = copilot.visitor()
    copilot.model.script("Fly drone 1 here", actions(_fly_here(visitor)))
    copilot.model.script("And again", answer("OK."))
    copilot.as_(visitor).say("Fly drone 1 here", adult_notice_accepted=True, map_point=PIN)

    copilot.as_(visitor).say("And again", adult_notice_accepted=True)

    (_, model) = copilot.model.history("And again")
    assert model["proposed"] == [_fly_here(visitor)]
    assert str(PIN["lat"]) not in json.dumps(copilot.model.history("And again"))


HERE = [
    "Fly drone 1 here",
    "fly drone 1 to here",
    "send drone 1 to there",
    "Fly drone 1 to this point",
    "Send drone 1 to the pin",
]


@pytest.mark.parametrize("text", HERE)
def test_the_rules_fly_here_with_a_map_point(copilot: Copilot, text: str) -> None:
    reply = copilot.as_(copilot.visitor()).say(text, map_point=PIN)

    assert "the point you picked on the map" in reply["steps"][0]["description"]


@pytest.mark.parametrize("text", HERE)
def test_the_rules_ask_for_a_click_without_a_map_point(copilot: Copilot, text: str) -> None:
    reply = copilot.as_(copilot.visitor()).say(text)

    assert reply["text"] == NO_PIN
