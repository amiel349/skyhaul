"""What a visitor's browser was given, as the app received it, for the visitor's API client.

The app starts the visitor session by itself (``POST /auth/visitor``) and keeps its access token
in the page's memory. The framework never signs in a second time, never copies the refresh
cookie (it is single use: presenting it twice revokes the session, ADR 0018) and has no
password to type. It listens to the answers the context receives and hands the newest access
token to the API client, so both act as one and the same session.
"""

from __future__ import annotations

from contextlib import suppress
from http import HTTPStatus
from typing import Final

from playwright.sync_api import BrowserContext, Response
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from tests.client.models import SessionResult, User
from tests.client.redaction import Redactor, Secret
from tests.client.routes import REFRESH_SESSION, START_VISITOR_SESSION

ISSUING_PATHS: Final = (START_VISITOR_SESSION.target(), REFRESH_SESSION.target())
"""The only answers with an access token and the user: the session's start, and every page
load after it."""


class VisitorNotEnteredError(Exception):
    """The visitor's page was not opened yet, so the app has not started its session."""


class VisitorAccess:
    """Implements ``TokenSource``: the API client asks it for the bearer on every request."""

    def __init__(self, redactor: Redactor, *, wait_ms: float) -> None:
        """``wait_ms``: how long ``bearer()`` and ``user`` wait for the session's answer
        (``Timeouts.event``)."""
        self._redactor = redactor
        self._wait_ms = wait_ms
        self._token: Secret | None = None
        self._user: User | None = None
        self._context: BrowserContext | None = None
        self.capture_failed = False
        """Set when an answer that issues credentials could not be read in full. What the
        browser reported may then hold a credential nobody registered: its log is withheld."""

    def watch(self, context: BrowserContext) -> None:
        self._context = context
        context.on("response", self._received)

    @property
    def entered(self) -> bool:
        """Whether the app has started the session."""
        return self._token is not None

    @property
    def user(self) -> User:
        self._wait_entered()
        assert self._user is not None
        return self._user

    def bearer(self) -> Secret:
        self._wait_entered()
        assert self._token is not None
        return self._token

    def _wait_entered(self) -> None:
        """The page can show the app before this handler has heard ``/auth/visitor``:
        Playwright runs a handler only during a Playwright call. Waiting for the answer is such
        a call, so an answer already queued is handled here."""
        if self._token is None and self._context is not None and not self.capture_failed:
            with suppress(PlaywrightTimeoutError):
                self._context.wait_for_event(
                    "response", predicate=_issues_credentials, timeout=self._wait_ms
                )
        if self._token is None or self._user is None:
            raise VisitorNotEnteredError(
                "open the visitor's page first: the app starts the session"
            )

    def _received(self, response: Response) -> None:
        if not _issues_credentials(response):
            return
        # The cookies of the context first, whatever happens to the answer: they do not depend
        # on the tab or on the frame the answer came from.
        self._register_cookies()
        # A tab may close while this reads: the next answer brings a newer token anyway.
        try:
            body = SessionResult.model_validate(response.json())
        except (PlaywrightError, ValueError):
            self.capture_failed = True
            return
        # Registered before anything else can see it. Never logged by this class.
        self._token = self._redactor.secret(body.access_token.get_secret_value())
        self._user = body.user

    def _register_cookies(self) -> None:
        if self._context is None:
            return
        try:
            self._redactor.register(*(c.get("value", "") for c in self._context.cookies()))
        except PlaywrightError:
            self.capture_failed = True


def _issues_credentials(response: Response) -> bool:
    return response.status in (HTTPStatus.OK, HTTPStatus.CREATED) and any(
        response.url.endswith(path) for path in ISSUING_PATHS
    )
