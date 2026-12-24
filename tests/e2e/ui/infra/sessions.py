"""Browser sessions: a context, how it signs in, and how long it lives.

- One signed-in context per shared role per worker, made when first needed. It signs in
  through its own request client against the web origin, so the session cookies land in its
  own cookie jar. Storage state is never saved, copied or shared: the refresh cookie is single
  use, and the API revokes the whole session when one is presented twice (ADR 0018).
- Every page load spends that cookie and gets the next one. A tab is therefore closed only
  after its auth requests are answered, or the context could keep the spent cookie.
- A shared context is never signed out. After a failed test it is replaced, so a session that
  a failure left broken cannot fail the tests that follow.
- An access token lives 15 minutes and is held in the page's memory. A new page gets a new
  one from the cookie, which lives 7 days, so a context outlives its tokens."""

from __future__ import annotations

import os
from collections.abc import Callable
from http import HTTPStatus
from pathlib import Path
from typing import Final

from playwright.sync_api import Browser, BrowserContext, Page, Request, ViewportSize
from playwright.sync_api import Error as PlaywrightError

from tests.client.client import Credentials
from tests.client.domains.auth import KeptSession
from tests.client.models import StaffRole
from tests.client.redaction import Redactor
from tests.client.routes import LOGIN, REFRESH_SESSION, START_VISITOR_SESSION
from tests.e2e.ui.infra.network import stay_on_origin
from tests.e2e.ui.infra.session_secrets import BrowserSecrets, PasswordSentinel
from tests.e2e.ui.infra.visitor_access import VisitorAccess
from tests.infra.timeouts import Timeouts

LOGIN_PATH: Final = LOGIN.target()
AUTH_PATH: Final = (
    os.path.commonpath([LOGIN.target(), REFRESH_SESSION.target(), START_VISITOR_SESSION.target()])
    + "/"
)
assert AUTH_PATH.endswith("/auth/"), AUTH_PATH
VIEWPORT: Final[ViewportSize] = {"width": 1440, "height": 900}
"""Wide enough for the three-column desktop layout."""
VIDEO_SIZE: Final[ViewportSize] = {"width": 960, "height": 600}

FRESH_STORAGE_SCRIPT: Final = """
(() => {
  try {
    const opened = "skyhaul-e2e-tab-opened";
    if (!sessionStorage.getItem(opened)) {
      localStorage.clear();
      sessionStorage.clear();
      sessionStorage.setItem(opened, "1");
    }
  } catch {
    // A frame without storage has nothing to reset.
  }
})();
"""
"""Runs before the app in every document of a tab. ``sessionStorage`` belongs to the tab, so
the first load of a new tab empties the origin's storage (a toggle of an earlier test is
gone) and a reload within the test keeps it. Cookies, and so the session, are untouched."""


class SignInError(Exception):
    """The browser's sign-in was refused. Names the status only."""


class AuthRequests:
    """The auth requests of one tab that are still waiting for an answer."""

    def __init__(self, page: Page, timeout_ms: float) -> None:
        self._page = page
        self._timeout_ms = timeout_ms
        self._pending: set[Request] = set()
        page.on("request", self._started)
        page.on("requestfinished", self._ended)
        page.on("requestfailed", self._ended)

    @property
    def pending(self) -> bool:
        return bool(self._pending)

    def _started(self, request: Request) -> None:
        if AUTH_PATH in request.url:
            self._pending.add(request)

    def _ended(self, request: Request) -> None:
        self._pending.discard(request)

    def settle(self) -> None:
        """Wait until none is left, so closing the tab cannot lose a rotated cookie."""
        if self._pending and not self._page.is_closed():
            # The listener above runs first, so the set is current when this looks at it.
            self._page.wait_for_event(
                "requestfinished",
                predicate=lambda _: not self._pending,
                timeout=self._timeout_ms,
            )


class Tab:
    """One page of a session."""

    def __init__(self, page: Page, auth: AuthRequests) -> None:
        self.page = page
        self._auth = auth

    def settle(self) -> None:
        """Wait until no auth request of this tab is waiting for an answer."""
        self._auth.settle()

    def close(self) -> None:
        try:
            self._auth.settle()
        finally:
            self.page.close()


