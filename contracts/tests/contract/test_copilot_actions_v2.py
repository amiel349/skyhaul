"""Copilot actions v2: what the model may return (ADR 0025). v1 stays for the rules parser."""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

CONTRACTS = Path(__file__).resolve().parents[2]
DRONE = "sbaaaaaaaaaa-d001"
MISSION = "0a1b2c3d-0000-4000-8000-00000000abcd"
ANSWER = {"type": "answer", "text": "Drone 1 is landed."}
FLIGHT = {"type": "fly_to", "drone_id": DRONE, "place_id": "azrieli-towers"}
CLARIFY = {"type": "clarify", "question": "Which drone?", "choices": ["Drone 1", "Drone 2"]}
TYPES = [
    "fly_to",
    "return_home",
    "land",
    "plan_mission",
    "takeoff",
    "set_speed",
    "start_mission",
    "abort_mission",
    "answer",
    "clarify",
]
COORDINATE_NAMES = {"lat", "lon", "latitude", "longitude", "altitude_m", "coordinates", "position"}


def _load(path: str) -> dict[str, Any]:
    return json.loads((CONTRACTS / path).read_text())


@pytest.fixture(scope="module")
def schema() -> dict[str, Any]:
    return _load("copilot/actions.v2.schema.json")


@pytest.fixture(scope="module")
def validator(schema: dict[str, Any]) -> Draft202012Validator:
    return Draft202012Validator(schema)


def _variants(schema: dict[str, Any]) -> list[dict[str, Any]]:
    variants: list[dict[str, Any]] = schema["properties"]["actions"]["items"]["oneOf"]
    return variants


def _walk(node: object) -> Iterator[dict[str, Any]]:
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for item in node:
            yield from _walk(item)


def _keywords(schema: dict[str, Any]) -> set[str]:
    """Schema keywords in use. Names under `properties` are property names, not keywords."""
    found = set(schema)
    for key, value in schema.items():
        if key == "properties":
            for sub in value.values():
                found |= _keywords(sub)
        elif key in {"items", "not"}:
            found |= _keywords(value)
        elif key in {"oneOf", "anyOf", "allOf"}:
            for sub in value:
                found |= _keywords(sub)
    return found


def _gemini(node: object) -> object:
    """The conversion ADR 0022 and gemini.py document: oneOf becomes anyOf, const becomes a
    one-value enum, $schema is dropped. The provider test proves gemini.py does this."""
    if isinstance(node, list):
        return [_gemini(item) for item in node]
    if not isinstance(node, dict):
        return node
    result = {
        ("anyOf" if key == "oneOf" else key): _gemini(value)
        for key, value in node.items()
        if key not in {"$schema", "const"}
    }
    if "const" in node:
        result["enum"] = [node["const"]]
    return result


GOOD_ACTIONS = [
    FLIGHT,
    FLIGHT | {"place_id": "map-pin"},
    {"type": "return_home", "drone_id": DRONE},
    {"type": "land", "drone_id": DRONE},
    {"type": "plan_mission", "drone_id": DRONE, "place_ids": ["azrieli-towers", "map-pin"]},
    {"type": "takeoff", "drone_id": DRONE},
    {"type": "set_speed", "drone_id": DRONE, "speed_mps": 0.5},
    {"type": "set_speed", "drone_id": DRONE, "speed_mps": 20},
    {"type": "start_mission", "mission_id": MISSION},
    {"type": "abort_mission", "mission_id": MISSION},
    ANSWER,
    CLARIFY,
    CLARIFY | {"choices": ["Drone 1", "Drone 2", "Drone 3", "All drones"]},
]


def test_schema_is_valid_draft_2020_12(schema: dict[str, Any]) -> None:
    Draft202012Validator.check_schema(schema)


@pytest.mark.parametrize("action", GOOD_ACTIONS, ids=lambda a: f"{a['type']}")
def test_accepts_each_intent(validator: Draft202012Validator, action: dict[str, Any]) -> None:
    validator.validate({"schema_version": 2, "actions": [action]})


def test_accepts_ten_actions_for_all_drones(validator: Draft202012Validator) -> None:
    homes = [{"type": "return_home", "drone_id": f"sbaaaaaaaaaa-d{n:03}"} for n in range(1, 11)]
    validator.validate({"schema_version": 2, "actions": homes})


@pytest.mark.parametrize(
    "actions",
    [
        pytest.param([], id="no-action"),
        pytest.param([ANSWER] * 11, id="eleven-actions"),
        pytest.param([{"type": "hover", "drone_id": DRONE}], id="unknown-type"),
        pytest.param([FLIGHT | {"note": "x"}], id="extra-property"),
        pytest.param([FLIGHT | {"drone_id": "staff-d001"}], id="bad-drone-id"),
        pytest.param([FLIGHT | {"place_id": "Map Pin"}], id="bad-place-id"),
        pytest.param([FLIGHT | {"lat": 32.07, "lon": 34.79}], id="coordinates-in-fly-to"),
        pytest.param([CLARIFY | {"choices": ["Drone 1"]}], id="clarify-one-choice"),
        pytest.param([CLARIFY | {"choices": ["a", "b", "c", "d", "e"]}], id="clarify-five-choices"),
        pytest.param([CLARIFY | {"choices": ["Drone 1", ""]}], id="clarify-empty-choice"),
        pytest.param([CLARIFY | {"choices": ["a" * 81, "b"]}], id="clarify-long-choice"),
        pytest.param([CLARIFY | {"question": "a" * 301}], id="clarify-long-question"),
        pytest.param([ANSWER | {"text": ""}], id="empty-answer"),
        pytest.param([{"type": "takeoff"}], id="takeoff-without-drone"),
        pytest.param([{"type": "set_speed", "drone_id": DRONE}], id="set-speed-without-speed"),
        pytest.param(
            [{"type": "set_speed", "drone_id": DRONE, "speed_mps": 0.4}], id="set-speed-too-slow"
        ),
        pytest.param(
            [{"type": "set_speed", "drone_id": DRONE, "speed_mps": 20.5}], id="set-speed-too-fast"
        ),
        pytest.param(
            [{"type": "start_mission", "mission_id": MISSION.upper()}], id="mission-id-uppercase"
        ),
        pytest.param(
            [{"type": "abort_mission", "mission_id": MISSION, "drone_id": DRONE}],
            id="abort-mission-with-drone",
        ),
    ],
)
def test_rejects_invalid_actions(validator: Draft202012Validator, actions: list[Any]) -> None:
    assert not validator.is_valid({"schema_version": 2, "actions": actions})


