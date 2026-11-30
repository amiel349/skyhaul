"""Keeping a browser's session and asking the server about it, against fakes. Only a refused
session may read as refused, and the kept values never show."""

from __future__ import annotations

from unittest.mock import Mock

import httpx
import pytest

from tests.infra.api.client import ApiSessions
from tests.infra.api.session_probe import KeptSession
from tests.infra.api.transport import ApiError
from tests.infra.artifacts.framework_log import FrameworkLog
from tests.infra.artifacts.redaction import PLACEHOLDER, Redactor, Secret
from tests.infra.ui.session_secrets import BrowserSecrets, NoSessionError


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
        body = {"access_token": _canary("Access"), "csrf_token": _canary("Next")}
        return httpx.Response(200, json=body)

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
    refusal = httpx.Response(401, json={"error": "session_invalid", "detail": "Ended."})

    answer = _sessions(refusal, FrameworkLog(redactor), redactor).session_probe().refresh(_kept())

    assert not answer.accepted
    assert answer.refusal_id


@pytest.mark.parametrize(
    ("status", "code"),
    [(401, "unauthorized"), (403, "csrf_failed"), (409, "refresh_superseded"), (429, "x")],
)
def test_any_other_refusal_says_nothing_about_the_session_and_raises(
    status: int, code: str
) -> None:
    redactor = Redactor()
    refusal = httpx.Response(status, json={"error": code, "detail": "No."})
    probe = _sessions(refusal, FrameworkLog(redactor), redactor).session_probe()

    with pytest.raises(ApiError):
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
