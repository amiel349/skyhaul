"""The visitor actor: one session shared by the browser and the API client, no simulator
handle, no sandbox namespace made by the framework, and a simulation stopped at the end.

Fakes only at the edges: the fleet API (an httpx mock) and the browser context (a mock whose
``response`` listener the tests call, as Playwright would)."""

from __future__ import annotations

import ast
import inspect
import re
from collections.abc import Callable
from http import HTTPStatus
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, Mock

import httpx
import pytest
from playwright.sync_api import Error as PlaywrightError

from tests.client.client import ApiSessions, Credentials
from tests.client.domains.sandbox import SandboxApi
from tests.client.framework_log import FrameworkLog
from tests.client.models import Sandbox, SandboxState
from tests.client.redaction import PLACEHOLDER, Redactor, Secret
from tests.e2e.ui.infra.browser_artifacts import BrowserArtifacts
from tests.e2e.ui.infra.facade import UiSkyhaul
from tests.e2e.ui.infra.pages.login import PasswordInRecordingError
from tests.e2e.ui.infra.scope import VISITOR_LOG_WITHHELD, BrowserScope, VisitorBrowser
from tests.e2e.ui.infra.session_secrets import BrowserSecrets
from tests.e2e.ui.infra.sessions import RoleSessions, SessionFactory
from tests.e2e.ui.infra.visitor import UiVisitors, Visitor
from tests.e2e.ui.infra.visitor_access import VisitorAccess, VisitorNotEnteredError
from tests.infra.actors import Actors
from tests.infra.settings import REQUIRED
from tests.infra.timeouts import Timeouts
from tests.infra.waiting import Waiter
from tests.infra_tests.conftest import REPOSITORY, Project
from tests.infra_tests.test_browser_artifacts import FakeTab, Report

WEB = "http://web.test:28080"
VISIT = "/api/v1/auth/visitor"
WAIT_MS = Timeouts().event * 1000
REFRESH = "/api/v1/auth/refresh"


def _canary(kind: str) -> str:
    return "".join(["Canary", kind, "Vz52nQ"])


def _answer(
    path: str, token: str, user_id: str = "visitor-1", status: int = HTTPStatus.CREATED
) -> MagicMock:
    response = MagicMock(url=f"{WEB}{path}", status=status)
    user = {"id": user_id, "email": f"{user_id}@visitor.invalid", "role": "visitor"}
    response.json.return_value = {
        "access_token": token,
        "token_type": "Bearer",
        "expires_in": 900,
        "user": {**user, "is_active": True},
        "csrf_token": _canary("Csrf"),
    }
    return response


