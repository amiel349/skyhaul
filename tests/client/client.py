"""One ``SkyhaulApi`` per signed-in user, and the sign-in that creates the account."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from typing import Final
from urllib.parse import urlencode

import httpx

from tests.client.domains.alerts import AlertsApi
from tests.client.domains.audit import AuditApi
from tests.client.domains.auth import AuthApi
from tests.client.domains.commands import CommandsApi
from tests.client.domains.copilot import CopilotApi
from tests.client.domains.drones import DronesApi
from tests.client.domains.feedback import FeedbackApi
from tests.client.domains.health import HealthApi
from tests.client.domains.logs import LogsApi
from tests.client.domains.missions import MissionsApi
from tests.client.domains.sandbox import SandboxApi
from tests.client.domains.users import UsersApi
from tests.client.framework_log import FrameworkLog
from tests.client.models import User
from tests.client.redaction import Redactor, Secret
from tests.client.route import Route
from tests.client.session_probe import SessionProbe
from tests.client.transport import HttpTransport, ProbeAnswer, StaticToken, TokenSource

RENEW_BEFORE_EXPIRY_S: Final = 60
"""Access tokens live 15 minutes, so a long run signs in again shortly before the end."""


@dataclass(frozen=True)
class Credentials:
    email: str
    password: Secret = field(repr=False)


class SessionToken:
    """Signs in once, and again only when the token is about to expire. The transport asks
    for the token on every request, so a client that lives longer than a token keeps working.

    It signs in again rather than refreshing: a refresh cookie is single use, and the
    transport keeps no cookies.
    """

    def __init__(
        self,
        auth: AuthApi,
        credentials: Credentials,
        redactor: Redactor,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._auth = auth
        self._credentials = credentials
        self._redactor = redactor
        self._clock = clock
        self._token: Secret | None = None
        self._renew_at = 0.0

    def sign_in(self) -> User:
        asked_at = self._clock()
        result = self._auth.login(self._credentials.email, self._credentials.password).data
        self._token = self._redactor.secret(result.access_token.get_secret_value())
        self._renew_at = asked_at + result.expires_in - RENEW_BEFORE_EXPIRY_S
        return result.user

    def bearer(self) -> Secret:
        if self._token is None or self._clock() >= self._renew_at:
            self.sign_in()
        assert self._token is not None
        return self._token


class SkyhaulApi:
    """The Fleet and Copilot APIs with one user's token."""

    def __init__(self, transport: HttpTransport, *, copilot: HttpTransport | None = None) -> None:
        self._transport = transport
        self.auth = AuthApi(transport)
        self.audit = AuditApi(transport)
        self.alerts = AlertsApi(transport)
        self.users = UsersApi(transport)
        self.drones = DronesApi(transport)
        self.commands = CommandsApi(transport)
        self.copilot = CopilotApi(copilot or transport)
        self.missions = MissionsApi(transport)
        self.sandbox = SandboxApi(transport)
        self.feedback = FeedbackApi(transport)
        self.logs = LogsApi(transport)

    def call(
        self,
        route: Route,
        *,
        body: Mapping[str, object] | None = None,
        raw: bytes | None = None,
        content_type: str = "application/json",
        secret_headers: Mapping[str, Secret] | None = None,
        watch: Collection[str] = (),
        query: Mapping[str, str | int] | None = None,
        **params: str,
    ) -> ProbeAnswer:
        """One request to any route as this user, whatever the answer (never raises for a
        status): what the permission matrix asks of every route. Path parameters are keywords.
        ``raw`` is a body sent as it is, with ``content_type``, for a test of what the API
        does with a body it cannot read; ``body`` is JSON. ``secret_headers`` are sent wrapped
        until the moment of sending (an edge's secret). ``watch`` are strings the answer is
        searched for (``mentioned``): what another user owns, which must never show. ``query``
        goes after the path (a list's filter and page)."""
        if body is not None and raw is not None:
            raise ValueError("give body or raw, not both")
        content = raw if body is None else json.dumps(body).encode()
        target = route.target(**params)
        if query:
            target += "?" + urlencode(query)
        return self._transport.probe(
            route.method,
            target,
            content=content,
            content_type=content_type,
            secret_headers=secret_headers,
            watch=watch,
        )


@dataclass(frozen=True)
class Account:
    """One signed-in user, for as long as the worker or the test that made it keeps it. A test
    acts through an ``Actor``, which adds a browser to this."""

    user: User
    api: SkyhaulApi = field(repr=False)
    credentials: Credentials = field(repr=False)
    """What the login form needs. The password stays a ``Secret``."""
    token: TokenSource = field(repr=False)
    """The session's access token, for what is not the REST API (the live events)."""


@dataclass(frozen=True)
class VisitorSession:
    """An API-only passwordless visit with its own token."""

    user: User
    api: SkyhaulApi = field(repr=False)
    token: TokenSource = field(repr=False)
    """The visit's access token, for what is not the REST API (the live events)."""


class ApiSessions:
    """Builds API clients over the shared connection pools for Fleet and Copilot."""

    def __init__(
        self,
        client: httpx.Client,
        log: FrameworkLog,
        redactor: Redactor,
        clock: Callable[[], float] = time.monotonic,
        *,
        copilot_origin: httpx.Client | None = None,
    ) -> None:
        self._client = client
        self._copilot_origin = copilot_origin or client
        self._log = log
        self._redactor = redactor
        self._clock = clock

    def anonymous(self) -> SkyhaulApi:
        """A client with no session, for what is asked before signing in."""
        return SkyhaulApi(HttpTransport(self._client, self._log))

    def session_probe(self) -> SessionProbe:
        return SessionProbe(AuthApi(HttpTransport(self._client, self._log)), self._redactor)

    def health(self) -> HealthApi:
        return HealthApi(HttpTransport(self._client, self._log))

    def acting_with(self, token: TokenSource) -> SkyhaulApi:
        """A client that uses a session somebody else holds, such as a browser's. It never
        signs in, so it cannot start a second session or touch the first one's cookie."""
        return SkyhaulApi(
            HttpTransport(self._client, self._log, token=token),
            copilot=HttpTransport(self._copilot_origin, self._log, token=token),
        )

    def new_visitor(self) -> VisitorSession:
        auth = AuthApi(HttpTransport(self._client, self._log))
        session = auth.start_visitor().data
        token = StaticToken(self._redactor.secret(session.access_token.get_secret_value()))
        return VisitorSession(session.user, self.acting_with(token), token)

    def sign_in(self, credentials: Credentials) -> Account:
        """A new session with a token of its own."""
        auth = AuthApi(HttpTransport(self._client, self._log))
        token = SessionToken(auth, credentials, self._redactor, self._clock)
        user = token.sign_in()  # now, so wrong credentials fail here
        api = self.acting_with(token)
        return Account(user, api, credentials, token)
