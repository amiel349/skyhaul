"""The fake fleet answers as the fleet contract says: every answer it builds itself validates
against ``contracts/openapi/fleet-api.v1.json`` for that operation and status, so the copilot's
API-layer tests cannot pass against a fleet that does not exist. ``override`` answers are off the
contract on purpose and are not checked here."""

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from copilot_fakes.fake_fleet import FakeFleet, Visitor, alert, answer, drone
from jsonschema import Draft202012Validator
from referencing import Registry
from referencing.jsonschema import DRAFT202012

CONTRACT = json.loads(
    (Path(__file__).resolve().parents[3] / "contracts/openapi/fleet-api.v1.json").read_text()
)
REGISTRY = Registry().with_resource("urn:fleet", DRAFT202012.create_resource(CONTRACT))


def _operation(path: str) -> dict[str, Any]:
    """The contract's GET operation whose template matches ``path`` (below ``/api/v1/``)."""
    for template, item in CONTRACT["paths"].items():
        pattern = re.sub(r"\{[^}]+\}", "[^/]+", template)
        if re.fullmatch(pattern, "/" + path) and "get" in item:
            return dict(item["get"])
    raise AssertionError(f"the fleet contract has no GET /{path}")


def _schema(operation: dict[str, Any], status: int) -> dict[str, Any]:
    response = operation["responses"][str(status)]
    if "$ref" in response:
        response = CONTRACT["components"]["responses"][response["$ref"].rsplit("/", 1)[1]]
    return dict(response["content"]["application/json"]["schema"])


def _check(path: str, status: int, body: object) -> None:
    operation = _operation(path)
    assert str(status) in operation["responses"], f"{status} is not documented for GET /{path}"
    schema = {"$ref": "urn:fleet" + _schema(operation, status)["$ref"]}
    Draft202012Validator(schema, registry=REGISTRY).validate(body)


ALERT_CODES = (
    "LOW_BATTERY",
    "CRITICAL_BATTERY",
    "GEOFENCE_BREACH",
    "LINK_LOST",
    "LINK_RESTORED",
    "MISSION_FAILED",
)
VISITORS: dict[str, Callable[[], Visitor]] = {
    "landed visitor": Visitor,
    "admin of a stopped sandbox": lambda: Visitor(role="admin", sandbox_state="STOPPED"),
    "alerts of every code": lambda: Visitor(
        namespace="sbcccccccccc",
        alerts=[
            alert("sbcccccccccc-d001", code, acknowledged=code == "LINK_LOST")
            for code in ALERT_CODES
        ],
    ),
    "ten drones, one flying": lambda: Visitor(
        namespace="sbaaaaaaaaaa",
        drones=[drone(f"sbaaaaaaaaaa-d{n:03}") for n in range(1, 10)]
        + [
            drone(
                "sbaaaaaaaaaa-d010",
                flight_state="FLYING",
                armed=True,
                position={
                    "lat": 32.08,
                    "lon": 34.78,
                    "altitude_m": 40,
                    "heading_deg": 90,
                    "ground_speed_mps": 8,
                },
                cruise_mps=8,
            )
        ],
    ),
}


@pytest.mark.parametrize("make", VISITORS.values(), ids=VISITORS.keys())
@pytest.mark.parametrize(
    "path",
    [
        "auth/me",
        "sandbox",
        "drones",
        "drones/{own}",
        "drones/sbzzzzzzzzzz-d001",
        "missions",
        "missions/00000000-0000-4000-8000-000000000000",
        "alerts",
    ],
)
def test_every_answer_the_fake_builds_follows_the_fleet_contract(
    make: Callable[[], Visitor], path: str
) -> None:
    visitor = make()
    path = path.format(own=visitor.drone_ids[-1])

    status, body = answer(visitor, path, {})

    _check(path, status, body)


def test_an_unknown_token_is_a_401_with_the_contracts_error_shape() -> None:
    fleet = FakeFleet()
    fleet.add()

    reply = fleet.app.test_client().get("/api/v1/auth/me", headers={"Authorization": "Bearer x"})

    assert reply.status_code == 401
    _check("auth/me", 401, reply.json)


def test_the_fake_records_each_request_with_its_token() -> None:
    fleet = FakeFleet()
    visitor = fleet.add()

    fleet.app.test_client().get(
        "/api/v1/drones?limit=100", headers={"Authorization": visitor.authorization}
    )

    (seen,) = visitor.requests
    assert (seen.path, dict(seen.query), seen.authorization) == (
        "drones",
        {"limit": "100"},
        visitor.authorization,
    )