class FakeFleetApi:
    """The sandbox routes of a fleet API. Every request is kept."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.stop_status = HTTPStatus.ACCEPTED
        self.simulations: list[dict[str, Any]] = []
        """What ``GET /sandbox`` shows, one by one. The last is shown from then on."""
        self.by_visitor: dict[str, list[dict[str, Any]]] = {}
        """The same for a visitor of its own, by the access token it acts with."""

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        shown = self.by_visitor.get(request.headers.get("Authorization", ""), self.simulations)
        if request.method == "DELETE" and request.url.path.endswith("/sandbox"):
            if self.stop_status != HTTPStatus.ACCEPTED:
                return httpx.Response(self.stop_status)
            # As the API answers a stop: the run, now STOPPING.
            stopping = {**(shown[0] if shown else _simulation("sbone")), "state": "STOPPING"}
            return httpx.Response(HTTPStatus.ACCEPTED, json=stopping)
        if request.url.path.endswith("/sandbox") and shown:
            return httpx.Response(HTTPStatus.OK, json=shown.pop(0) if len(shown) > 1 else shown[0])
        return httpx.Response(HTTPStatus.NOT_FOUND, json={"error": "not_found"})

    def of(self, method: str) -> list[httpx.Request]:
        return [r for r in self.requests if r.method == method]


def _model(simulation: dict[str, Any]) -> Sandbox:
    return Sandbox.model_validate(simulation)


def _simulation(namespace: str, state: str = "RUNNING") -> dict[str, Any]:
    return {
        "namespace": namespace,
        "state": state,
        "drone_count": 1,
        "drone_ids": [f"{namespace}-d001"],
        "patrols": False,
        "idle_expires_at": None,
        "error": None,
    }


class FakeBrowsers:
    """Visitor tabs whose pages were never opened, until ``open_page`` makes the app start the
    session: it answers ``POST /auth/visitor``."""

    def __init__(self, redactor: Redactor) -> None:
        self._redactor = redactor
        self.listeners: list[Callable[[Any], None]] = []
        self.made: list[VisitorBrowser] = []

    def visitor(self) -> VisitorBrowser:
        access, context = VisitorAccess(self._redactor, wait_ms=WAIT_MS), MagicMock()
        access.watch(context)
        self.listeners.append(context.on.call_args.args[1])
        browser = VisitorBrowser(Mock(), access)
        self.made.append(browser)
        return browser

    def open_page(self, index: int, token: str, user_id: str = "visitor-1") -> None:
        self.listeners[index](_answer(VISIT, token, user_id))


@pytest.fixture
def redactor() -> Redactor:
    return Redactor()


@pytest.fixture
def fleet() -> FakeFleetApi:
    return FakeFleetApi()


@pytest.fixture
def browsers(redactor: Redactor) -> FakeBrowsers:
    return FakeBrowsers(redactor)


@pytest.fixture
def framework_log(redactor: Redactor) -> FrameworkLog:
    return FrameworkLog(redactor)


LIMIT_S = 30.0


def _waiter_on_a_fake_clock(redactor: Redactor) -> Waiter:
    """Waits in fake time: the pauses cost nothing and a limit is met at once."""
    now = [0.0]

    def pause(seconds: float) -> None:
        now[0] += seconds

    return Waiter(timeout=LIMIT_S, redact=redactor.redact, clock=lambda: now[0], pause=pause)


@pytest.fixture
def visitors(
    fleet: FakeFleetApi, browsers: FakeBrowsers, redactor: Redactor, framework_log: FrameworkLog
) -> UiVisitors:
    client = httpx.Client(base_url="http://stack.test", transport=httpx.MockTransport(fleet))
    sessions = ApiSessions(client, framework_log, redactor)
    return UiVisitors(browsers, sessions, _waiter_on_a_fake_clock(redactor), timeout=LIMIT_S)


# --- one session, seen by the browser and the API client ----------------------------------


def test_the_visitors_api_acts_with_the_session_the_app_started_and_never_signs_in(
    visitors: UiVisitors, browsers: FakeBrowsers, fleet: FakeFleetApi, redactor: Redactor
) -> None:
    visitor = visitors.new()
    browsers.open_page(0, _canary("Access"), user_id="visitor-7")

    fleet.simulations.append(_simulation("sbabc"))
    assert visitor.api.sandbox.current().status_code == HTTPStatus.OK

    (request,) = fleet.requests
    assert request.headers["Authorization"] == f"Bearer {_canary('Access')}"
    assert "cookie" not in request.headers
    assert visitor.user.id == "visitor-7"
    assert visitor.user.role == "visitor"
    # Registered the moment it arrived: no later text can show it.
    assert redactor.redact(f"saw {_canary('Access')}") == f"saw {PLACEHOLDER}"


def test_the_framework_log_of_a_visitors_calls_holds_no_token(
    visitors: UiVisitors, browsers: FakeBrowsers, fleet: FakeFleetApi, framework_log: FrameworkLog
) -> None:
    visitor = visitors.new()
    browsers.open_page(0, _canary("Access"))
    fleet.simulations += [_simulation("sbabc"), _simulation("sbabc", "STOPPED")]

    assert visitor.api.sandbox.current().status_code == HTTPStatus.OK
    visitor.end_simulation()

    assert "/api/v1/sandbox" in framework_log.text()
    assert "Canary" not in framework_log.text()
    assert "uthorization" not in framework_log.text()


def test_a_refresh_by_the_page_gives_the_api_client_the_newer_token(
    visitors: UiVisitors, browsers: FakeBrowsers, fleet: FakeFleetApi
) -> None:
    visitor = visitors.new()
    browsers.open_page(0, _canary("First"))
    browsers.listeners[0](_answer(REFRESH, _canary("Second"), status=HTTPStatus.OK))

    fleet.simulations.append(_simulation("sbabc"))
    assert visitor.api.sandbox.current().status_code == HTTPStatus.OK

    assert fleet.requests[0].headers["Authorization"] == f"Bearer {_canary('Second')}"


@pytest.mark.parametrize(
    "heard",
    [
        _answer("/api/v1/auth/login", "login-token"),
        _answer("/api/v1/drones", "other-token"),
        _answer(VISIT, "refused-token", status=HTTPStatus.TOO_MANY_REQUESTS),
    ],
    ids=["a staff login", "another route", "a refused visit"],
)
def test_only_the_answers_that_start_or_renew_a_session_give_a_token(
    heard: MagicMock, browsers: FakeBrowsers, visitors: UiVisitors
) -> None:
    visitor = visitors.new()

    browsers.listeners[0](heard)

    with pytest.raises(VisitorNotEnteredError, match="open the visitor's page"):
        _ = visitor.user


def test_an_answer_that_cannot_be_read_changes_nothing(
    browsers: FakeBrowsers, visitors: UiVisitors
) -> None:
    visitor = visitors.new()
    browsers.open_page(0, _canary("Kept"))
    unreadable = _answer(REFRESH, _canary("Lost"), status=HTTPStatus.OK)
    unreadable.json.side_effect = PlaywrightError("the tab closed")

    browsers.listeners[0](unreadable)

    assert visitor.user.id == "visitor-1"
    assert browsers.made[0].access.bearer().reveal() == _canary("Kept")


def test_every_visitor_is_new_and_has_a_session_of_its_own(
    visitors: UiVisitors, browsers: FakeBrowsers
) -> None:
    first, second = visitors.new(), visitors.new()
    browsers.open_page(0, _canary("One"), user_id="visitor-1")
    browsers.open_page(1, _canary("Two"), user_id="visitor-2")

    assert first is not second
    assert (first.user.id, second.user.id) == ("visitor-1", "visitor-2")
    assert first.ui is not second.ui


# --- waiting for the simulation -----------------------------------------------------------


def test_a_visitor_that_never_had_a_simulation_gets_a_404(
    visitors: UiVisitors, browsers: FakeBrowsers, fleet: FakeFleetApi
) -> None:
    visitor = visitors.new()
    browsers.open_page(0, _canary("Access"))

    assert visitor.api.sandbox.current().status_code == HTTPStatus.NOT_FOUND

    fleet.simulations.append(_simulation("sbabc"))
    assert visitor.api.sandbox.current().status_code == HTTPStatus.OK


def test_a_restart_is_waited_for_by_its_new_namespace_not_by_the_one_it_replaced(
    visitors: UiVisitors, browsers: FakeBrowsers, fleet: FakeFleetApi
) -> None:
    visitor = visitors.new()
    browsers.open_page(0, _canary("Access"))
    fleet.simulations += [
        _simulation("sbold"),
        _simulation("sbnew", state="STARTING"),
        _simulation("sbnew"),
    ]

    found = visitor.wait_for_simulation(SandboxState.RUNNING, other_than="sbold")

    assert (found.namespace, found.state) == ("sbnew", SandboxState.RUNNING)
    assert len(fleet.of("GET")) == 3


# --- the end of the visit -----------------------------------------------------------------


def _bearer(kind: str) -> str:
    return f"Bearer {_canary(kind)}"


def test_the_simulation_is_stopped_through_the_visitors_own_api(
    visitors: UiVisitors, browsers: FakeBrowsers, fleet: FakeFleetApi
) -> None:
    visitors.new()
    visitors.new()
    browsers.open_page(0, _canary("One"))
    browsers.open_page(1, _canary("Two"), user_id="visitor-2")
    for kind, namespace in (("One", "sbone"), ("Two", "sbtwo")):
        fleet.by_visitor[_bearer(kind)] = [
            _simulation(namespace),
            _simulation(namespace, "STOPPED"),
        ]

    visitors.end_simulations()

    stops = fleet.of("DELETE")
    assert [r.headers["Authorization"] for r in stops] == [_bearer("One"), _bearer("Two")]
    assert all(r.url.path == "/api/v1/sandbox" for r in stops)


def test_a_stop_is_not_finished_until_the_simulation_has_ended(
    visitors: UiVisitors, browsers: FakeBrowsers, fleet: FakeFleetApi
) -> None:
    """A stop answers 202 at once; the simulation is STOPPING until the simulator is reset."""
    fleet.simulations += [
        _simulation("sbone"),
        _simulation("sbone", "STOPPING"),
        _simulation("sbone", "STOPPING"),
        _simulation("sbone", "STOPPED"),
    ]
    visitor = visitors.new()
    browsers.open_page(0, _canary("Access"))

    visitor.end_simulation()

    assert len(fleet.of("DELETE")) == 1  # a stopping simulation is not stopped again
    assert len(fleet.of("GET")) >= 5  # the four states, and a second look at the last


def test_a_replacement_that_appears_after_the_old_run_ended_is_stopped_too(
    visitors: UiVisitors, browsers: FakeBrowsers, fleet: FakeFleetApi
) -> None:
    """A restart stops the old run inside its request and only then adds the new one: a
    stop sent in between sees the old run, or nothing, and the new run follows it."""
    fleet.simulations += [
        _simulation("sbold"),
        _simulation("sbold", "STOPPED"),
        _simulation("sbnew"),
        _simulation("sbnew", "STOPPING"),
        _simulation("sbnew", "STOPPED"),
    ]
    visitor = visitors.new()
    browsers.open_page(0, _canary("Access"))

    visitor.end_simulation()

    assert len(fleet.of("DELETE")) == 2
    assert visitor.api.sandbox.current().data == _model(_simulation("sbnew", "STOPPED"))


def test_a_start_that_was_still_on_its_way_is_found_by_the_second_look(
    visitors: UiVisitors, browsers: FakeBrowsers, fleet: FakeFleetApi
) -> None:
    """The page opened and the test failed before the app's first start was inserted."""
    visitor = visitors.new()
    browsers.open_page(0, _canary("Access"))
    fleet.simulations += [_simulation("sbnew", "STARTING")]

    # The first look found nothing (404), then the row appeared: the answers change from here.
    assert visitor.api.sandbox.current().status_code == HTTPStatus.OK
    fleet.simulations[:] = [
        _simulation("sbnew", "STARTING"),
        _simulation("sbnew", "STOPPING"),
        _simulation("sbnew", "STOPPED"),
    ]
    visitor.end_simulation()

    assert len(fleet.of("DELETE")) == 1


