"""The browser lifecycle with a fake Playwright: what starts, what is shared, who signs in,
and what is closed when. No browser runs."""

from __future__ import annotations

from collections.abc import Iterator
from http import HTTPStatus
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, Mock

import pytest

from tests.client.client import Account, Credentials
from tests.client.models import StaffRole, User
from tests.client.redaction import Redactor, Secret
from tests.e2e.ui.infra.browser import BrowserHost
from tests.e2e.ui.infra.browser_artifacts import BrowserArtifacts
from tests.e2e.ui.infra.facade import UiSkyhaul
from tests.e2e.ui.infra.network import other_origins
from tests.e2e.ui.infra.pages.login import PasswordInRecordingError
from tests.e2e.ui.infra.scope import BrowserScope
from tests.e2e.ui.infra.sessions import (
    FRESH_STORAGE_SCRIPT,
    AuthRequests,
    RoleSessions,
    SessionFactory,
    SignInError,
)
from tests.infra.actors import Actors
from tests.infra.timeouts import Timeouts

WEB = "http://web.test:28080"
TOKEN = "-".join(["access", "token", "from", "the", "browser"])


class FakeBrowser:
    """Hands out fake contexts and remembers them with the options they were made with."""

    def __init__(self) -> None:
        self.contexts: list[MagicMock] = []
        self.options: list[dict[str, Any]] = []
        self.connected = True
        self.sign_in_status = HTTPStatus.OK
        self.closed = False

    def new_context(self, **options: Any) -> MagicMock:
        context = MagicMock(name=f"context-{len(self.contexts) + 1}")
        context.browser = self
        response = context.request.post.return_value
        response.status = self.sign_in_status
        response.json.return_value = {
            "access_token": TOKEN,
            "expires_in": 900,
            "user": {"id": "u1", "email": "a@example.com", "role": "viewer", "is_active": True},
        }
        context.cookies.return_value = [{"name": "skyhaul_refresh", "value": "refresh-value"}]
        context.new_page.side_effect = lambda: MagicMock(name="page")
        self.contexts.append(context)
        self.options.append(options)
        return context

    def is_connected(self) -> bool:
        return self.connected

    def close(self) -> None:
        self.closed = True


class FakePlaywright:
    def __init__(self) -> None:
        self.launched: list[FakeBrowser] = []
        self.launch_options: list[dict[str, Any]] = []
        self.starts = 0
        self.stopped = False
        self.chromium = self

    def start(self) -> Any:
        self.starts += 1
        return self

    def launch(self, **options: Any) -> FakeBrowser:
        self.launch_options.append(options)
        self.launched.append(FakeBrowser())
        return self.launched[-1]

    def stop(self) -> None:
        self.stopped = True


def _account(name: str, role: StaffRole = StaffRole.VIEWER) -> Account:
    user = User(id=name, email=f"{name}@example.com", role=role.value, is_active=True)
    credentials = Credentials(user.email, Secret(f"password-of-{name}"))
    return Account(user, Mock(), credentials, Mock())


@pytest.fixture
def playwright() -> FakePlaywright:
    return FakePlaywright()


@pytest.fixture
def host(playwright: FakePlaywright) -> BrowserHost:
    return BrowserHost({"headless": False, "slow_mo": 200}, start=playwright.start)


@pytest.fixture
def redactor() -> Redactor:
    return Redactor()


@pytest.fixture
def factory(host: BrowserHost, redactor: Redactor) -> SessionFactory:
    return SessionFactory(host.browser, WEB, Timeouts(), redactor, Path("videos"))


@pytest.fixture
def roles(factory: SessionFactory) -> Iterator[RoleSessions]:
    sessions = RoleSessions(factory)
    yield sessions
    sessions.close()


def _scope(roles: RoleSessions, factory: SessionFactory) -> BrowserScope:
    return BrowserScope(roles, factory, Mock(spec=BrowserArtifacts))


