"""Copilot wire contracts, independent of provider, Redis and fleet state."""

import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

CONTRACTS = Path(__file__).resolve().parents[2]
DRONE = "sbaaaaaaaaaa-d001"
FLIGHT = {"type": "fly_to", "drone_id": DRONE, "place_id": "azrieli-towers"}
ANSWER = {"type": "answer", "text": "The drone is landed."}
POINT = {"lat": 32.075, "lon": 34.8075}
CLARIFY = {"question": "Which drone?", "choices": ["Drone 1", "Drone 2"]}


@pytest.fixture(scope="module")
def action_schema() -> dict[str, Any]:
    return json.loads((CONTRACTS / "copilot/actions.v1.schema.json").read_text())


@pytest.fixture(scope="module")
def api() -> dict[str, Any]:
    return json.loads((CONTRACTS / "openapi/copilot-api.v1.json").read_text())


@pytest.fixture(scope="module")
def api_schema(api: dict[str, Any]) -> Draft202012Validator:
    uri = "urn:skyhaul:copilot:v1"
    registry: Registry[Any] = Registry().with_resource(
        uri, Resource.from_contents(api, default_specification=DRAFT202012)
    )
    return Draft202012Validator({"$ref": uri}, registry=registry)


@pytest.fixture(scope="module")
def message_validator(
    api: dict[str, Any], api_schema: Draft202012Validator
) -> Draft202012Validator:
    schema = api["paths"]["/messages"]["post"]["requestBody"]["content"]["application/json"][
        "schema"
    ]
    return api_schema.evolve(schema={"$ref": "urn:skyhaul:copilot:v1" + schema["$ref"]})


def test_action_schema_is_valid(action_schema: dict[str, Any]) -> None:
    Draft202012Validator.check_schema(action_schema)


def test_api_meets_openapi_31(api: dict[str, Any]) -> None:
    meta = CONTRACTS / "openapi/meta/oas-3.1-schema-2022-10-07.json"
    Draft202012Validator(json.loads(meta.read_text())).validate(api)


@pytest.mark.parametrize(
    "actions",
    [
        [FLIGHT, {"type": "return_home", "drone_id": DRONE}, ANSWER],
        [{"type": "land", "drone_id": DRONE}],
        [{"type": "plan_mission", "drone_id": DRONE, "place_ids": ["azrieli-towers"]}],
    ],
)
def test_accepts_supported_intents(action_schema: dict[str, Any], actions: list[Any]) -> None:
    Draft202012Validator(action_schema).validate({"schema_version": 1, "actions": actions})


@pytest.mark.parametrize(
    "actions",
    [
        [],
        [ANSWER] * 4,
        [FLIGHT | {"lat": 32.0}],
        [{"type": "fly_to", "place_id": "azrieli-towers"}],
        [{"type": "return_home"}],
        [{"type": "land"}],
        [{"type": "plan_mission", "place_ids": ["azrieli-towers"]}],
        [{"type": "plan_mission", "drone_id": DRONE}],
        [{"type": "fly_to", "drone_id": DRONE}],
        [{"type": "plan_mission", "drone_id": DRONE, "place_ids": []}],
        [FLIGHT | {"type": "takeoff"}],
        [FLIGHT | {"drone_id": "staff-d001"}],
    ],
)
def test_rejects_invalid_actions(action_schema: dict[str, Any], actions: list[Any]) -> None:
    assert not Draft202012Validator(action_schema).is_valid(
        {"schema_version": 1, "actions": actions}
    )


def test_rejects_unknown_action_version(action_schema: dict[str, Any]) -> None:
    assert not Draft202012Validator(action_schema).is_valid(
        {"schema_version": 2, "actions": [ANSWER]}
    )


@pytest.mark.parametrize(("length", "valid"), [(0, False), (500, True), (501, False)])
def test_message_length(message_validator: Draft202012Validator, length: int, valid: bool) -> None:
    assert message_validator.is_valid({"text": "a" * length}) is valid


@pytest.mark.parametrize("field", ["namespace", "country", "user_id", "steps"])
def test_message_refuses_caller_supplied_authority(
    message_validator: Draft202012Validator, field: str
) -> None:
    assert not message_validator.is_valid({"text": "hello", field: "x"})


OPERATIONS = [
    ("/messages", "post"),
    ("/proposals/{id}/confirm", "post"),
    ("/conversation", "delete"),
]


def test_every_operation_is_listed_for_the_access_checks(api: dict[str, Any]) -> None:
    assert sorted((path, method) for path, ops in api["paths"].items() for method in ops) == sorted(
        OPERATIONS
    )


@pytest.mark.parametrize(("path", "method"), OPERATIONS)
def test_operation_requires_sandbox_permission(api: dict[str, Any], path: str, method: str) -> None:
    assert api["paths"][path][method]["x-permission"] == "sandbox:use"


@pytest.mark.parametrize(("path", "method"), OPERATIONS)
def test_operation_requires_bearer_auth(api: dict[str, Any], path: str, method: str) -> None:
    assert api["paths"][path][method].get("security", api["security"]) == [{"bearerAuth": []}]


