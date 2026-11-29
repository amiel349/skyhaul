"""Namespace scoping (ADR 0019, #82): ``scoped()`` branches on the role, and no API module
queries a namespaced table outside ``skyhaul_api/tenancy.py`` (the lint)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
import skyhaul_api
from skyhaul_api.tenancy import STAFF_ROLES, Principal, scoped
from skyhaul_fleet_core.models import Drone, Role, Telemetry, User
from sqlalchemy import Select, Update, select, update
from sqlalchemy.dialects import postgresql

TENANT_MODELS = {"Drone", "Mission", "Alert", "Command"}
QUERY_BUILDERS = {"select", "update", "delete"}
ROW_GETTERS = {"get", "get_one", "query"}
PACKAGE = Path(skyhaul_api.__file__).parent
CHOKE_POINT = PACKAGE / "tenancy.py"


def _sql(statement: Select[object] | Update) -> str:
    compiled = statement.compile(
        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
    )
    return str(compiled)


def _principal(role: Role, namespace: str | None) -> Principal:
    return Principal(User(role=role), namespace)


def test_staff_see_no_sandbox_but_their_own_and_a_visitor_only_their_namespace() -> None:
    statement = select(Drone).where(Drone.deleted_at.is_(None))
    for role in STAFF_ROLES:
        # #111: every namespace but the sandboxes (sb prefix), plus the caller's own one.
        fleet = _sql(scoped(statement, _principal(role, None)))
        assert fleet.endswith("AND (drones.namespace NOT LIKE 'sb' || '%%')")
        own = _sql(scoped(statement, _principal(role, "sbaaaa")))
        assert own.endswith(
            "AND ((drones.namespace NOT LIKE 'sb' || '%%') OR drones.namespace = 'sbaaaa')"
        )

    mine = _sql(scoped(statement, _principal(Role.VISITOR, "sbaaaa")))
    assert "drones.namespace = 'sbaaaa'" in mine
    # A visitor without a sandbox gets nothing, never the unscoped query.
    assert _sql(scoped(statement, _principal(Role.VISITOR, None))).endswith("WHERE false")

    removal = _sql(scoped(update(Drone).values(name="x"), _principal(Role.VISITOR, "sbaaaa")))
    assert "WHERE drones.namespace = 'sbaaaa'" in removal
    with pytest.raises(TypeError):  # not a namespaced table: a bug, for staff too
        scoped(select(Telemetry), _principal(Role.ADMIN, None))


def _references_tenant_model(node: ast.expr) -> bool:
    """``Drone`` or ``Drone.<column>``."""
    while isinstance(node, ast.Attribute):
        node = node.value
    return isinstance(node, ast.Name) and node.id in TENANT_MODELS


def _call_name(call: ast.Call) -> str | None:
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return None


def unscoped_queries(source: str) -> list[int]:
    """Line numbers of queries on a namespaced table: ``select/update/delete(<Model>...)``,
    ``session.get(<Model>, ...)`` or ``live_alerts()``."""
    calls = (node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Call))
    return sorted(call.lineno for call in calls if _is_unscoped(call))


def _is_unscoped(call: ast.Call) -> bool:
    name = _call_name(call)
    if name in QUERY_BUILDERS:
        return any(_references_tenant_model(arg) for arg in call.args)
    if name in ROW_GETTERS:
        return bool(call.args) and _references_tenant_model(call.args[0])
    return name == "live_alerts"


def test_no_api_module_queries_a_namespaced_table_outside_tenancy() -> None:
    # The lint itself must catch every form it claims to.
    caught = "select(Alert.id)\nupdate(Mission)\ndb().get(Drone, i)\nlive_alerts()\n"
    assert unscoped_queries(caught) == [1, 2, 3, 4]
    assert unscoped_queries("select(Telemetry)\nscoped_select(Drone, p)\n") == []

    modules = sorted(p for p in PACKAGE.rglob("*.py") if p != CHOKE_POINT)
    assert len(modules) > 20
    found = {
        str(path.relative_to(PACKAGE)): lines
        for path in modules
        if (lines := unscoped_queries(path.read_text()))
    }
    assert found == {}, "query these tables through skyhaul_api.tenancy"