def test_a_visitor_with_no_simulation_is_looked_at_twice_and_nothing_is_stopped(
    visitors: UiVisitors, browsers: FakeBrowsers, fleet: FakeFleetApi
) -> None:
    visitors.new()
    browsers.open_page(0, _canary("Access"))

    visitors.end_simulations()

    assert (len(fleet.of("GET")), len(fleet.of("DELETE"))) == (2, 0)


def test_a_simulation_that_never_ends_fails_the_teardown_after_its_limit(
    visitors: UiVisitors, browsers: FakeBrowsers, fleet: FakeFleetApi
) -> None:
    fleet.simulations += [_simulation("sbone")]  # RUNNING from then on
    visitors.new()
    browsers.open_page(0, _canary("Access"))

    with pytest.raises(ExceptionGroup, match="could not stop the visitors' simulations") as raised:
        visitors.end_simulations()

    assert "the visitor's simulation to be over" in str(raised.value.exceptions[0])


@pytest.mark.parametrize(
    "status", [HTTPStatus.ACCEPTED, HTTPStatus.NO_CONTENT], ids=["stopping", "nothing to stop"]
)
def test_stopping_is_idempotent(
    status: HTTPStatus, visitors: UiVisitors, browsers: FakeBrowsers, fleet: FakeFleetApi
) -> None:
    fleet.stop_status = status
    fleet.simulations += [_simulation("sbone"), _simulation("sbone", "STOPPED")]
    visitor = visitors.new()
    browsers.open_page(0, _canary("Access"))

    visitor.end_simulation()
    visitor.end_simulation()

    assert len(fleet.of("DELETE")) == 1  # the second finds nothing live


