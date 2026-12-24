"""Chat authorization, against the copilot served over HTTP. The fleet API owns the identity and
the sandbox (ADR 0022): what copilot asked the fake fleet, and with which token, is the proof."""

from http import HTTPStatus

import pytest

from tests.client.domains.copilot import CopilotApi

from .conftest import Copilot

pytestmark = pytest.mark.integration

PROPOSAL = "00000000-0000-4000-8000-000000000001"


def _send(client: CopilotApi, operation: str) -> int:
    answer = client.ask("hello") if operation == "message" else client.ask_to_confirm(PROPOSAL)
    return answer.status


@pytest.mark.parametrize("operation", ["message", "confirm"])
def test_chat_requires_bearer_login(copilot: Copilot, operation: str) -> None:
    assert _send(copilot.anonymous(), operation) == HTTPStatus.UNAUTHORIZED


@pytest.mark.parametrize("role", ["visitor", "admin"])
def test_the_owners_drones_come_from_the_fleets_sandbox(copilot: Copilot, role: str) -> None:
    visitor = copilot.visitor(role=role)
    visitor.override("drones", HTTPStatus.OK, {"items": [], "next_cursor": None})

    answer = copilot.as_(visitor).ask("hello")

    assert answer.status == HTTPStatus.OK
    owned = [f"drones/{drone_id}" for drone_id in visitor.drone_ids]
    assert visitor.paths() == ["auth/me", "sandbox", "drones", *owned]


@pytest.mark.parametrize("operation", ["message", "confirm"])
def test_fleet_checks_use_the_callers_token(copilot: Copilot, operation: str) -> None:
    visitor = copilot.visitor()

    _send(copilot.as_(visitor), operation)

    assert visitor.paths()[:2] == ["auth/me", "sandbox"]
    assert {seen.authorization for seen in visitor.requests} == {visitor.authorization}


@pytest.mark.parametrize("role", ["viewer", "dispatcher"])
def test_staff_without_sandbox_permission_are_denied(copilot: Copilot, role: str) -> None:
    visitor = copilot.visitor(role=role)

    answer = copilot.as_(visitor).ask("hello")

    assert (answer.status, answer.error) == (HTTPStatus.FORBIDDEN, "sandbox_required")
    assert visitor.paths() == ["auth/me"]


def test_a_disabled_user_is_denied(copilot: Copilot) -> None:
    visitor = copilot.visitor(is_active=False)

    answer = copilot.as_(visitor).ask("hello")

    assert (answer.status, answer.error) == (HTTPStatus.FORBIDDEN, "sandbox_required")


@pytest.mark.parametrize("state", ["STARTING", "STOPPING", "STOPPED", "FAILED"])
def test_the_sandbox_must_be_running(copilot: Copilot, state: str) -> None:
    visitor = copilot.visitor(sandbox_state=state)

    answer = copilot.as_(visitor).ask("hello")

    assert (answer.status, answer.error) == (HTTPStatus.FORBIDDEN, "sandbox_required")
    assert visitor.paths() == ["auth/me", "sandbox"]


@pytest.mark.parametrize(
    ("path", "upstream", "status", "error"),
    [
        ("auth/me", HTTPStatus.UNAUTHORIZED, HTTPStatus.UNAUTHORIZED, "unauthorized"),
        ("sandbox", HTTPStatus.UNAUTHORIZED, HTTPStatus.UNAUTHORIZED, "unauthorized"),
        ("sandbox", HTTPStatus.FORBIDDEN, HTTPStatus.FORBIDDEN, "sandbox_required"),
        ("sandbox", HTTPStatus.NOT_FOUND, HTTPStatus.FORBIDDEN, "sandbox_required"),
        (
            "auth/me",
            HTTPStatus.INTERNAL_SERVER_ERROR,
            HTTPStatus.SERVICE_UNAVAILABLE,
            "chat_unavailable",
        ),
        ("auth/me", HTTPStatus.FOUND, HTTPStatus.SERVICE_UNAVAILABLE, "chat_unavailable"),
    ],
)
def test_a_fleet_denial_or_outage(
    copilot: Copilot, path: str, upstream: int, status: int, error: str
) -> None:
    visitor = copilot.visitor()
    visitor.override(path, upstream, headers={"Location": copilot.url})

    answer = copilot.as_(visitor).ask("hello")

    assert (answer.status, answer.error) == (status, error)


def test_an_invalid_namespace_cannot_authorize_chat(copilot: Copilot) -> None:
    visitor = copilot.visitor(namespace="staff")

    answer = copilot.as_(visitor).ask("hello")

    assert (answer.status, answer.error) == (HTTPStatus.SERVICE_UNAVAILABLE, "chat_unavailable")
    assert visitor.paths() == ["auth/me", "sandbox"]


def test_ready_when_redis_answers(copilot: Copilot) -> None:
    assert copilot.anonymous().readiness().status == HTTPStatus.OK


def test_not_ready_without_redis(copilot_without_redis: Copilot) -> None:
    answer = copilot_without_redis.anonymous().readiness()

    assert (answer.status, answer.error) == (HTTPStatus.SERVICE_UNAVAILABLE, "chat_unavailable")


def test_a_malformed_bearer_is_refused_before_forwarding(copilot: Copilot) -> None:
    visitor = copilot.visitor(token="not,a,token")  # noqa: S106 - not a secret, a malformed one

    answer = copilot.as_(visitor).ask("hello")

    assert (answer.status, answer.error) == (HTTPStatus.UNAUTHORIZED, "unauthorized")
    assert visitor.requests == []