def test_new_chat_takes_nothing_from_the_caller(api: dict[str, Any]) -> None:
    op = api["paths"]["/conversation"]["delete"]
    assert "requestBody" not in op
    assert "parameters" not in op
    assert "204" in op["responses"]


def test_message_can_carry_a_map_point(message_validator: Draft202012Validator) -> None:
    message_validator.validate({"text": "Fly drone 1 here", "map_point": POINT})


@pytest.mark.parametrize(
    "point",
    [
        pytest.param({"lat": 32.07}, id="no-lon"),
        pytest.param({"lat": 91, "lon": 34.8}, id="lat-out-of-range"),
        pytest.param(POINT | {"altitude_m": 40}, id="altitude"),
        pytest.param(POINT | {"place_id": "map-pin"}, id="place-id"),
    ],
)
def test_map_point_is_only_a_lat_lon_pair(
    message_validator: Draft202012Validator, point: dict[str, Any]
) -> None:
    assert not message_validator.is_valid({"text": "Fly drone 1 here", "map_point": point})


def test_map_point_names_the_demo_area_check(api: dict[str, Any]) -> None:
    # The schema fixes only the shape; the server checks the bounds (422), as for sandbox starts.
    description = api["components"]["schemas"]["Message"]["properties"]["map_point"]["description"]
    assert "contracts/geo/demo-area.v1.json" in description
    assert "422" in description


def test_confirm_accepts_only_the_proposal_id(api: dict[str, Any]) -> None:
    op = api["paths"]["/proposals/{id}/confirm"]["post"]
    assert "requestBody" not in op
    assert [(p["name"], p["in"]) for p in op["parameters"]] == [("id", "path")]


@pytest.fixture(scope="module")
def reply_validator(api: dict[str, Any], api_schema: Draft202012Validator) -> Draft202012Validator:
    response = api["paths"]["/messages"]["post"]["responses"]["200"]
    schema = response["content"]["application/json"]["schema"]
    return api_schema.evolve(schema={"$ref": "urn:skyhaul:copilot:v1" + schema["$ref"]})


def test_answer_needs_no_confirmation(reply_validator: Draft202012Validator) -> None:
    reply_validator.validate({"kind": "text", "text": "The drone is landed."})


@pytest.fixture
def proposal() -> dict[str, Any]:
    return {
        "kind": "proposal",
        "text": "Fly to Azrieli Towers?",
        "proposal_id": "00000000-0000-4000-8000-000000000001",
        "expires_at": "2026-12-02T12:01:00Z",
        "steps": [{"operation": "goto", "drone_id": DRONE, "description": "Fly to Azrieli Towers"}],
    }


def test_proposal_supplies_a_confirmable_card(
    reply_validator: Draft202012Validator, proposal: dict[str, Any]
) -> None:
    reply_validator.validate(proposal)


@pytest.mark.parametrize("field", ["proposal_id", "expires_at", "steps"])
def test_proposal_requires_confirmation_details(
    reply_validator: Draft202012Validator, proposal: dict[str, Any], field: str
) -> None:
    assert not reply_validator.is_valid(
        {key: value for key, value in proposal.items() if key != field}
    )


@pytest.fixture(scope="module")
def confirm_validator(
    api: dict[str, Any], api_schema: Draft202012Validator
) -> Draft202012Validator:
    response = api["paths"]["/proposals/{id}/confirm"]["post"]["responses"]["200"]
    ref = response["content"]["application/json"]["schema"]["$ref"]
    return api_schema.evolve(schema={"$ref": "urn:skyhaul:copilot:v1" + ref})


@pytest.fixture
def accepted_abort() -> dict[str, Any]:
    return {
        "step": {"operation": "abort_return_home", "drone_id": DRONE, "description": "End patrol"},
        "status": "accepted",
        "command_ids": ["00000000-0000-4000-8000-000000000002"],
    }


@pytest.fixture
def failed_flight() -> dict[str, Any]:
    return {
        "step": {"operation": "goto", "drone_id": DRONE, "description": "Fly to Azrieli Towers"},
        "status": "failed",
        "reason": "Fleet API unavailable",
    }


def test_confirmation_can_report_a_partial_failure(
    confirm_validator: Draft202012Validator,
    accepted_abort: dict[str, Any],
    failed_flight: dict[str, Any],
) -> None:
    confirm_validator.validate(
        {
            "text": "Patrol ended. Flight failed.",
            "accepted": [accepted_abort],
            "failed": failed_flight,
        }
    )


def test_confirmation_requires_accepted_list(
    confirm_validator: Draft202012Validator, failed_flight: dict[str, Any]
) -> None:
    assert not confirm_validator.is_valid({"text": "Flight failed.", "failed": failed_flight})


def test_accepted_movement_requires_command_ids(
    confirm_validator: Draft202012Validator, accepted_abort: dict[str, Any]
) -> None:
    step = {k: v for k, v in accepted_abort.items() if k != "command_ids"}
    assert not confirm_validator.is_valid({"text": "Patrol ended.", "accepted": [step]})


