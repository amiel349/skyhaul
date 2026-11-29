"""The fleet API contract (contracts/openapi/fleet-api.v1.json) is valid OpenAPI 3.1 (#23).

The OpenAPI 3.1 meta-schema only checks the document's structure, so the component schemas
are also checked as JSON Schema 2020-12, every local $ref must resolve, and the enums shared
with the drone messages must equal the message contracts.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

OPENAPI = Path(__file__).resolve().parents[2] / "openapi"
SPEC: dict[str, Any] = json.loads((OPENAPI / "fleet-api.v1.json").read_text())
COMMON: dict[str, Any] = json.loads(
    (OPENAPI.parent / "schemas" / "v1" / "common.schema.json").read_text()
)["$defs"]


def _refs(node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "$ref" and isinstance(value, str):
                yield value
            else:
                yield from _refs(value)
    elif isinstance(node, list):
        for value in node:
            yield from _refs(value)


def test_document_is_valid_against_the_openapi_3_1_meta_schema() -> None:
    meta = json.loads((OPENAPI / "meta" / "oas-3.1-schema-2022-10-07.json").read_text())
    errors = sorted(Draft202012Validator(meta).iter_errors(SPEC), key=str)
    assert not errors, [f"{list(e.absolute_path)}: {e.message}" for e in errors[:5]]
    assert SPEC["openapi"].startswith("3.1.")


@pytest.mark.parametrize("name", sorted(SPEC["components"]["schemas"]))
def test_component_schema_is_valid_json_schema(name: str) -> None:
    Draft202012Validator.check_schema(SPEC["components"]["schemas"][name])


def test_every_local_ref_resolves() -> None:
    for ref in set(_refs(SPEC)):
        assert ref.startswith("#/"), ref  # self-contained: no external files
        node: Any = SPEC
        for part in ref[2:].split("/"):
            assert part in node, ref
            node = node[part]


def test_every_operation_is_authenticated_or_explicitly_public() -> None:
    assert SPEC["security"] == [{"bearerAuth": []}]
    for path, item in SPEC["paths"].items():
        for method, op in item.items():
            if method == "parameters":
                continue
            assert op.get("security") == [] or op.get("x-permission"), f"{method} {path}"
            assert "200" in op["responses"] or any(c[0] == "2" for c in op["responses"])


@pytest.mark.parametrize(
    ("api_name", "common_name"),
    [
        ("Uuid", "Uuid"),
        ("DroneId", "DroneId"),
        ("FlightState", "FlightState"),
        ("CommandType", "CommandType"),
        ("NackReason", "NackReason"),
        ("AlertSeverity", "AlertSeverity"),
    ],
)
def test_shared_definitions_equal_the_message_contracts(api_name: str, common_name: str) -> None:
    api, common = SPEC["components"]["schemas"][api_name], COMMON[common_name]
    assert api.get("enum") == common.get("enum")
    assert api.get("pattern") == common.get("pattern")


def test_backend_alert_codes_are_the_contract_codes_plus_link_lost() -> None:
    codes = SPEC["components"]["schemas"]["FleetAlertCode"]["enum"]
    assert codes == [*COMMON["AlertCode"]["enum"], "LINK_LOST"]


def test_raw_command_endpoint_excludes_start_mission() -> None:
    direct = SPEC["components"]["schemas"]["DirectCommandType"]["enum"]
    assert direct == [t for t in COMMON["CommandType"]["enum"] if t != "START_MISSION"]


def test_socket_events_are_named_component_schemas() -> None:
    events = SPEC["x-socketio"]["server_events"]
    assert set(events) == {
        "drone.state",
        "command.updated",
        "mission.updated",
        "alert.raised",
        "alert.updated",
        "alert.removed",
    }
    assert SPEC["x-socketio"]["client_events"] == {}


def test_namespace_is_the_drone_id_prefix_and_alert_removed_may_carry_it() -> None:
    # Namespace = DroneId up to the first '-' (ADR 0019), the simulator's namespace rule.
    schemas = SPEC["components"]["schemas"]
    assert schemas["Namespace"]["pattern"] == "^[a-z0-9]{1,16}$"
    event = schemas["AlertRemovedEvent"]
    assert event["properties"]["namespace"]["$ref"] == "#/components/schemas/Namespace"
    assert event["required"] == ["ids"]  # additive: old clients and fakes stay valid


def _operations() -> Iterator[tuple[str, str, dict[str, Any]]]:
    for path, item in SPEC["paths"].items():
        for method, op in item.items():
            if method != "parameters":
                yield path, method, op


def test_role_table_covers_every_role_and_every_permission_in_use() -> None:
    table = SPEC["x-role-permissions"]
    permissions = SPEC["components"]["schemas"]["Permission"]["enum"]
    assert set(table) == set(SPEC["components"]["schemas"]["Role"]["enum"])
    assert set().union(*map(set, table.values())) == set(permissions)
    for path, method, op in _operations():
        if op.get("security") != [] and op["x-permission"] != "any":  # any: signed in
            assert op["x-permission"] in permissions, f"{method} {path}"
    # Staff roles are nested: viewer < dispatcher < admin (ADR 0011).
    assert set(table["viewer"]) < set(table["dispatcher"]) < set(table["admin"])
    # Each list is in Permission order, as the server writes it.
    for role, granted in table.items():
        assert granted == [p for p in permissions if p in granted], role


def test_visitor_is_viewer_plus_sandbox_writes_and_never_an_admin() -> None:
    # ADR 0019: viewer plus the writes inside the own namespace, and sandbox:use.
    table = SPEC["x-role-permissions"]
    assert set(table["visitor"]) - set(table["viewer"]) == {
        "command:send",
        "mission:write",
        "alert:ack",
        "alert:remove",
        "sandbox:use",
    }
    assert set(table["viewer"]) < set(table["visitor"])
    assert not {"drone:admin", "user:admin", "audit:read"} & set(table["visitor"])
    holders = {role for role, permissions in table.items() if "sandbox:use" in permissions}
    assert holders == {"visitor"}


def test_admins_can_never_assign_the_visitor_role() -> None:
    schemas = SPEC["components"]["schemas"]
    assert schemas["StaffRole"]["enum"] == [r for r in schemas["Role"]["enum"] if r != "visitor"]
    for name in ("UserCreate", "UserUpdate"):
        assert schemas[name]["properties"]["role"] == {"$ref": "#/components/schemas/StaffRole"}


def test_alert_remove_belongs_to_dispatcher_admin_and_visitor() -> None:
    table = SPEC["x-role-permissions"]
    holders = {role for role, permissions in table.items() if "alert:remove" in permissions}
    assert holders == {"dispatcher", "admin", "visitor"}
    assert SPEC["paths"]["/alerts/{alert_id}"]["delete"]["x-permission"] == "alert:remove"
    assert SPEC["paths"]["/alerts/remove"]["post"]["x-permission"] == "alert:remove"


def test_alert_list_filters_by_severity_with_the_alert_severity_enum() -> None:
    names = {p["$ref"].rsplit("/", 1)[-1] for p in SPEC["paths"]["/alerts"]["get"]["parameters"]}
    assert {"OpenQuery", "DroneIdQuery", "AlertSeverityQuery"} <= names
    param = SPEC["components"]["parameters"]["AlertSeverityQuery"]
    assert (param["in"], param["name"]) == ("query", "severity")
    assert param["schema"] == {"$ref": "#/components/schemas/AlertSeverity"}


def test_alert_removal_responses() -> None:
    single = SPEC["paths"]["/alerts/{alert_id}"]["delete"]["responses"]
    assert set(single) == {"204", "400", "401", "403", "404", "429"}
    assert "content" not in single["204"]
    bulk = SPEC["paths"]["/alerts/remove"]["post"]["responses"]
    assert {"200", "400", "401", "403", "409", "422", "429"} <= set(bulk)


def test_alert_schema_has_no_removal_fields() -> None:
    # Removed alerts are never returned, so the Alert shape does not change (ADR 0020).
    assert not {"deleted_at", "deleted_by", "removed"} & set(
        SPEC["components"]["schemas"]["Alert"]["properties"]
    )


def test_bulk_removal_cap_is_the_same_everywhere() -> None:
    schemas = SPEC["components"]["schemas"]
    caps = {
        schemas["AlertRemoveRequest"]["properties"]["expected"]["maximum"],
        schemas["AlertRemoveResult"]["properties"]["removed"]["maximum"],
        schemas["AlertRemovePreview"]["properties"]["matched"]["maximum"],
        schemas["AlertRemovedEvent"]["properties"]["ids"]["maxItems"],
    }
    assert caps == {500}
