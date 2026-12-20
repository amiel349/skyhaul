import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final

from tests.client.base import ApiBase
from tests.client.models import LoginResult, RefreshResult, SessionResult
from tests.client.redaction import Secret
from tests.client.routes import LOGIN, LOGOUT, REFRESH_SESSION, START_VISITOR_SESSION
from tests.client.transport import CookieAnswer

REFRESH_COOKIE: Final = "skyhaul_refresh"
CSRF_COOKIE: Final = "skyhaul_csrf"


@dataclass(frozen=True)
class KeptSession:
    """A session's refresh credentials: the two cookies the server set, copied from a browser
    (``ActorUi.keep_session``) or taken from a sign-in (``AuthApi.login_keeping_session``)."""

    refresh_token: Secret = field(repr=False)
    csrf_token: Secret = field(repr=False)


@dataclass(frozen=True)
class CookieSession:
    """A sign-in or refresh answer with the session it set: the user's access token in
    ``result``, the refresh credentials in ``kept``, and the attributes of each cookie."""

    result: SessionResult
    kept: KeptSession
    attributes: Mapping[str, frozenset[str]]
    fields: frozenset[str]
    """The top-level fields of the answer's body."""
    body: Secret = field(repr=False)
    """The whole body as JSON text, for a test that checks what it must never hold."""


class MissingSessionCookieError(Exception):
    """The sign-in answered without one of the session cookies."""


class AuthApi(ApiBase):
    def login(self, email: str, password: Secret) -> LoginResult:
        body = {"email": email, "password": password}
        return LoginResult.model_validate(self._post(LOGIN, body, expect=200))

    def login_keeping_session(self, email: str, password: Secret) -> KeptSession:
        """Sign in as the login form does, and keep the two cookies the server sets: what a
        browser would hold. The access token of the answer is not kept."""
        done = self._transport.request_keeping_cookies(
            LOGIN.method,
            LOGIN.target(),
            expect=200,
            body={"email": email, "password": password},
            cookie_names=(REFRESH_COOKIE, CSRF_COOKIE),
        )
        return _kept(done)

    def sign_in_with_cookies(self, email: str, password: Secret) -> CookieSession:
        """Sign in as the login form does, and keep the answer and what it set: the two
        cookies and their attributes."""
        done = self._transport.request_keeping_cookies(
            LOGIN.method,
            LOGIN.target(),
            expect=200,
            body={"email": email, "password": password},
            cookie_names=(REFRESH_COOKIE, CSRF_COOKIE),
        )
        return _session(SessionResult.model_validate(done.answer), done)

    def start_visitor(self) -> LoginResult:
        return LoginResult.model_validate(self._post(START_VISITOR_SESSION, {}, expect=201))

    def start_visitor_with_cookies(self, earlier: KeptSession | None = None) -> CookieSession:
        """Start a visit as the app does, and keep the answer and what it set. ``earlier`` is
        a session the browser still holds, which the server ends first."""
        done = self._transport.request_keeping_cookies(
            START_VISITOR_SESSION.method,
            START_VISITOR_SESSION.target(),
            expect=201,
            body={},
            secret_headers=None if earlier is None else _session_headers(earlier),
            cookie_names=(REFRESH_COOKIE, CSRF_COOKIE),
        )
        return _session(SessionResult.model_validate(done.answer), done)

    def refresh_keeping_session(self, kept: KeptSession) -> CookieSession:
        """``refresh``, and keep the session it rotates to: the new cookies and the answer."""
        done = self._transport.request_keeping_cookies(
            REFRESH_SESSION.method,
            REFRESH_SESSION.target(),
            expect=200,
            secret_headers=_session_headers(kept),
            cookie_names=(REFRESH_COOKIE, CSRF_COOKIE),
        )
        return _session(SessionResult.model_validate(done.answer), done)

    def refresh(self, kept: KeptSession) -> RefreshResult:
        """As the browser asks: the refresh cookie, and the CSRF token in its header. It
        spends the refresh token."""
        target = REFRESH_SESSION.target()
        answer = self._transport.request(
            REFRESH_SESSION.method,
            target,
            expect=200,
            secret_headers=_session_headers(kept),
        )
        return RefreshResult.model_validate(answer)

    def logout(self, kept: KeptSession) -> frozenset[str]:
        """As the browser's sign-out asks: the server ends the session the cookie belongs to
        (204, also for one it has already forgotten). Returns the names of the cookies the
        answer cleared."""
        done = self._transport.request_keeping_cookies(
            LOGOUT.method,
            LOGOUT.target(),
            expect=204,
            secret_headers=_session_headers(kept),
            cookie_names=(),
        )
        return done.cleared


def _kept(done: CookieAnswer) -> KeptSession:
    cookies = done.cookies
    if REFRESH_COOKIE not in cookies or CSRF_COOKIE not in cookies:
        raise MissingSessionCookieError("the answer did not set both session cookies")
    return KeptSession(cookies[REFRESH_COOKIE], cookies[CSRF_COOKIE])


def _session(result: SessionResult, done: CookieAnswer) -> CookieSession:
    answer = done.answer if isinstance(done.answer, dict) else {}
    return CookieSession(
        result, _kept(done), done.attributes, frozenset(answer), Secret(json.dumps(answer))
    )


def _session_headers(kept: KeptSession) -> Mapping[str, Secret]:
    """The refresh cookie, and the CSRF token in its header; an empty secret is left out, as a
    browser without that cookie or header would send it."""
    headers: dict[str, Secret] = {}
    if kept.refresh_token.reveal():
        headers["Cookie"] = Secret(f"{REFRESH_COOKIE}={kept.refresh_token.reveal()}")
    if kept.csrf_token.reveal():
        headers["X-CSRF-Token"] = kept.csrf_token
    return headers
