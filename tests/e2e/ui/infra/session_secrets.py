"""What a browser context must tell the artifacts layer: the credentials it receives, so they
can be removed, and whether a password was typed, so nothing recorded of it is kept."""

from __future__ import annotations

from http import HTTPStatus
from typing import Final

from playwright.sync_api import BrowserContext, Page, Response
from playwright.sync_api import Error as PlaywrightError

from tests.client.domains.auth import KeptSession
from tests.client.redaction import Redactor, Secret
from tests.client.routes import LOGIN, REFRESH_SESSION, START_VISITOR_SESSION

CREDENTIAL_PATHS: Final = (
    LOGIN.target(),
    REFRESH_SESSION.target(),
    START_VISITOR_SESSION.target(),
)
TOKEN_FIELDS: Final = ("access_token", "csrf_token")
REFRESH_COOKIE: Final = "skyhaul_refresh"
CSRF_COOKIE: Final = "skyhaul_csrf"

_BINDING: Final = "__skyhaulPasswordTyped"
SENTINEL_SCRIPT: Final = f"""
document.addEventListener("input", (event) => {{
  const field = event.target;
  if (field instanceof HTMLInputElement && field.type === "password" && field.value) {{
    window.{_BINDING}();
  }}
}}, true);
"""


class NoSessionError(Exception):
    """A test asked to keep a session in a browser that has none."""


class PasswordSentinel:
    """Hears every value typed into a password field of a context, however it was typed."""

    def __init__(self) -> None:
        self._typed = False

    def install(self, context: BrowserContext) -> None:
        context.expose_binding(_BINDING, self._heard)
        context.add_init_script(SENTINEL_SCRIPT)

    def reset(self) -> None:
        self._typed = False

    def password_typed_in(self, page: Page) -> bool:
        """True also when the page can no longer be asked: unknown counts as typed."""
        if not page.is_closed():
            try:
                # A round trip: calls the page made earlier have arrived when it returns.
                page.evaluate("0")
            except PlaywrightError:
                return True
        return self._typed

    def _heard(self, *_: object) -> None:
        self._typed = True


class BrowserSecrets:
    """Registers the tokens and cookies a context receives, as they arrive."""

    def __init__(self, redactor: Redactor) -> None:
        self._redactor = redactor

    def watch(self, context: BrowserContext) -> None:
        context.on("response", self._received)

    def register_body(self, body: object) -> None:
        if isinstance(body, dict):
            values = (body.get(field) for field in TOKEN_FIELDS)
            self._redactor.register(*(v for v in values if isinstance(v, str)))

    def register_cookies(self, context: BrowserContext) -> None:
        self._redactor.register(*(cookie.get("value", "") for cookie in context.cookies()))

    def keep(self, context: BrowserContext) -> KeptSession:
        """The refresh credentials the context holds now, registered before anything else
        can see them."""
        values = {c.get("name", ""): c.get("value", "") for c in context.cookies()}
        self._redactor.register(*values.values())
        refresh, csrf = values.get(REFRESH_COOKIE), values.get(CSRF_COOKIE)
        if not refresh or not csrf:
            raise NoSessionError("the browser holds no session to keep")
        return KeptSession(Secret(refresh), Secret(csrf))

    def _received(self, response: Response) -> None:
        if not any(response.url.endswith(path) for path in CREDENTIAL_PATHS):
            return
        # A tab may close while this reads. The trace scrubber and the final cookie read do
        # not depend on it, so a miss here is not a leak.
        try:
            if response.status in (HTTPStatus.OK, HTTPStatus.CREATED):
                self.register_body(response.json())
            self.register_cookies(response.frame.page.context)
        except (PlaywrightError, ValueError):
            return
