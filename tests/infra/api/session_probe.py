"""Asking the server whether a browser's session still works, with credentials kept from it.

A page that shows the login form proves only that the browser forgot its session. What
proves that the server ended it is that the old refresh credentials no longer work.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Final

from tests.infra.api.domains.auth import AuthApi
from tests.infra.api.transport import ApiError
from tests.infra.artifacts.redaction import Redactor, Secret

REFUSED: Final = (401, "session_invalid")


@dataclass(frozen=True)
class KeptSession:
    """A session's refresh credentials, copied from a browser (``ActorUi.keep_session``)."""

    refresh_token: Secret = field(repr=False)
    csrf_token: Secret = field(repr=False)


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

    def refresh(self, kept: KeptSession) -> RefreshAnswer:
        """Present the kept credentials once. Accepted spends them, so the browser they
        came from must not load a page afterwards.

        Only a refused session is an answer. A wrong CSRF token (403), a token another
        request has just rotated (409) or a rate limit (429) says nothing about whether the
        session ended, and raises ``ApiError``.
        """
        try:
            result = self._auth.refresh(kept.refresh_token, kept.csrf_token)
        except ApiError as exc:
            if (exc.status, exc.code) != REFUSED:
                raise
            return RefreshAnswer(accepted=False, refusal_id=exc.correlation_id)
        self._redactor.register(
            result.access_token.get_secret_value(), result.csrf_token.get_secret_value()
        )
        return RefreshAnswer(accepted=True)
