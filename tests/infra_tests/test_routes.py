"""The generated route table and event names say what the OpenAPI contracts say (ADR 0028).

``make contracts-check`` proves the file is what the generator writes. These tests read the
contracts on their own, so a generator that dropped an operation would still be caught."""

from __future__ import annotations

import ast
import json
import re
from typing import Any, cast
from urllib.parse import urlsplit

import pytest
import yaml

from tests.client import routes
from tests.client.route import Route
from tests.infra_tests.conftest import REPOSITORY

METHODS = ("get", "put", "post", "delete", "patch")
SPECS = sorted((REPOSITORY / "contracts" / "openapi").glob("*-api.v*.json"))
SIMULATOR_SPEC = REPOSITORY / "services" / "drone_sim" / "openapi.yaml"


def _documents() -> list[dict[str, Any]]:
    contracts = [json.loads(spec.read_text()) for spec in SPECS]
    return [*contracts, yaml.safe_load(SIMULATOR_SPEC.read_text())]


def operations() -> list[tuple[str, str, str, str]]:
    found: list[tuple[str, str, str, str]] = []
    for document in _documents():
        # The simulator's server URL has a host (127.0.0.1:8100); a route holds only the path.
        base = urlsplit(document["servers"][0]["url"]).path.rstrip("/")
        for path, item in document["paths"].items():
            for method in METHODS:
                if method in item:
                    found.append((method.upper(), base, path, item[method]["operationId"]))
    return found


def test_there_is_a_route_for_every_operation_of_every_contract() -> None:
    assert sorted(tuple(route) for route in routes.ROUTES) == sorted(operations())


def test_every_route_constant_is_in_the_table_and_is_named_after_its_operation() -> None:
    constants = {name: value for name, value in vars(routes).items() if isinstance(value, Route)}

    assert sorted(constants.values()) == sorted(routes.ROUTES)
    assert all(
        name.replace("_", "").lower() == route.operation_id.lower()
        for name, route in constants.items()
    )


def test_the_socket_events_are_the_ones_of_the_fleet_contract() -> None:
    fleet = json.loads((REPOSITORY / "contracts/openapi/fleet-api.v1.json").read_text())
    socketio = fleet["x-socketio"]

    assert socketio["namespace"] == routes.SOCKET_NAMESPACE
    assert tuple(socketio["server_events"]) == routes.SERVER_EVENTS
    assert tuple(socketio["client_events"]) == routes.CLIENT_EVENTS
    assert routes.EVENT_DRONE_STATE == "drone.state"


def test_a_route_fills_its_path_parameters_and_quotes_them() -> None:
    target = routes.GET_MISSION.target(mission_id="a/b c")

    assert target == "/api/v1/missions/a%2Fb%20c"


@pytest.mark.parametrize("params", [{}, {"mission_id": "m", "extra": "x"}, {"id": "m"}])
def test_a_route_refuses_missing_or_unknown_parameters(params: dict[str, str]) -> None:
    with pytest.raises(ValueError, match="getMission takes"):
        routes.GET_MISSION.target(**params)


def test_a_route_without_parameters_is_its_base_and_path() -> None:
    assert routes.LOGIN.target() == "/api/v1/auth/login"


def test_a_simulator_route_is_only_its_path_since_the_client_carries_the_host() -> None:
    assert routes.SIMULATOR_GET_DRONE.target(drone_id="sim1-d001") == "/drones/sim1-d001"
    assert all(
        route.base == "" for route in routes.ROUTES if route.operation_id.startswith("simulator")
    )


CLIENT = REPOSITORY / "tests" / "client"
API_LAYERS = tuple(
    folder.relative_to(REPOSITORY).as_posix()
    for folder in sorted(REPOSITORY.glob("services/*/tests/api"))
)
VERBS = {"_get", "_post", "_patch", "_delete"}


def client_calls() -> list[tuple[str, ast.Call]]:
    """Every place a domain method names a route: ``Request(ROUTE, ...)`` of an operation, and
    the ``self._get(ROUTE, ...)`` calls of the clients not converted yet."""
    found: list[tuple[str, ast.Call]] = []
    for path in sorted((CLIENT / "domains").glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Call) and _called(node) in VERBS | {"Request", "_call"}:
                found.append((path.name, node))
    return found


def _called(call: ast.Call) -> str:
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return call.func.id if isinstance(call.func, ast.Name) else ""


