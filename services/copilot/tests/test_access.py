"""Chat authorization at the HTTP boundary. The fleet API owns the identity and sandbox."""

import secrets
from collections.abc import Iterator
from dataclasses import dataclass, field
from unittest.mock import Mock
from uuid import UUID, uuid4

import httpx
import pytest
import redis
from flask import g
from flask.testing import FlaskClient
from skyhaul_copilot import create_app
from skyhaul_copilot.access import Owner

MESSAGES = "/api/v1/copilot/messages"
CONFIRM = "/api/v1/copilot/proposals/00000000-0000-4000-8000-000000000001/confirm"


@dataclass
class Fleet:
    user_id: UUID = field(default_factory=uuid4)
    role: str = "visitor"
    state: str = "RUNNING"
    namespace: str = "sbaaaaaaaaaa"
    active: bool = True
    drone_ids: tuple[str, ...] = ("sbaaaaaaaaaa-d001",)
    replies: dict[str, httpx.Response] = field(default_factory=dict)
    requests: list[httpx.Request] = field(default_factory=list)

    def reply(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path in self.replies:
            return self.replies[path]
        if path == "/api/v1/auth/me":
            return httpx.Response(
                200, json={"id": str(self.user_id), "role": self.role, "is_active": self.active}
            )
        assert path == "/api/v1/sandbox"
        return httpx.Response(
            200,
            json={"state": self.state, "namespace": self.namespace, "drone_ids": self.drone_ids},
        )


@pytest.fixture
def fleet() -> Fleet:
    return Fleet()


@pytest.fixture
def auth() -> dict[str, str]:
    return {"Authorization": "Bearer " + secrets.token_urlsafe()}


@pytest.fixture
def ping(monkeypatch: pytest.MonkeyPatch) -> Mock:
    probe = Mock(return_value=True)
    monkeypatch.setattr(redis.Redis, "ping", probe)
    return probe


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, fleet: Fleet, ping: Mock) -> Iterator[FlaskClient]:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(redis.Redis, "getdel", Mock(return_value=None))
    monkeypatch.setenv("FLEET_API_URL", "http://fleet/api/v1/")
    monkeypatch.setenv("REDIS_HOST", "redis")
    monkeypatch.setenv("COPILOT_REDIS_PASSWORD", secrets.token_urlsafe())
    with create_app(transport=httpx.MockTransport(fleet.reply)).test_client() as client:
        yield client


@pytest.mark.parametrize("path", [MESSAGES, CONFIRM])
def test_chat_requires_bearer_login(client: FlaskClient, path: str) -> None:
    assert client.post(path).status_code == 401


@pytest.mark.parametrize("role", ["visitor", "admin"])
def test_running_sandbox_owner_comes_from_fleet(
    client: FlaskClient, fleet: Fleet, auth: dict[str, str], role: str
) -> None:
    fleet.role = role
    client.post(MESSAGES, headers=auth, json={"namespace": "sbbbbbbbbbbb"})
    assert g.owner == Owner(fleet.user_id, fleet.namespace, fleet.drone_ids)


@pytest.mark.parametrize("path", [MESSAGES, CONFIRM])
def test_fleet_checks_use_callers_token(
    client: FlaskClient, fleet: Fleet, auth: dict[str, str], path: str
) -> None:
    client.post(path, headers=auth)
    assert [(r.url.path, r.headers["authorization"]) for r in fleet.requests] == [
        ("/api/v1/auth/me", auth["Authorization"]),
        ("/api/v1/sandbox", auth["Authorization"]),
    ]


@pytest.mark.parametrize("role", ["viewer", "dispatcher"])
def test_staff_without_sandbox_permission_are_denied(
    client: FlaskClient, fleet: Fleet, auth: dict[str, str], role: str
) -> None:
    fleet.role = role
    assert client.post(MESSAGES, headers=auth).status_code == 403


def test_disabled_user_is_denied(client: FlaskClient, fleet: Fleet, auth: dict[str, str]) -> None:
    fleet.active = False
    assert client.post(MESSAGES, headers=auth).status_code == 403


@pytest.mark.parametrize("state", ["STARTING", "STOPPING", "STOPPED", "FAILED"])
def test_sandbox_must_be_running(
    client: FlaskClient, fleet: Fleet, auth: dict[str, str], state: str
) -> None:
    fleet.state = state
    assert client.post(MESSAGES, headers=auth).status_code == 403


@pytest.mark.parametrize(
    ("path", "upstream", "expected"),
    [
        ("auth/me", 401, 401),
        ("sandbox", 401, 401),
        ("sandbox", 403, 403),
        ("sandbox", 404, 403),
        ("auth/me", 500, 503),
        ("auth/me", 302, 503),
    ],
)
def test_fleet_denial_or_outage(
    client: FlaskClient, fleet: Fleet, auth: dict[str, str], path: str, upstream: int, expected: int
) -> None:
    fleet.replies["/api/v1/" + path] = httpx.Response(
        upstream, headers={"Location": "http://other.invalid/"}
    )
    assert client.post(MESSAGES, headers=auth).status_code == expected


def test_invalid_namespace_cannot_authorize_chat(
    client: FlaskClient, fleet: Fleet, auth: dict[str, str]
) -> None:
    fleet.namespace = "staff"
    assert client.post(MESSAGES, headers=auth).json["code"] == "chat_unavailable"
    assert "owner" not in g


def test_redis_outage_makes_service_unready(client: FlaskClient, ping: Mock) -> None:
    ping.side_effect = redis.ConnectionError()
    assert client.get("/readyz").status_code == 503


def test_ready_when_redis_answers(client: FlaskClient) -> None:
    assert client.get("/readyz").status_code == 200


def test_malformed_bearer_is_refused_before_forwarding(client: FlaskClient) -> None:
    assert client.post(MESSAGES, headers={"Authorization": "Bearer café"}).status_code == 401