def test_a_visitor_whose_page_never_opened_has_nothing_to_stop(
    visitors: UiVisitors, fleet: FakeFleetApi
) -> None:
    visitors.new()

    visitors.end_simulations()

    assert fleet.requests == []


def test_one_visitors_failed_stop_does_not_leave_the_others_running(
    visitors: UiVisitors, browsers: FakeBrowsers, fleet: FakeFleetApi
) -> None:
    visitors.new()
    visitors.new()
    browsers.open_page(0, _canary("One"))
    browsers.open_page(1, _canary("Two"), user_id="visitor-2")
    for kind in ("One", "Two"):
        fleet.by_visitor[_bearer(kind)] = [_simulation("sbone")]
    fleet.stop_status = HTTPStatus.INTERNAL_SERVER_ERROR

    with pytest.raises(ExceptionGroup, match="could not stop the visitors' simulations") as raised:
        visitors.end_simulations()

    assert len(fleet.of("DELETE")) == 2
    assert len(raised.value.exceptions) == 2


def test_the_facade_stops_the_visitors_when_the_test_ends() -> None:
    visitors = Mock(spec=UiVisitors)
    facade = UiSkyhaul(
        actors=Mock(spec=Actors),
        browser=Mock(),
        db=Mock(),
        workspace=Mock(),
        visitors=visitors,
        waiter=Mock(),
        sessions=Mock(),
        missions=Mock(),
        events=Mock(),
        edge=Mock(),
        scripted_chat=Mock(),
    )

    facade.new_visitor()
    facade.close()

    visitors.new.assert_called_once_with()
    visitors.end_simulations.assert_called_once_with()


