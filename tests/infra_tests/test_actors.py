"""Actors and their sessions, against a fake fleet API that records every request."""

from __future__ import annotations

import json
from collections.abc import Iterator
from http import HTTPStatus
from unittest.mock import Mock

import httpx
import pytest

from tests.client.actor import Actor
from tests.client.client import Account, ApiSessions, Credentials
from tests.client.framework_log import FrameworkLog
from tests.client.models import StaffRole
from tests.client.redaction import Redactor, Secret
from tests.infra.actors import ActorFactory, Actors, SharedActors
from tests.infra.skyhaul import Skyhaul

LIFETIME_S = 900


class FakeFleetApi:
    """Sign-in issues a new numbered token each time, and sets the refresh cookie."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.users: dict[str, dict[str, object]] = {}
        self.tokens: dict[str, str] = {}
        self.refuse_logins_of: set[str] = set()
        self.refuse_deactivating: set[str] = set()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path.removeprefix("/api/v1")
        body = json.loads(request.content) if request.content else {}
        if path == "/auth/login":
            return self._login(str(body["email"]))
        if path == "/users":
            return httpx.Response(HTTPStatus.CREATED, json=self._user(body["email"], body["role"]))
        if path.startswith("/users/"):
            user_id = path.rpartition("/")[2]
            if user_id in self.refuse_deactivating:
                return httpx.Response(HTTPStatus.SERVICE_UNAVAILABLE, json={"error": "down"})
            self.users[user_id]["is_active"] = body["is_active"]
            return httpx.Response(HTTPStatus.OK, json=self.users[user_id])
        return httpx.Response(HTTPStatus.NO_CONTENT)

    def _user(self, email: str, role: str) -> dict[str, object]:
        user_id = f"u{len(self.users) + 1}"
        self.users[user_id] = {"id": user_id, "email": email, "role": role, "is_active": True}
        return self.users[user_id]

    def _login(self, email: str) -> httpx.Response:
        if any(email.startswith(prefix) for prefix in self.refuse_logins_of):
            return httpx.Response(HTTPStatus.UNAUTHORIZED, json={"error": "invalid_credentials"})
        found = [u for u in self.users.values() if u["email"] == email]
        user = found[0] if found else self._user(email, "admin")
        token = f"token-number-{len(self.tokens) + 1}"
        self.tokens[token] = email
        return httpx.Response(
            HTTPStatus.OK,
            json={
                "access_token": token,
                "token_type": "Bearer",
                "expires_in": LIFETIME_S,
                "user": user,
                "csrf_token": "csrf",
            },
            headers={"Set-Cookie": "skyhaul_refresh=cookie-value"},
        )

    def calls(self, ending: str) -> list[httpx.Request]:
        return [r for r in self.requests if r.url.path.endswith(ending)]

    def token_of(self, request: httpx.Request) -> str:
        return str(request.headers["Authorization"]).removeprefix("Bearer ")

    def active(self, actor: Account | Actor) -> object:
        return self.users[actor.user.id]["is_active"]


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def server() -> FakeFleetApi:
    return FakeFleetApi()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def redactor() -> Redactor:
    return Redactor()


@pytest.fixture
def sessions(server: FakeFleetApi, clock: FakeClock, redactor: Redactor) -> Iterator[ApiSessions]:
    transport = httpx.MockTransport(server)
    with httpx.Client(base_url="http://stack.test", transport=transport) as client:
        yield ApiSessions(client, FrameworkLog(redactor), redactor, clock)


@pytest.fixture
def factory(sessions: ApiSessions, redactor: Redactor) -> ActorFactory:
    bootstrap = sessions.sign_in(Credentials("bootstrap@example.com", Secret("bootstrap-pw")))
    return ActorFactory(bootstrap.api.users, sessions, redactor, "tag")


@pytest.fixture
def shared(factory: ActorFactory) -> SharedActors:
    return SharedActors(factory)


def _skyhaul(actors: Actors) -> Skyhaul:
    return Skyhaul(
        actors=actors,
        db=Mock(),
        workspace=Mock(),
        visitors=Mock(),
        waiter=Mock(),
        sessions=Mock(),
        missions=Mock(),
        events=Mock(),
        edge=Mock(),
        scripted_chat=Mock(),
    )


def test_an_actor_signs_in_on_first_use_and_is_reused_by_later_tests(
    server: FakeFleetApi, shared: SharedActors, factory: ActorFactory
) -> None:
    first_test = _skyhaul(Actors(shared, factory))
    assert len(server.calls("/auth/login")) == 1  # the bootstrap admin only

    viewer = first_test.viewer
    second_test = _skyhaul(Actors(shared, factory))

    assert first_test.viewer is viewer
    assert second_test.viewer.api is viewer.api
    assert viewer.user.role == "viewer"
    assert len(server.calls("/auth/login")) == 2


def test_a_test_starts_as_the_admin(shared: SharedActors, factory: ActorFactory) -> None:
    skyhaul = _skyhaul(Actors(shared, factory))

    assert skyhaul.api is skyhaul.admin.api
    assert skyhaul.admin.user.role == "admin"


def test_switching_actors_never_signs_anyone_out(
    server: FakeFleetApi, shared: SharedActors, factory: ActorFactory
) -> None:
    skyhaul = _skyhaul(Actors(shared, factory))
    actors = [skyhaul.admin, skyhaul.dispatcher, skyhaul.viewer, skyhaul.admin]

    for actor in actors:
        actor.api.drones.remove("e1-d1")

    used = [server.tokens[server.token_of(r)] for r in server.calls("/drones/e1-d1")]
    assert used == [actor.user.email for actor in actors]
    assert len(server.calls("/auth/login")) == 4  # bootstrap and one per role
    assert server.calls("/auth/logout") == []
    # Without its cookie, a sign-in cannot revoke the session of another.
    assert not any("cookie" in request.headers for request in server.requests)


def test_a_new_actor_is_separate_and_only_it_is_retired_after_the_test(
    server: FakeFleetApi, shared: SharedActors, factory: ActorFactory
) -> None:
    actors = Actors(shared, factory)
    skyhaul = _skyhaul(actors)
    shared_dispatcher = skyhaul.dispatcher

    separate = skyhaul.new_actor(StaffRole.DISPATCHER)
    another = skyhaul.new_actor(StaffRole.DISPATCHER)
    actors.retire_new()

    ids = {shared_dispatcher.user.id, separate.user.id, another.user.id}
    assert len(ids) == 3
    assert skyhaul.dispatcher is shared_dispatcher
    assert _skyhaul(Actors(shared, factory)).dispatcher.api is shared_dispatcher.api
    assert server.active(shared_dispatcher) is True
    assert (server.active(separate), server.active(another)) == (False, False)


def test_retiring_the_worker_deactivates_every_shared_actor_even_if_one_fails(
    server: FakeFleetApi, shared: SharedActors
) -> None:
    admin, viewer = shared.get(StaffRole.ADMIN), shared.get(StaffRole.VIEWER)
    server.refuse_deactivating.add(admin.user.id)

    with pytest.raises(ExceptionGroup, match="could not retire"):
        shared.retire()

    assert server.active(viewer) is False


def test_a_user_whose_first_sign_in_fails_is_not_left_active(
    server: FakeFleetApi, factory: ActorFactory
) -> None:
    server.refuse_logins_of.add("viewer-")

    with pytest.raises(AssertionError, match="invalid_credentials"):
        factory.create(StaffRole.VIEWER)

    created = [u for u in server.users.values() if u["role"] == "viewer"]
    assert [u["is_active"] for u in created] == [False]


def test_a_long_run_signs_in_again_before_the_token_expires(
    server: FakeFleetApi, sessions: ApiSessions, clock: FakeClock, redactor: Redactor
) -> None:
    actor = sessions.sign_in(Credentials("long@example.com", Secret("long-run-pw")))
    used: list[str] = []

    for seconds_after_sign_in in (0, 839, 840, 841, 840 + 839, 840 + 840):
        clock.now = 1000.0 + seconds_after_sign_in
        actor.api.drones.remove("e1-d1")
        used.append(server.token_of(server.requests[-1]))

    # Renewed 60 s before the 900 s lifetime ends, counted from when each sign-in was asked.
    assert used == [f"token-number-{n}" for n in (1, 1, 2, 2, 2, 3)]
    assert len(server.calls("/auth/login")) == 3
    assert not any("cookie" in request.headers for request in server.requests)
    assert "token-number-3" not in redactor.redact("saw token-number-3")
