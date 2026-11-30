"""One ``SkyhaulApi`` per signed-in actor, and the sign-in that creates it."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Final

import httpx

from tests.infra.api.domains.auth import AuthApi
from tests.infra.api.domains.commands import CommandsApi
from tests.infra.api.domains.drones import DronesApi
from tests.infra.api.domains.health import HealthApi
from tests.infra.api.domains.users import UsersApi
from tests.infra.api.models import User
from tests.infra.api.transport import HttpTransport
from tests.infra.evidence.framework_log import FrameworkLog
from tests.infra.evidence.redaction import Redactor, Secret

RENEW_BEFORE_EXPIRY_S: Final = 60
"""Access tokens live 15 minutes, so a long run signs in again shortly before the end."""


@dataclass(frozen=True)
class Credentials:
    email: str
    password: Secret = field(repr=False)


class SessionToken:
    """Signs in once, and again only when the token is about to expire."""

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
        result = self._auth.login(self._credentials.email, self._credentials.password)
        self._token = self._redactor.secret(result.access_token.get_secret_value())
        self._renew_at = asked_at + result.expires_in - RENEW_BEFORE_EXPIRY_S
        return result.user

    def bearer(self) -> Secret:
        if self._token is None or self._clock() >= self._renew_at:
            self.sign_in()
        assert self._token is not None
        return self._token


class SkyhaulApi:
    """The fleet API as one actor. Domains are added as tests need them."""

    def __init__(self, transport: HttpTransport, user: User) -> None:
        self.user = user
        self.users = UsersApi(transport)
        self.drones = DronesApi(transport)
        self.commands = CommandsApi(transport)


class ApiSessions:
    """Builds API clients over one shared connection pool."""

    def __init__(self, client: httpx.Client, log: FrameworkLog, redactor: Redactor) -> None:
        self._client = client
        self._log = log
        self._redactor = redactor

    def health(self) -> HealthApi:
        return HealthApi(HttpTransport(self._client, self._log))

    def sign_in(self, credentials: Credentials) -> SkyhaulApi:
        auth = AuthApi(HttpTransport(self._client, self._log))
        token = SessionToken(auth, credentials, self._redactor)
        user = token.sign_in()  # now, so wrong credentials fail here
        return SkyhaulApi(HttpTransport(self._client, self._log, token=token), user)
