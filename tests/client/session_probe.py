"""Asking the server whether a session still works, with the credentials kept from it, and
starting and ending sessions the way a browser does.

A page that shows the login form proves only that the browser forgot its session. What
proves that the server ended it is that the old refresh credentials no longer work.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from tests.client.domains.auth import AuthApi, KeptSession
from tests.client.redaction import Redactor, Secret
from tests.client.transport import ApiError

REFUSED: Final = (401, "session_invalid")


@dataclass(frozen=True)
class RefreshAnswer:
    accepted: bool
    refusal_id: str | None = None
    """The correlation id of a refused request. The server answers every dead session the
    same way, and writes the reason to its audit log under this id."""


class SessionProbe:
    def __init__(self, auth: AuthApi, redactor: Redactor) -> None:
        self._auth = auth
        self._redactor = redactor

    def start(self, email: str, password: Secret) -> KeptSession:
        """A new session of the user, as a browser holds one: nothing is shared with the user's
        other sessions, and the cookies are kept for ``refresh`` and ``end``."""
        kept = self._auth.login_keeping_session(email, password)
        self._redactor.register(kept.refresh_token, kept.csrf_token)
        return kept

    def end(self, kept: KeptSession) -> None:
        """Sign that session out. The server revokes it, and only it."""
        self._auth.logout(kept)

    def refresh(self, kept: KeptSession) -> RefreshAnswer:
        """Present the kept credentials once. Accepted spends them, so the browser they
        came from must not load a page afterwards.

        Only a refused session is an answer. A wrong CSRF token (403), a token another
        request has just rotated (409) or a rate limit (429) says nothing about whether the
        session ended, and raises ``ApiError``.
        """
        try:
            result = self._auth.refresh(kept)
        except ApiError as exc:
            if (exc.status, exc.code) != REFUSED:
                raise
            return RefreshAnswer(accepted=False, refusal_id=exc.correlation_id)
        self._redactor.register(
            result.access_token.get_secret_value(), result.csrf_token.get_secret_value()
        )
        return RefreshAnswer(accepted=True)