class BrowserSession:
    def __init__(
        self,
        context: BrowserContext,
        *,
        recorded: bool,
        timeouts: Timeouts,
        secrets: BrowserSecrets,
        sentinel: PasswordSentinel,
    ) -> None:
        self.context = context
        self.recorded = recorded
        """False where passwords are typed: no trace, video or screenshot is ever made."""
        self.sentinel = sentinel
        self._secrets = secrets
        self._timeouts = timeouts

    def register_cookies(self) -> None:
        """Make the cookies the context holds now known to the redactor."""
        self._secrets.register_cookies(self.context)

    def keep(self, tab: Tab) -> KeptSession:
        """A copy of the session's refresh credentials as they are now. The tab's auth
        requests are answered first, so the copy is not a token that is being rotated."""
        tab.settle()
        return self._secrets.keep(self.context)

    def new_tab(self) -> Tab:
        page = self.context.new_page()
        page.add_init_script(FRESH_STORAGE_SCRIPT)
        return Tab(page, AuthRequests(page, self._timeouts.http * 1000))

    @property
    def alive(self) -> bool:
        browser = self.context.browser
        return browser is not None and browser.is_connected()

    def close(self) -> None:
        """Ends the browser side only. The server session is left to expire or to die with
        its user: signing out would be a request a test did not ask for."""
        self.context.close()


class SessionFactory:
    def __init__(
        self,
        browser: Callable[[], Browser],
        web_url: str,
        timeouts: Timeouts,
        redactor: Redactor,
        video_dir: Path,
    ) -> None:
        """``browser`` is asked only when a context is made, so building the factory starts
        nothing. ``video_dir`` is a private folder: videos in it are unchecked."""
        self._browser = browser
        self._web_url = web_url
        self._timeouts = timeouts
        self._redactor = redactor
        self._secrets = BrowserSecrets(redactor)
        self._video_dir = video_dir

    def signed_in(self, credentials: Credentials) -> BrowserSession:
        """A recorded context with a session of its own."""
        session = self._open(recorded=True)
        try:
            self._sign_in(session, credentials)
        except Exception:
            session.close()
            raise
        return session

    def signed_out(self) -> BrowserSession:
        """A context with no session that records nothing, for the login form."""
        return self._open(recorded=False)

    def visitor(self) -> tuple[BrowserSession, VisitorAccess]:
        """A new context with no session and no recording, never shared. The app starts the
        visitor's session itself when the page opens; ``VisitorAccess`` hears its answers.

        Unrecorded because a visitor's access, refresh and CSRF secrets are issued inside the
        browser, where no scrubber has been shown to remove them from a trace or a video.
        What the browser and the services logged is still kept on failure, redacted."""
        session = self._open(recorded=False)
        access = VisitorAccess(self._redactor, wait_ms=self._timeouts.event * 1000)
        access.watch(session.context)
        return session, access

    def _open(self, *, recorded: bool) -> BrowserSession:
        context = self._browser().new_context(
            base_url=self._web_url,
            viewport=VIEWPORT,
            reduced_motion="reduce",
            service_workers="block",
            record_video_dir=self._video_dir if recorded else None,
            record_video_size=VIDEO_SIZE if recorded else None,
        )
        sentinel = PasswordSentinel()
        sentinel.install(context)
        self._secrets.watch(context)
        context.set_default_timeout(self._timeouts.ui_expect * 1000)
        context.set_default_navigation_timeout(self._timeouts.slow_operation * 1000)
        stay_on_origin(context, self._web_url)
        return BrowserSession(
            context,
            recorded=recorded,
            timeouts=self._timeouts,
            secrets=self._secrets,
            sentinel=sentinel,
        )

    def _sign_in(self, session: BrowserSession, credentials: Credentials) -> None:
        """Through the context's own request client, which shares its cookie jar. It happens
        before any recording starts, so the password is in no trace."""
        try:
            response = session.context.request.post(
                LOGIN_PATH,
                data={"email": credentials.email, "password": credentials.password.reveal()},
                timeout=self._timeouts.http * 1000,
            )
        except PlaywrightError as exc:
            # `from None`: Playwright's frames hold the request body.
            raise SignInError(f"the browser's sign-in failed: {type(exc).__name__}") from None
        if response.status != HTTPStatus.OK:
            raise SignInError(f"the browser's sign-in was refused with {response.status}")
        self._secrets.register_body(response.json())
        session.register_cookies()


class RoleSessions:
    """The worker's signed-in context of each shared role, made on first use."""

    def __init__(self, factory: SessionFactory) -> None:
        self._factory = factory
        self._by_role: dict[StaffRole, BrowserSession] = {}

    def get(self, role: StaffRole, credentials: Credentials) -> BrowserSession:
        session = self._by_role.get(role)
        if session is None or not session.alive:
            session = self._by_role[role] = self._factory.signed_in(credentials)
        return session

    def discard(self, role: StaffRole) -> None:
        """The next ``get`` makes a new context and signs in again."""
        if session := self._by_role.pop(role, None):
            session.close()

    def close(self) -> None:
        for role in list(self._by_role):
            self.discard(role)