@pytest.mark.parametrize(
    "operation",
    [
        "goto",
        "land",
        "return_home",
        "abort_return_home",
        "create_and_start_mission",
        "takeoff",
        "set_speed",
        "start_mission",
    ],
)
def test_dispatched_command_must_be_trackable(
    confirm_validator: Draft202012Validator, accepted_abort: dict[str, Any], operation: str
) -> None:
    step = accepted_abort | {
        "step": accepted_abort["step"] | {"operation": operation},
        "command_ids": [],
    }
    assert not confirm_validator.is_valid({"text": "Accepted.", "accepted": [step]})


def test_planning_a_mission_can_succeed_without_dispatch(
    confirm_validator: Draft202012Validator,
) -> None:
    confirm_validator.validate(
        {
            "text": "Mission planned.",
            "accepted": [
                {
                    "step": {
                        "operation": "create_mission",
                        "drone_id": DRONE,
                        "description": "Plan mission",
                    },
                    "status": "accepted",
                    "command_ids": [],
                }
            ],
        }
    )


def test_confirmation_requires_failure_reason(
    confirm_validator: Draft202012Validator, failed_flight: dict[str, Any]
) -> None:
    failed = {k: v for k, v in failed_flight.items() if k != "reason"}
    assert not confirm_validator.is_valid(
        {"text": "Flight failed.", "accepted": [], "failed": failed}
    )


def test_confirmation_cannot_succeed_without_an_accepted_step(
    confirm_validator: Draft202012Validator,
) -> None:
    assert not confirm_validator.is_valid({"text": "Done.", "accepted": []})


def test_first_step_can_fail_before_any_step_is_accepted(
    confirm_validator: Draft202012Validator, failed_flight: dict[str, Any]
) -> None:
    confirm_validator.validate({"text": "Flight failed.", "accepted": [], "failed": failed_flight})


def test_failure_can_mark_delivery_uncertain(
    confirm_validator: Draft202012Validator, failed_flight: dict[str, Any]
) -> None:
    confirm_validator.validate(
        {"text": "Check the fleet.", "accepted": [], "failed": failed_flight | {"uncertain": True}}
    )


@pytest.fixture
def partial_launch(failed_flight: dict[str, Any]) -> dict[str, Any]:
    return failed_flight | {
        "step": {
            "operation": "create_and_start_mission",
            "drone_id": DRONE,
            "description": "Arm and launch",
        },
        "mission_id": "00000000-0000-4000-8000-000000000001",
        "command_ids": ["00000000-0000-4000-8000-000000000002"],
    }


def test_partial_launch_can_report_confirmed_command_ids(
    confirm_validator: Draft202012Validator, partial_launch: dict[str, Any]
) -> None:
    confirm_validator.validate(
        {"text": "Launch stopped.", "accepted": [], "failed": partial_launch}
    )


def test_reply_can_ask_a_clarifying_question(reply_validator: Draft202012Validator) -> None:
    reply_validator.validate({"kind": "text", "text": "Which drone?", "clarify": CLARIFY})


@pytest.mark.parametrize("choices", [["Drone 1"], ["a", "b", "c", "d", "e"]], ids=["one", "five"])
def test_clarify_offers_two_to_four_choices(
    reply_validator: Draft202012Validator, choices: list[str]
) -> None:
    clarify = CLARIFY | {"choices": choices}
    assert not reply_validator.is_valid({"kind": "text", "text": "Which?", "clarify": clarify})


def test_clarify_reply_has_the_bounds_of_the_clarify_action(api: dict[str, Any]) -> None:
    actions = json.loads((CONTRACTS / "copilot/actions.v2.schema.json").read_text())
    (action,) = (
        variant
        for variant in actions["properties"]["actions"]["items"]["oneOf"]
        if variant["properties"]["type"]["const"] == "clarify"
    )
    reply = api["components"]["schemas"]["Clarify"]["properties"]
    assert reply == {key: action["properties"][key] for key in ("question", "choices")}


def test_proposal_can_carry_times_and_a_battery_warning(
    reply_validator: Draft202012Validator, proposal: dict[str, Any]
) -> None:
    step = proposal["steps"][0] | {"eta_s": 240, "stop_eta_s": [120, 240]}
    reply_validator.validate(
        proposal | {"steps": [step], "warning": "Battery may not last the trip."}
    )


@pytest.mark.parametrize(
    "times",
    [
        pytest.param({"eta_s": 1.5}, id="fractional"),
        pytest.param({"eta_s": -1}, id="negative"),
        pytest.param({"eta_s": None}, id="null"),
        pytest.param({"stop_eta_s": [120]}, id="stops-without-total"),
    ],
)
def test_step_times_are_whole_seconds_with_a_total(
    reply_validator: Draft202012Validator, proposal: dict[str, Any], times: dict[str, Any]
) -> None:
    step = proposal["steps"][0] | times
    assert not reply_validator.is_valid(proposal | {"steps": [step]})
