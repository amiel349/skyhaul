"""The permission matrix, from the OpenAPI spec (design doc, "The permission matrix").

Every gated route is called as every role, and the answer must be 403 exactly where the spec
says the role lacks the route's permission. The expected answers are read from the checked-in
contract (``x-permission`` per operation, ``x-role-permissions`` per role), never from the
product's own tables; ``test_auth_units.py`` keeps the app equal to the spec."""

from __future__ import annotations

import re
import uuid
from typing import Any

import pytest
from skyhaul_fleet_core.models import AuditEntry, Role
from sqlalchemy import select

from tests.client import routes
from tests.client.client import SkyhaulApi
from tests.client.route import Route
from tests.client.transport import ProbeAnswer

from .conftest import Skyhaul

pytestmark = pytest.mark.integration

ANY_USER = "any"
FLEET_BASE = "/api/v1"
FORBIDDEN = (403, "forbidden")


def gated_routes(contract: dict[str, Any]) -> list[tuple[Route, str]]:
    """Every fleet-API operation that needs a session, with the permission the spec names."""
    by_operation = {r.operation_id: r for r in routes.ROUTES if r.base == FLEET_BASE}
    return [
        (by_operation[operation["operationId"]], operation["x-permission"])
        for item in contract["paths"].values()
        for operation in item.values()
        if isinstance(operation, dict) and operation.get("security") != []
    ]


def call(api: SkyhaulApi, route: Route) -> ProbeAnswer:
    """With ids that route but name nothing: the permission check runs before any lookup."""
    params = {
        name: "missing-drone" if name == "drone_id" else str(uuid.uuid4())
        for name in re.findall(r"\{(\w+)\}", route.path)
    }
    body = {} if route.method in ("POST", "PATCH") else None
    return api.call(route, body=body, **params)


def holds(contract: dict[str, Any], role: str, permission: str) -> bool:
    return permission == ANY_USER or permission in contract["x-role-permissions"][role]


def test_every_gated_route_is_403_for_the_roles_without_its_permission_and_each_denial_is_audited(
    skyhaul_with_sandboxes: Skyhaul, contract: dict[str, Any]
) -> None:
    """Sandboxes are on, so the sandbox routes reach the permission check (off, they are 404
    for everyone before it)."""
    sky = skyhaul_with_sandboxes
    gated = gated_routes(contract)
    visit = sky.visitor()
    people = {
        "admin": sky.actor(Role.ADMIN),
        "dispatcher": sky.actor(Role.DISPATCHER),
        "viewer": sky.actor(Role.VIEWER),
        "visitor": visit,
    }
    assert set(people) == set(contract["x-role-permissions"])

    for role, person in people.items():
        denials = 0
        for route, permission in gated:
            answer = call(person.api, route)
            if holds(contract, role, permission):
                held = answer.status < 500 and answer.status not in (401, 403)
                assert held, (role, route.operation_id, answer.status)
            else:
                denials += 1
                assert (answer.status, answer.error) == FORBIDDEN, (role, route.operation_id)
        with sky.database() as db:
            audited = list(
                db.scalars(
                    select(AuditEntry)
                    .where(AuditEntry.actor_user_id == uuid.UUID(person.user.id))
                    .where(AuditEntry.action == "permission.denied")
                )
            )
        for entry in audited:
            assert entry.outcome == "denied"
            assert entry.data["route"]
            assert entry.data["request_id"]
        assert denials > 0 or role == "admin"
        assert len(audited) == denials, role


def test_every_gated_route_refuses_a_request_without_a_session(
    skyhaul_with_sandboxes: Skyhaul, contract: dict[str, Any]
) -> None:
    anonymous = skyhaul_with_sandboxes.sessions.anonymous()

    for route, _ in gated_routes(contract):
        answer = call(anonymous, route)
        assert (answer.status, answer.error) == (401, "unauthorized"), route.operation_id
