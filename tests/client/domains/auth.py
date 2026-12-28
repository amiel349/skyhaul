from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final

from tests.client.base import ApiBase
from tests.client.models import SessionResult
from tests.client.redaction import Secret
from tests.client.response import ApiResponse, NoContent
from tests.client.routes import LOGIN, LOGOUT, REFRESH_SESSION, START_VISITOR_SESSION

REFRESH_COOKIE: Final = "skyhaul_refresh"
CSRF_COOKIE: Final = "skyhaul_csrf"


@dataclass(frozen=True)
class KeptSession:
    """What a browser holds of a session: the values of its two cookies. The client keeps no
    cookies, so a test gives them to each call that needs them."""

    refresh_token: Secret = field(repr=False)
    csrf_token: Secret = field(repr=False)


class MissingSessionCookieError(Exception):
    """The sign-in answered without one of the session cookies."""


class AuthApi(ApiBase):
    def login(
        self, email: str, password: Secret, earlier: KeptSession | None = None
    ) -> ApiResponse[SessionResult]:
        """``earlier`` is a session the browser still holds, which the server ends first."""
        headers = None if earlier is None else _session_headers(earlier)
        body = {"email": email, "password": password}
        return self._call(LOGIN, SessionResult, body=body, secret_headers=headers)

    def start_visitor(self, earlier: KeptSession | None = None) -> ApiResponse[SessionResult]:
        """``earlier`` is a session the browser still holds, which the server ends first."""
        headers = None if earlier is None else _session_headers(earlier)
        return self._call(START_VISITOR_SESSION, SessionResult, body={}, secret_headers=headers)

    def refresh(self, session: KeptSession) -> ApiResponse[SessionResult]:
        """A new access token and new cookies. The old refresh token is spent."""
        headers = _session_headers(session)
        return self._call(REFRESH_SESSION, SessionResult, secret_headers=headers)

    def logout(self, session: KeptSession) -> ApiResponse[NoContent]:
        """204, also for a session the server has already forgotten."""
        return self._call(LOGOUT, NoContent, secret_headers=_session_headers(session))


def kept_session(response: ApiResponse[SessionResult]) -> KeptSession:
    """The session the response started, as a browser would keep it."""
    cookies = response.cookies
    if REFRESH_COOKIE not in cookies or CSRF_COOKIE not in cookies:
        raise MissingSessionCookieError(f"not both session cookies were set: {response}")
    return KeptSession(cookies[REFRESH_COOKIE].value, cookies[CSRF_COOKIE].value)


def _session_headers(session: KeptSession) -> Mapping[str, Secret]:
    """The refresh cookie, and the CSRF token in its header. An empty value is left out, as by
    a browser that does not have it."""
    headers: dict[str, Secret] = {}
    if session.refresh_token.reveal():
        headers["Cookie"] = Secret(f"{REFRESH_COOKIE}={session.refresh_token.reveal()}")
    if session.csrf_token.reveal():
        headers["X-CSRF-Token"] = session.csrf_token
    return headers
