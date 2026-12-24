"""No test drops the response of an API call. A refusal does not raise, so a dropped response
would hide that the call failed."""

from __future__ import annotations

import ast

from tests.infra_tests.conftest import REPOSITORY
from tests.infra_tests.test_routes import API_LAYERS, CLIENT


def _methods_that_return_a_response() -> set[tuple[str, str]]:
    """``("drones", "send")`` of every domain method built on ``self._call``."""
    return {
        (path.stem, method.name)
        for path in (CLIENT / "domains").glob("*.py")
        for method in ast.walk(ast.parse(path.read_text()))
        if isinstance(method, ast.FunctionDef)
        and any(
            isinstance(n, ast.Call) and getattr(n.func, "attr", None) == "_call"
            for n in ast.walk(method)
        )
    }


def unchecked_calls(source: str) -> list[int]:
    """The lines that call the API and drop its response. ``skyhaul.drones`` is not the API: it
    is the factory of the E2E tests. It sees ``admin.drones.remove(x)``, not a call through
    another name (``api = admin.drones; api.remove(x)``): check those by hand."""
    methods = _methods_that_return_a_response()
    lines = []
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)):
            continue
        match node.value.func:
            case ast.Attribute(value=ast.Attribute(value=ast.Name(id="skyhaul"))):
                continue
            case ast.Attribute(
                attr=method,
                value=ast.Attribute(attr=domain) | ast.Call(func=ast.Attribute(attr=domain)),
            ):
                if (domain, method) in methods:
                    lines.append(node.lineno)
    return lines


def test_an_unchecked_call_is_found() -> None:
    assert unchecked_calls("admin.api.drones.remove(x)\nviewer.drones.list()") == [1, 2]
    assert unchecked_calls("admin.users.deactivate(x)") == [1]
    assert unchecked_calls("sessions.health().readiness()") == [1]
    assert unchecked_calls("assert admin.drones.remove(x).status_code == 204") == []
    assert unchecked_calls("skyhaul.drones.register()") == []


def test_no_test_drops_the_response_of_an_api_call() -> None:
    dropped = [
        f"{path.relative_to(REPOSITORY)}:{line}"
        for folder in ("tests/e2e", "tests/canary", "tests/infra", *API_LAYERS)
        for path in sorted((REPOSITORY / folder).rglob("*.py"))
        for line in unchecked_calls(path.read_text())
    ]

    assert dropped == [], "read .data or assert the status_code"
