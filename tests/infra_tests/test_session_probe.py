"""Keeping a browser's session and asking the server about it, against fakes. Only a refused
session may read as refused, and the kept values never show."""

from __future__ import annotations

from http import HTTPStatus
from unittest.mock import Mock

import httpx
import pytest

from tests.client.client import ApiSessions
from tests.client.domains.auth import KeptSession, MissingSessionCookieError
from tests.client.framework_log import FrameworkLog
from tests.client.redaction import PLACEHOLDER, Redactor, Secret
from tests.e2e.ui.infra.session_secrets import BrowserSecrets, NoSessionError


def _canary(kind: str) -> str:
    return "".join(["Canary", kind, "Zq81vK"])


def _kept() -> KeptSession:
    return KeptSession(Secret(_canary("Refresh")), Secret(_canary("Csrf")))


def _sessions(answer: httpx.Response, log: FrameworkLog, redactor: Redactor) -> ApiSessions:
    client = httpx.Client(
        base_url="http://stack.test", transport=httpx.MockTransport(lambda _: answer)
    )
    return ApiSessions(client, log, redactor)


def test_the_probe_sends_the_kept_cookie_and_header_and_registers_the_new_tokens() -> None:
    redactor = Redactor()
    log = FrameworkLog(redactor)
    seen: list[httpx.Request] = []

    def server(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _login_answer(cookies=[])

    with httpx.Client(base_url="http://stack.test", transport=httpx.MockTransport(server)) as c:
        answer = ApiSessions(c, log, redactor).session_probe().refresh(_kept())

    (request,) = seen
    assert request.url.path == "/api/v1/auth/refresh"
    assert request.headers["Cookie"] == f"skyhaul_refresh={_canary('Refresh')}"
    assert request.headers["X-CSRF-Token"] == _canary("Csrf")
    assert answer.accepted
    assert _canary("Access") not in redactor.redact(f"x {_canary('Access')}")
    assert "Canary" not in log.text() + repr(_kept())


def test_a_refused_session_is_an_answer_with_the_id_of_the_refusal() -> None:
    redactor = Redactor()
    refusal = httpx.Response(
        HTTPStatus.UNAUTHORIZED,
        json={"error": "session_invalid", "detail": "Ended."},
        headers={"X-Request-ID": "r-1"},
    )

    answer = _sessions(refusal, FrameworkLog(redactor), redactor).session_probe().refresh(_kept())

    assert not answer.accepted
    assert answer.refusal_id == "r-1"


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (HTTPStatus.UNAUTHORIZED, "unauthorized"),
        (HTTPStatus.FORBIDDEN, "csrf_failed"),
        (HTTPStatus.CONFLICT, "refresh_superseded"),
        (HTTPStatus.TOO_MANY_REQUESTS, "x"),
    ],
)
def test_any_other_refusal_says_nothing_about_the_session_and_raises(
    status: int, code: str
) -> None:
    redactor = Redactor()
    refusal = httpx.Response(status, json={"error": code, "detail": "No."})
    probe = _sessions(refusal, FrameworkLog(redactor), redactor).session_probe()

    with pytest.raises(AssertionError):
        probe.refresh(_kept())


def _context(**cookies: str) -> Mock:
    context = Mock()
    context.cookies.return_value = [{"name": n, "value": v} for n, v in cookies.items()]
    return context


def test_a_kept_session_is_registered_with_the_redactor_at_once() -> None:
    redactor = Redactor()
    context = _context(skyhaul_refresh=_canary("Refresh"), skyhaul_csrf=_canary("Csrf"))

    kept = BrowserSecrets(redactor).keep(context)

    assert redactor.redact(f"{_canary('Refresh')} {_canary('Csrf')}") == (
        f"{PLACEHOLDER} {PLACEHOLDER}"
    )
    assert kept.refresh_token.reveal() == _canary("Refresh")
    assert "Canary" not in repr(kept)


def test_a_browser_without_a_session_has_nothing_to_keep() -> None:
    with pytest.raises(NoSessionError):
        BrowserSecrets(Redactor()).keep(_context(skyhaul_csrf=_canary("Csrf")))


def _login_answer(*, cookies: list[str]) -> httpx.Response:
    user = {"id": "u1", "email": "a@example.com", "role": "dispatcher", "is_active": True}
    body = {
        "access_token": _canary("Access"),
        "token_type": "Bearer",
        "expires_in": 900,
        "user": user,
        "csrf_token": _canary("Next"),
    }
    return httpx.Response(HTTPStatus.OK, json=body, headers=[("set-cookie", c) for c in cookies])


def test_a_started_session_keeps_the_two_cookies_and_registers_them() -> None:
    redactor = Redactor()
    log = FrameworkLog(redactor)
    cookies = [
        f"skyhaul_refresh={_canary('Refresh')}; HttpOnly; Path=/api/v1/auth; Secure",
        f"skyhaul_csrf={_canary('Csrf')}; Path=/; SameSite=Strict; Secure",
    ]
    probe = _sessions(_login_answer(cookies=cookies), log, redactor).session_probe()

    kept = probe.start("a@example.com", Secret("pw-" + _canary("Login")))

    assert kept.refresh_token.reveal() == _canary("Refresh")
    assert kept.csrf_token.reveal() == _canary("Csrf")
    assert "Canary" not in redactor.redact(f"x {_canary('Refresh')} {_canary('Csrf')}")
    assert "Canary" not in log.text() + repr(kept)


@pytest.mark.parametrize("missing", ["skyhaul_refresh", "skyhaul_csrf"])
def test_a_sign_in_that_sets_only_one_cookie_is_an_error(missing: str) -> None:
    redactor = Redactor()
    both = {"skyhaul_refresh": _canary("Refresh"), "skyhaul_csrf": _canary("Csrf")}
    cookies = [f"{name}={value}; Path=/" for name, value in both.items() if name != missing]
    probe = _sessions(_login_answer(cookies=cookies), FrameworkLog(redactor), redactor)

    with pytest.raises(MissingSessionCookieError):
        probe.session_probe().start("a@example.com", Secret("pw-" + _canary("Login")))


def test_ending_a_session_presents_its_cookie_and_header_to_the_logout_route() -> None:
    redactor = Redactor()
    seen: list[httpx.Request] = []

    def server(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(HTTPStatus.NO_CONTENT)

    with httpx.Client(base_url="http://stack.test", transport=httpx.MockTransport(server)) as c:
        ApiSessions(c, FrameworkLog(redactor), redactor).session_probe().end(_kept())

    (request,) = seen
    assert (request.method, request.url.path) == ("POST", "/api/v1/auth/logout")
    assert request.headers["Cookie"] == f"skyhaul_refresh={_canary('Refresh')}"
    assert request.headers["X-CSRF-Token"] == _canary("Csrf")