def _skyhaul(scope: BrowserScope) -> UiSkyhaul:
    accounts = {role: _account(f"shared-{role.value}", role) for role in StaffRole}
    actors = Mock(spec=Actors)
    actors.shared.side_effect = accounts.__getitem__
    actors.new.side_effect = lambda role: _account(f"new-{role.value}", role)
    return UiSkyhaul(
        actors=actors,
        browser=scope,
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


def _contexts(playwright: FakePlaywright) -> list[MagicMock]:
    return [context for browser in playwright.launched for context in browser.contexts]


def test_a_test_that_only_calls_the_api_starts_no_browser(
    playwright: FakePlaywright, roles: RoleSessions, factory: SessionFactory
) -> None:
    scope = _scope(roles, factory)
    skyhaul = _skyhaul(scope)

    for actor in (skyhaul.admin, skyhaul.dispatcher, skyhaul.new_actor(StaffRole.VIEWER)):
        actor.api.drones.get("e1-d1")
    scope.close(failed=False)

    assert playwright.starts == 0


def test_one_browser_serves_the_worker_with_the_command_lines_launch_options(
    playwright: FakePlaywright, host: BrowserHost
) -> None:
    assert host.browser() is host.browser()
    host.close()

    assert (playwright.starts, playwright.launch_options) == (
        1,
        [{"headless": False, "slow_mo": 200}],
    )
    assert playwright.stopped
    assert playwright.launched[0].closed


def test_a_browser_that_died_is_launched_again(
    playwright: FakePlaywright, host: BrowserHost
) -> None:
    first = host.browser()
    playwright.launched[0].connected = False

    assert host.browser() is not first
    assert (playwright.starts, len(playwright.launched)) == (1, 2)


def test_a_shared_actor_signs_in_once_per_worker_and_gets_a_new_tab_in_each_test(
    playwright: FakePlaywright, roles: RoleSessions, factory: SessionFactory
) -> None:
    for _ in range(3):
        scope = _scope(roles, factory)
        skyhaul = _skyhaul(scope)
        assert skyhaul.viewer.ui is skyhaul.viewer.ui  # one tab per actor and test
        scope.close(failed=False)

    (context,) = _contexts(playwright)
    assert context.request.post.call_count == 1
    assert context.new_page.call_count == 3
    context.close.assert_not_called()


def test_the_sign_in_uses_the_contexts_own_client_and_no_saved_state(
    playwright: FakePlaywright, factory: SessionFactory, redactor: Redactor
) -> None:
    factory.signed_in(_account("clerk").credentials)

    (context,) = _contexts(playwright)
    (path,), options = context.request.post.call_args
    assert path == "/api/v1/auth/login"
    assert options["data"] == {"email": "clerk@example.com", "password": "password-of-clerk"}
    (made_with,) = playwright.launched[0].options
    assert made_with["base_url"] == WEB
    assert "storage_state" not in made_with
    context.storage_state.assert_not_called()
    # What the browser received is known to the redactor from now on.
    assert TOKEN not in redactor.redact(f"saw {TOKEN} and refresh-value")
    assert "refresh-value" not in redactor.redact("saw refresh-value")


def test_a_refused_sign_in_closes_the_context_and_names_only_the_status(
    playwright: FakePlaywright, host: BrowserHost, factory: SessionFactory
) -> None:
    host.browser()
    playwright.launched[0].sign_in_status = HTTPStatus.UNAUTHORIZED

    with pytest.raises(SignInError, match="refused with 401") as raised:
        factory.signed_in(_account("clerk").credentials)

    assert "password-of-clerk" not in str(raised.value)
    _contexts(playwright)[0].close.assert_called_once()


def test_two_actors_have_their_own_contexts_and_tabs_at_the_same_time(
    playwright: FakePlaywright, roles: RoleSessions, factory: SessionFactory
) -> None:
    scope = _scope(roles, factory)
    skyhaul = _skyhaul(scope)

    assert skyhaul.ui is skyhaul.admin.ui
    assert skyhaul.dispatcher.ui is not skyhaul.admin.ui

    assert len(_contexts(playwright)) == 2
    scope.close(failed=False)


def test_a_new_actors_context_is_closed_with_the_test_and_shared_ones_stay_signed_in(
    playwright: FakePlaywright, roles: RoleSessions, factory: SessionFactory
) -> None:
    scope = _scope(roles, factory)
    skyhaul = _skyhaul(scope)
    _ = skyhaul.viewer.ui, skyhaul.new_actor(StaffRole.VIEWER).ui, skyhaul.signed_out_ui()
    shared, separate, signed_out = _contexts(playwright)

    scope.close(failed=False)

    shared.close.assert_not_called()
    separate.close.assert_called_once()
    signed_out.close.assert_called_once()
    signed_out.request.post.assert_not_called()
    # Nobody is signed out: the only request a context ever makes is its sign-in.
    assert shared.request.post.call_count == 1


def test_a_failed_test_replaces_its_shared_context_so_the_next_one_starts_clean(
    playwright: FakePlaywright, roles: RoleSessions, factory: SessionFactory
) -> None:
    for failed in (True, False):
        scope = _scope(roles, factory)
        _ = _skyhaul(scope).viewer.ui
        scope.close(failed=failed)

    first, second = _contexts(playwright)
    first.close.assert_called_once()
    second.close.assert_not_called()


def test_every_tab_is_closed_even_if_one_fails_to(
    playwright: FakePlaywright, roles: RoleSessions, factory: SessionFactory
) -> None:
    scope = _scope(roles, factory)
    skyhaul = _skyhaul(scope)
    _ = skyhaul.new_actor(StaffRole.VIEWER).ui, skyhaul.new_actor(StaffRole.VIEWER).ui
    first, second = _contexts(playwright)
    first.close.side_effect = RuntimeError("stuck")

    with pytest.raises(ExceptionGroup, match="closing the browser tabs failed"):
        scope.close(failed=False)

    second.close.assert_called_once()


def test_a_new_tab_starts_with_empty_origin_storage(
    playwright: FakePlaywright, factory: SessionFactory
) -> None:
    tab = factory.signed_out().new_tab()

    tab.page.add_init_script.assert_called_once_with(FRESH_STORAGE_SCRIPT)  # type: ignore[attr-defined]


def test_a_password_can_be_typed_only_where_nothing_is_recorded(
    roles: RoleSessions, factory: SessionFactory
) -> None:
    scope = _scope(roles, factory)
    skyhaul = _skyhaul(scope)
    clerk = skyhaul.new_actor(StaffRole.VIEWER)

    with pytest.raises(PasswordInRecordingError, match="signed_out_ui"):
        clerk.ui.login.sign_in(clerk.credentials)
    skyhaul.signed_out_ui().login.sign_in(clerk.credentials)
    scope.close(failed=False)


@pytest.mark.parametrize(
    ("pending", "waits"),
    [(["http://web.test/api/v1/auth/refresh"], 1), (["http://web.test/api/v1/drones"], 0)],
)
def test_a_tab_waits_for_its_auth_requests_before_it_closes(pending: list[str], waits: int) -> None:
    page = MagicMock()
    page.is_closed.return_value = False
    auth = AuthRequests(page, 1000)
    listeners = {call.args[0]: call.args[1] for call in page.on.call_args_list}
    requests = [Mock(url=url) for url in pending]
    for request in requests:
        listeners["request"](request)

    auth.settle()

    assert page.wait_for_event.call_count == waits
    for request in requests:
        listeners["requestfinished"](request)
    assert not auth.pending


@pytest.mark.parametrize(
    ("url", "leaves"),
    [
        (f"{WEB}/", False),
        (f"{WEB}/api/v1/drones", False),
        (WEB, False),
        ("https://tiles.example.com/1/2/3.png", True),
        ("http://web.test:28000/api/v1/drones", True),
        (f"{WEB}0/", True),
        ("http://web.test:28080.evil.example/", True),
    ],
)
def test_only_the_web_origin_is_reached(url: str, leaves: bool) -> None:
    assert bool(other_origins(WEB).search(url)) is leaves