_JOURNAL = """
from pathlib import Path

JOURNAL = Path(__file__).with_name("journal.txt")

def journal(line):
    with JOURNAL.open("a") as stream:
        stream.write(line + "\\n")
"""

_FAKE_STACK = """
from unittest.mock import MagicMock, Mock

import httpx
import pytest
from tests.conftest import framework_log, redactor, settings, waiter
from tests.e2e.ui.infra.fixtures import skyhaul
from tests.client.client import ApiSessions
from tests.e2e.ui.infra.scope import VisitorBrowser
from tests.e2e.ui.infra.visitor_access import VisitorAccess

from tests.client import transport
from tests.infra_tests.conftest import AnyAnswer
from stack_journal import journal

transport.api_contract = AnyAnswer
TOKEN = "Canary" + "Visitor" + "Tk93nQ"

SIMULATION = {
    "namespace": "sbcanary", "drone_count": 1, "drone_ids": ["sbcanary-d001"],
    "patrols": False, "idle_expires_at": None, "error": None,
}
SHOWN = [dict(SIMULATION, state="RUNNING"), dict(SIMULATION, state="STOPPED")]

def fleet(request):
    if request.method == "DELETE":
        journal("stop " + request.headers["Authorization"].removeprefix("Bearer "))
        return httpx.Response(202, json=dict(SIMULATION, state="STOPPING"))
    return httpx.Response(200, json=SHOWN.pop(0) if len(SHOWN) > 1 else SHOWN[0])

@pytest.fixture(scope="session")
def api_sessions(framework_log, redactor):
    client = httpx.Client(base_url="http://stack.test", transport=httpx.MockTransport(fleet))
    return ApiSessions(client, framework_log, redactor)

class Scope:
    def __init__(self, redactor):
        self.redactor = redactor

    def visitor(self):
        access, context = VisitorAccess(self.redactor, wait_ms=1000), MagicMock()
        access.watch(context)
        answer = MagicMock(url="http://web.test/api/v1/auth/visitor", status=201)
        answer.json.return_value = {
            "access_token": TOKEN, "token_type": "Bearer", "expires_in": 900,
            "csrf_token": "csrf",
            "user": {"id": "v1", "email": "v1@visitor.invalid", "role": "visitor",
                     "is_active": True},
        }
        context.on.call_args.args[1](answer)  # the page opened: the app started the session
        return VisitorBrowser(Mock(), access)

@pytest.fixture
def browser_scope(redactor):
    yield Scope(redactor)
    journal("context closed")

@pytest.fixture
def actors(): return Mock()
@pytest.fixture(scope="session")
def skyhaul_db(): return Mock()
@pytest.fixture(scope="session")
def skyhaul_api(): return Mock()
@pytest.fixture(scope="session")
def edge_probes(): return Mock()
@pytest.fixture
def scripted_chat(): return Mock()
@pytest.fixture
def staff_workspace(): return Mock()
@pytest.fixture
def live_events(): return Mock()
"""

