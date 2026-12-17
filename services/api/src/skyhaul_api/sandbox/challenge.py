"""The human check before a visitor's sandbox starts: Cloudflare Turnstile (issue #314).

The web runs Turnstile with the public site key and sends the token it gets as
``challenge_token`` in ``POST /sandbox``. The server asks Cloudflare's siteverify whether the
token is good, once (tokens are single-use), with the client address. Anything but a clear yes
starts nothing: a missing or rejected token is 403 ``challenge_failed``; siteverify unreachable,
slow or answering nonsense is 503 ``challenge_unavailable``. It never fails open.

Off unless both ``TURNSTILE_SITE_KEY`` and ``TURNSTILE_SECRET_KEY`` are set (local, CI and
E2E run without it). Staff are never challenged: the check is for anonymous visitors.
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Final

from skyhaul_api.config import SITEVERIFY_URL
from skyhaul_api.errors import ApiError

log = logging.getLogger(__name__)

TIMEOUT_S: Final = 5.0
TOKEN_MAX: Final = 2048  # Cloudflare's documented maximum token length


def challenge_failed() -> ApiError:
    return ApiError(403, "challenge_failed", "The human check did not pass. Try again.")


def challenge_unavailable() -> ApiError:
    return ApiError(503, "challenge_unavailable", "The human check is unavailable; try again.")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """siteverify answers directly; a redirect is not followed with the secret in the body."""

    def redirect_request(self, *_args: object, **_kwargs: object) -> None:
        return None


@dataclass(frozen=True)
class Challenge:
    site_key: str
    secret: str = field(repr=False)
    url: str = SITEVERIFY_URL

    def verify(self, token: str | None, client_ip: str | None) -> None:
        """Return if Cloudflare accepts ``token``; raise the ApiError to answer otherwise."""
        if not token:
            raise challenge_failed()
        form = {"secret": self.secret, "response": token}
        if client_ip:
            form["remoteip"] = client_ip
        # The URL is Cloudflare's constant (tests swap in a local fake), never a caller value.
        request = urllib.request.Request(  # noqa: S310
            self.url,
            data=urllib.parse.urlencode(form).encode(),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        opener = urllib.request.build_opener(_NoRedirect())
        try:
            with opener.open(request, timeout=TIMEOUT_S) as response:
                answer = json.loads(response.read(64 * 1024))
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
            # The reason only: never the request, which carries the secret.
            log.warning("siteverify unavailable: %s", type(error).__name__)
            raise challenge_unavailable() from None
        if not isinstance(answer, dict) or not isinstance(answer.get("success"), bool):
            log.warning("siteverify answered without a success flag")
            raise challenge_unavailable()
        if not answer["success"]:
            codes = answer.get("error-codes")
            log.info("challenge refused: %s", codes if isinstance(codes, list) else "unknown")
            raise challenge_failed()