def _parameters(call: ast.Call) -> set[str]:
    """The path parameters a call gives: the keywords of a ``self._get``, or the keys of a
    ``Request``'s ``params``, which must be written out so they can be read here."""
    if _called(call) != "Request":
        reserved = {"expect", "query", "headers", "body"}
        return {k.arg for k in call.keywords if k.arg and k.arg not in reserved}
    for keyword in call.keywords:
        if keyword.arg == "params":
            assert isinstance(keyword.value, ast.Dict), f"line {call.lineno}: write params out"
            return {str(cast(ast.Constant, key).value) for key in keyword.value.keys}
    return set()


def test_the_domain_clients_call_the_api_only_through_routes() -> None:
    calls = client_calls()

    assert calls
    for name, call in calls:
        first = call.args[0]
        assert isinstance(first, ast.Name), f"{name}:{call.lineno} names a path, not a route"
        assert hasattr(routes, first.id), f"{name}:{call.lineno}: {first.id} is no route"


def test_a_domain_call_passes_exactly_the_parameters_of_its_route() -> None:
    for name, call in client_calls():
        route = getattr(routes, cast(ast.Name, call.args[0]).id)
        given = _parameters(call)
        wanted = set(re.findall(r"\{(\w+)\}", route.path))
        assert given == wanted, f"{name}:{call.lineno} {route.operation_id}: {given} != {wanted}"
        if _called(call) in VERBS:  # the others take their verb from the route
            assert _called(call) == "_" + route.method.lower(), f"{name}:{call.lineno} verb"


def test_no_test_or_framework_code_spells_an_api_path() -> None:
    spelled = []
    for folder in ("tests", "tools", *API_LAYERS):
        for path in (REPOSITORY / folder).rglob("*.py"):
            relative = path.relative_to(REPOSITORY).as_posix()
            if relative in ALLOWED_PATH_LITERALS or "infra_tests" in relative:
                continue
            for node in ast.walk(ast.parse(path.read_text())):
                if (
                    isinstance(node, ast.Constant)
                    and isinstance(node.value, str)
                    and node.value.startswith("/api/v1")
                    and (relative, node.value) not in ALLOWED_LITERALS
                ):
                    spelled.append(f"{relative}:{node.lineno}")

    assert spelled == []


ALLOWED_PATH_LITERALS = {
    "tests/client/routes.py",
    # a path that is deliberately no route of the API
    "tests/client/edge.py",
}
ALLOWED_LITERALS = {
    # the base path the permission matrix removes from a route
    ("services/api/tests/api/test_permissions.py", "/api/v1"),
    # the end of the base URL copilot is given for the fleet API
    ("services/copilot/tests/api/conftest.py", "/api/v1/"),
}


def _methods_that_return_a_response() -> set[tuple[str, str]]:
    """``("drones", "send")`` of every domain method built on ``self._call``."""
    return {
        (path.stem, method.name)
        for path in (CLIENT / "domains").glob("*.py")
        for method in ast.walk(ast.parse(path.read_text()))
        if isinstance(method, ast.FunctionDef)
        and any(isinstance(n, ast.Call) and _called(n) == "_call" for n in ast.walk(method))
    }


def unchecked_calls(source: str) -> list[int]:
    """The lines that call the API and drop its response. ``skyhaul.drones`` is not the API: it
    is the factory of the E2E tests."""
    methods = _methods_that_return_a_response()
    lines = []
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)):
            continue
        match node.value.func:
            case ast.Attribute(value=ast.Attribute(value=ast.Name(id="skyhaul"))):
                continue
            case ast.Attribute(attr=method, value=ast.Attribute(attr=domain)):
                if (domain, method) in methods:
                    lines.append(node.lineno)
    return lines


def test_an_unchecked_call_is_found() -> None:
    assert unchecked_calls("admin.api.drones.remove(x)\nviewer.drones.list()") == [1, 2]
    assert unchecked_calls("assert admin.drones.remove(x).status_code == 204") == []
    assert unchecked_calls("skyhaul.drones.register()") == []


def test_no_test_drops_the_response_of_an_api_call() -> None:
    """A refusal does not raise, so a dropped response would hide that the call failed."""
    dropped = [
        f"{path.relative_to(REPOSITORY)}:{line}"
        for folder in ("tests/e2e", "tests/canary", "tests/infra", *API_LAYERS)
        for path in sorted((REPOSITORY / folder).rglob("*.py"))
        for line in unchecked_calls(path.read_text())
    ]

    assert dropped == [], "read .data or assert the status_code"
