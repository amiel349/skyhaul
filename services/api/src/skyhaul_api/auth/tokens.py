"""HS256 access tokens (ADR 0011). The token identifies the user; the database authorizes."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import jwt

ALGORITHM: Final = "HS256"
ISSUER: Final = "skyhaul-api"
AUDIENCE: Final = "skyhaul"
TOKEN_TTL: Final = timedelta(minutes=15)
REQUIRED_CLAIMS: Final = ["sub", "role", "iat", "exp", "jti", "iss", "aud"]


class InvalidTokenError(Exception):
    """Any reason a token is refused. Never carries the token."""


class ExpiredTokenError(InvalidTokenError):
    """The token was valid but its ``exp`` has passed."""


@dataclass(frozen=True)
class TokenClaims:
    user_id: uuid.UUID
    expires_at: datetime


def issue_token(user_id: uuid.UUID, role: str, secret: str, now: datetime | None = None) -> str:
    return issue_for({"sub": str(user_id), "role": role}, secret, now)


def issue_for(
    claims: Mapping[str, Any],
    secret: str,
    now: datetime | None = None,
    not_after: datetime | None = None,
) -> str:
    """An access token with ``claims`` (from ``sessions.access_claims``) plus the fixed ones.
    It expires ``TOKEN_TTL`` after ``now``, or at ``not_after`` (the end of its session
    family) if that comes first."""
    issued = now or datetime.now(UTC)
    payload = {
        **claims,
        "iss": ISSUER,
        "aud": AUDIENCE,
        "iat": issued,
        "exp": expiry(issued, not_after),
        "jti": str(uuid.uuid4()),
    }
    return jwt.encode(payload, secret, algorithm=ALGORITHM)


def expiry(issued: datetime, not_after: datetime | None = None) -> datetime:
    expires = issued + TOKEN_TTL
    return expires if not_after is None else min(expires, not_after)


def verify_token(token: str, secret: str, now: datetime | None = None) -> uuid.UUID:
    """The user id of a valid token. Only HS256 is accepted, so ``alg: none`` fails."""
    return verify_claims(token, secret, now).user_id


def verify_claims(token: str, secret: str, now: datetime | None = None) -> TokenClaims:
    """The user id and expiry of a valid token. ``ExpiredTokenError`` if it has expired.

    ``now`` is the app's clock (``skyhaul_api.clock``). PyJWT would check ``exp`` and ``iat``
    against the real time, so those two checks are done here against ``now`` instead, with the
    same rules: expired once ``exp <= now``, and refused if ``iat`` is in the future. (``nbf`` is
    still PyJWT's, on real time; the API issues none.) A malformed claim is an
    ``InvalidTokenError``, never another exception.
    """
    now = now or datetime.now(UTC)
    if now.tzinfo is None:  # a caller bug: fail loudly, not as a refused token
        raise ValueError("now must be timezone-aware")
    try:
        claims = jwt.decode(
            token,
            secret,
            algorithms=[ALGORITHM],
            audience=AUDIENCE,
            issuer=ISSUER,
            options={"require": REQUIRED_CLAIMS, "verify_exp": False, "verify_iat": False},
        )
        expires_at = datetime.fromtimestamp(int(claims["exp"]), UTC)
        issued_at = datetime.fromtimestamp(int(claims["iat"]), UTC)
        if issued_at > now:
            raise InvalidTokenError
        if expires_at <= now:
            raise ExpiredTokenError
        return TokenClaims(uuid.UUID(str(claims["sub"])), expires_at)
    except InvalidTokenError:
        raise
    except (jwt.InvalidTokenError, ValueError, TypeError, OverflowError, OSError):
        # PyJWT refused it, or ``exp`` or ``iat`` is not a time (a huge number, infinity).
        raise InvalidTokenError from None