_TEST = """
class TestVisit:
    def test_that_fails_with_a_simulation_running(self, skyhaul):
        skyhaul.new_visitor()
        raise AssertionError("the test failed")
"""


def test_a_failed_test_still_stops_the_simulation_before_its_context_closes(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in REQUIRED:
        monkeypatch.setenv(name, "http://unused.test")
    project.write("stack_journal.py", _JOURNAL)
    project.write("tests/e2e/ui/conftest.py", _FAKE_STACK)
    project.write("tests/e2e/ui/test_visit.py", _TEST)

    result = project.run()

    result.assert_outcomes(failed=1)
    written = (project.root / "journal.txt").read_text().splitlines()
    assert written == ["stop CanaryVisitorTk93nQ", "context closed"]


# --- no simulator handle, no namespace of the framework's ---------------------------------

PUBLIC_SURFACE = {
    "ui",
    "api",
    "user",
    "wait_for_simulation",
    "wait_until_patrolling",
    "wait_until_live",
    "end_simulation",
}


def test_a_visitor_has_a_session_and_waits_and_no_simulator_handle() -> None:
    public = {name for name in dir(Visitor) if not name.startswith("_")}
    arguments = set(inspect.signature(Visitor.__init__).parameters) - {"self"}

    assert public == PUBLIC_SURFACE
    assert arguments == {"browser", "api", "waiter", "timeout"}


def test_the_visitors_api_manages_its_own_simulation_without_a_reset_handle() -> None:
    """What a visitor may do to their own run (its human check and the fault actions of Break
    something included), and no handle on the simulator itself."""
    public = {name for name in dir(SandboxApi) if not name.startswith("_")}

    assert public == {"challenge", "current", "fault", "start", "stop"}


VISITOR_FILES = (
    "tests/infra/visitor.py",
    "tests/e2e/ui/infra/visitor_access.py",
    "tests/client/domains/sandbox.py",
    "tests/e2e/ui/infra/panels/simulation.py",
    "tests/e2e/ui/infra/widgets/new_simulation_dialog.py",
)
CONTROL_MODULES = ("tests.infra.sim", "tests.infra.namespace", "tests.infra.workspace")


def _imports(source: str) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
        elif isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
    return found


@pytest.mark.parametrize("path", VISITOR_FILES)
def test_nothing_of_the_visitors_reaches_the_simulator_control_or_the_namespaces(
    path: str,
) -> None:
    imported = _imports((REPOSITORY / path).read_text())

    assert not {m for m in imported if m.startswith(CONTROL_MODULES)}


SANDBOX_NAME = re.compile(r"^sb[a-z0-9]")


def _strings(path: Path) -> list[tuple[int, str]]:
    found = (node for node in ast.walk(ast.parse(path.read_text())))
    return [
        (node.lineno, node.value)
        for node in found
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    ]


def test_the_framework_and_the_tests_never_write_a_sandbox_namespace() -> None:
    """The manager allocates ``sb`` namespaces. Only text that names one by its prefix is
    searched for; ``fleet_core`` owns the rule that refuses it."""
    folders = ("tests/infra", "tests/e2e/api", "tests/e2e/ui")
    named = [
        f"{path.relative_to(REPOSITORY)}:{line}"
        for path in sorted(p for folder in folders for p in (REPOSITORY / folder).rglob("*.py"))
        for line, text in _strings(path)
        if SANDBOX_NAME.match(text)
    ]

    assert named == []


def test_the_search_for_a_written_sandbox_namespace_finds_one(tmp_path: Path) -> None:
    source = tmp_path / "x.py"
    source.write_text('NAMESPACE = "sbabcdefghij"\nOTHER = "e1w0n1"\n')

    assert [text for _, text in _strings(source) if SANDBOX_NAME.match(text)] == ["sbabcdefghij"]


# --- a visitor's context ------------------------------------------------------------------


def _browser() -> MagicMock:
    """Every ``new_context`` is a new mock, kept in ``contexts``."""
    browser = MagicMock()
    browser.contexts = []

    def new_context(**_: Any) -> MagicMock:
        browser.contexts.append(MagicMock())
        return browser.contexts[-1]  # type: ignore[no-any-return]

    browser.new_context.side_effect = new_context
    return browser


def _factory(browser: MagicMock, redactor: Redactor) -> SessionFactory:
    return SessionFactory(lambda: browser, WEB, Timeouts(), redactor, Path("videos"))


def test_each_visitor_gets_a_new_unrecorded_context_and_no_sign_in(redactor: Redactor) -> None:
    browser = _browser()
    factory = _factory(browser, redactor)

    (first, _), (second, _) = factory.visitor(), factory.visitor()

    assert first.context is not second.context
    assert browser.new_context.call_count == 2
    for call in browser.new_context.call_args_list:
        assert call.kwargs["record_video_dir"] is None
        assert call.kwargs["record_video_size"] is None
    assert (first.recorded, second.recorded) == (False, False)
    # Nothing signed in, so no password, no login and no refresh cookie of the framework's.
    for context in browser.contexts:
        context.request.post.assert_not_called()


def test_the_visitor_tab_types_no_password_and_its_context_closes_with_the_test(
    redactor: Redactor,
) -> None:
    browser = _browser()
    factory = _factory(browser, redactor)
    scope = BrowserScope(RoleSessions(factory), factory, Mock(spec=BrowserArtifacts))

    visitor = scope.visitor()
    with pytest.raises(PasswordInRecordingError):
        visitor.ui.login.sign_in(Credentials("someone@example.com", Secret("not-a-secret")))
    (context,) = browser.contexts
    context.close.assert_not_called()
    scope.close(failed=False)

    context.close.assert_called_once_with()


# --- the secrets of a visitor reach no artifact -------------------------------------------


@pytest.fixture
def report(tmp_path: Path) -> Report:
    return Report(tmp_path)


def test_a_visitors_tokens_and_cookies_reach_no_log_or_artifact(report: Report) -> None:
    access_token, csrf, refresh = _canary("Access"), _canary("Csrf"), _canary("Refresh")
    context = MagicMock()
    VisitorAccess(report.redactor, wait_ms=WAIT_MS).watch(context)
    BrowserSecrets(report.redactor).watch(context)
    answer = _answer(VISIT, access_token)
    answer.frame.page.context.cookies.return_value = [
        {"name": "skyhaul_refresh", "value": refresh},
        {"name": "skyhaul_csrf", "value": csrf},
    ]
    for call in context.on.call_args_list:
        call.args[1](answer)
    tab = FakeTab(recorded=False)

    # The app, then the browser's own report of a failed request, mention every one of them.
    recording = report.browser_artifacts.record(tab.session, "visitor")
    recording.page_opened(tab.page)
    listeners = {call.args[0]: call.args[1] for call in tab.page.on.call_args_list}
    for secret in (access_token, csrf, refresh):
        listeners["console"](MagicMock(type="error", text=f"the app printed {secret}"))
    listeners["pageerror"](MagicMock(name="Error", message=f"Bearer {access_token}"))
    report.browser_artifacts.finish(keep=True)

    kept = (report.folder / "browser-log.txt").read_text()
    assert report.files() == ["browser-log.txt"]  # no trace, video or screenshot of a visitor
    assert kept.count(PLACEHOLDER) >= 4
    for secret in (access_token, csrf, refresh):
        assert secret not in kept
        assert not any(secret.encode() in data for data in report.attached.values())
    tab.session.context.tracing.start.assert_not_called()


def _unreadable(path: str) -> MagicMock:
    answer = _answer(path, "never-read")
    answer.json.side_effect = PlaywrightError("the tab closed")
    return answer


def test_the_token_waits_for_an_answer_the_browser_got_before_its_handler_ran(
    redactor: Redactor,
) -> None:
    """The page shows the app before Playwright has run the response handler: it runs only
    during a Playwright call. ``bearer()`` makes that call, so the queued answer is handled."""
    context = MagicMock()
    access = VisitorAccess(redactor, wait_ms=WAIT_MS)
    access.watch(context)
    handler = context.on.call_args.args[1]
    token = _canary("Access")
    context.wait_for_event.side_effect = lambda *_a, **_k: handler(_answer(VISIT, token))

    bearer = access.bearer()

    assert bearer.reveal() == token
    assert context.wait_for_event.call_args.kwargs["timeout"] == WAIT_MS


def test_an_answer_that_issues_credentials_and_cannot_be_read_marks_the_capture_as_failed(
    redactor: Redactor,
) -> None:
    context = MagicMock()
    access = VisitorAccess(redactor, wait_ms=WAIT_MS)
    access.watch(context)
    assert access.capture_failed is False

    context.on.call_args.args[1](_unreadable(VISIT))

    assert access.capture_failed is True


def test_the_cookies_of_the_context_are_registered_whatever_happens_to_the_answer(
    redactor: Redactor,
) -> None:
    refresh = _canary("Refresh")
    context = MagicMock()
    context.cookies.return_value = [{"name": "skyhaul_refresh", "value": refresh}]
    access = VisitorAccess(redactor, wait_ms=WAIT_MS)
    access.watch(context)
    answer = _unreadable(VISIT)
    answer.frame.page.context.cookies.side_effect = PlaywrightError("the frame is gone")

    context.on.call_args.args[1](answer)

    assert refresh not in redactor.redact(f"the page reported {refresh}")


def test_a_context_whose_cookies_cannot_be_read_marks_the_capture_as_failed(
    redactor: Redactor,
) -> None:
    context = MagicMock()
    context.cookies.side_effect = PlaywrightError("the context closed")
    access = VisitorAccess(redactor, wait_ms=WAIT_MS)
    access.watch(context)

    context.on.call_args.args[1](_answer(VISIT, _canary("Access")))

    assert access.capture_failed is True


def test_a_browser_log_with_a_possible_unregistered_credential_is_withheld_whole(
    report: Report,
) -> None:
    refresh = _canary("Refresh")
    tab = FakeTab(recorded=False)
    recording = report.browser_artifacts.record(tab.session, "visitor")
    recording.page_opened(tab.page)
    listeners = {call.args[0]: call.args[1] for call in tab.page.on.call_args_list}
    # A bare value that no one registered: literal redaction cannot know it.
    listeners["console"](MagicMock(type="error", text=f"the app printed {refresh}"))

    report.browser_artifacts.finish(keep=True, withheld=VISITOR_LOG_WITHHELD)

    kept = " ".join(path.read_text() for path in report.folder.glob("*.txt"))
    assert report.files() == ["browser-log-withheld.txt"]
    assert VISITOR_LOG_WITHHELD in kept
    assert refresh not in kept
    assert not any(refresh.encode() in data for data in report.attached.values())


@pytest.mark.parametrize("failed_capture", [True, False], ids=["unread", "read"])
def test_the_scope_withholds_the_browser_log_exactly_when_a_visitors_capture_failed(
    failed_capture: bool, redactor: Redactor
) -> None:
    factory = _factory(_browser(), redactor)
    artifacts = Mock(spec=BrowserArtifacts)
    scope = BrowserScope(RoleSessions(factory), factory, artifacts)
    scope.visitor().access.capture_failed = failed_capture

    scope.close(failed=True)

    artifacts.finish.assert_called_once_with(
        keep=True, withheld=VISITOR_LOG_WITHHELD if failed_capture else None
    )