def test_rejects_another_version(validator: Draft202012Validator) -> None:
    assert not validator.is_valid({"schema_version": 1, "actions": [ANSWER]})


def test_v1_stays_unchanged_for_the_rules_parser() -> None:
    v1 = _load("copilot/actions.v1.schema.json")
    assert v1["properties"]["schema_version"]["const"] == 1
    assert v1["properties"]["actions"]["maxItems"] == 3
    assert [v["properties"]["type"]["const"] for v in _variants(v1)] == [
        "fly_to",
        "return_home",
        "land",
        "plan_mission",
        "answer",
    ]


def test_v1_intents_keep_their_shape(schema: dict[str, Any]) -> None:
    v1 = {
        v["properties"]["type"]["const"]: v
        for v in _variants(_load("copilot/actions.v1.schema.json"))
    }
    for variant in _variants(schema):
        name = variant["properties"]["type"]["const"]
        if name in v1 and name != "answer":
            assert variant["required"] == v1[name]["required"], name
            assert variant["properties"].keys() == v1[name]["properties"].keys(), name


def test_every_variant_is_closed_and_has_a_distinct_type(schema: dict[str, Any]) -> None:
    variants = _variants(schema)
    assert [v["properties"]["type"]["const"] for v in variants] == TYPES
    assert all(v["additionalProperties"] is False for v in variants)
    assert all("type" in v["required"] for v in variants)


def test_drone_ids_use_the_sandbox_pattern_of_v1(schema: dict[str, Any]) -> None:
    v1_pattern = _variants(_load("copilot/actions.v1.schema.json"))[0]["properties"]["drone_id"]
    patterns = {
        v["properties"]["drone_id"]["pattern"]
        for v in _variants(schema)
        if "drone_id" in v["properties"]
    }
    assert patterns == {v1_pattern["pattern"]}


def test_speed_bounds_match_the_set_speed_command(schema: dict[str, Any]) -> None:
    command = _load("schemas/v1/commands/set_speed.schema.json")
    assert command["properties"]["speed_mps"]["$ref"] == "../common.schema.json#/$defs/SpeedMps"
    bounds = _load("schemas/v1/common.schema.json")["$defs"]["SpeedMps"]
    (set_speed,) = (v for v in _variants(schema) if v["properties"]["type"]["const"] == "set_speed")
    speed = set_speed["properties"]["speed_mps"]
    assert (speed["minimum"], speed["maximum"]) == (bounds["minimum"], bounds["maximum"])


def test_mission_ids_match_the_fleet_api_uuid(schema: dict[str, Any]) -> None:
    uuid = _load("openapi/fleet-api.v1.json")["components"]["schemas"]["Uuid"]["pattern"]
    patterns = {
        v["properties"]["mission_id"]["pattern"]
        for v in _variants(schema)
        if "mission_id" in v["properties"]
    }
    assert patterns == {uuid}


def test_map_pin_is_a_place_id_wherever_a_place_is_accepted(schema: dict[str, Any]) -> None:
    places = [
        node
        for node in _walk(schema)
        if "pattern" in node and "map-pin" in node.get("description", "")
    ]
    flights = [
        v
        for v in _variants(schema)
        if v["properties"]["type"]["const"] in {"fly_to", "plan_mission"}
    ]
    assert len(places) == len(flights) == 2
    assert all(Draft202012Validator(place).is_valid("map-pin") for place in places)


def test_the_model_cannot_write_coordinates(schema: dict[str, Any]) -> None:
    names = {name for node in _walk(schema) for name in node.get("properties", {})}
    assert not names & COORDINATE_NAMES
    objects = [node for node in _walk(schema) if node.get("type") == "object"]
    assert all(node["additionalProperties"] is False for node in objects)


def test_uses_only_keywords_gemini_accepts(schema: dict[str, Any]) -> None:
    # v1 runs against Gemini nightly. The extra keywords are in Gemini's documented Schema.
    allowed = _keywords(_load("copilot/actions.v1.schema.json")) | {
        "description",
        "minimum",
        "maximum",
        "maxLength",
    }
    assert _keywords(schema) <= allowed


@pytest.mark.parametrize("action", GOOD_ACTIONS, ids=lambda a: f"{a['type']}")
def test_gemini_schema_matches_each_action_with_exactly_one_branch(
    schema: dict[str, Any], action: dict[str, Any]
) -> None:
    converted: Any = _gemini(schema)
    branches = converted["properties"]["actions"]["items"]["anyOf"]
    assert sum(Draft202012Validator(branch).is_valid(action) for branch in branches) == 1
    Draft202012Validator(converted).validate({"schema_version": 2, "actions": [action]})
