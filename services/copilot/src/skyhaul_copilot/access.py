"""Use the fleet API as the authority for login and sandbox ownership (ADR 0022)."""

import re
from dataclasses import dataclass
from uuid import UUID

import httpx


class ChatError(Exception):
    def __init__(
        self, status: int, code: str, message: str, *, retry_after: int | None = None
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.retry_after = retry_after


def unavailable() -> ChatError:
    return ChatError(503, "chat_unavailable", "Chat is unavailable.")


def unauthorized() -> ChatError:
    return ChatError(401, "unauthorized", "Sign in to use chat.")


def forbidden() -> ChatError:
    return ChatError(403, "sandbox_required", "Chat requires your own running sandbox.")


@dataclass(frozen=True)
class Owner:
    user_id: UUID
    namespace: str
    drone_ids: tuple[str, ...]


def fleet_get(
    client: httpx.Client, path: str, *, params: dict[str, str | int] | None = None
) -> dict[str, object]:
    return _read(client, path, params=params, missing_ok=False) or {}


def fleet_find(client: httpx.Client, path: str) -> dict[str, object] | None:
    """Like fleet_get, but None for a 404: a missing, removed or foreign row."""
    return _read(client, path, params=None, missing_ok=True)


def _read(
    client: httpx.Client,
    path: str,
    *,
    params: dict[str, str | int] | None,
    missing_ok: bool,
) -> dict[str, object] | None:
    try:
        response = client.get(path, params=params)
        if response.status_code == 401:
            raise unauthorized()
        if response.status_code == 403 or (path == "sandbox" and response.status_code == 404):
            raise forbidden()
        if missing_ok and response.status_code == 404:
            return None
        if response.status_code != 200:
            raise unavailable()
        data = response.json()
    except (httpx.RequestError, ValueError):
        raise unavailable() from None
    if not isinstance(data, dict):
        raise unavailable()
    return data


def sandbox_owner(client: httpx.Client) -> Owner:
    user = fleet_get(client, "auth/me")
    if user.get("is_active") is not True or user.get("role") not in ("visitor", "admin"):
        raise forbidden()
    try:
        user_id = UUID(str(user.get("id")))
    except ValueError:
        raise unavailable() from None
    sandbox = fleet_get(client, "sandbox")
    if sandbox.get("state") != "RUNNING":
        raise forbidden()
    namespace = sandbox.get("namespace")
    if not isinstance(namespace, str) or not re.fullmatch(r"sb[a-z2-7]{10}", namespace):
        raise unavailable()
    drone_ids = sandbox.get("drone_ids")
    if (
        not isinstance(drone_ids, list)
        or not 1 <= len(drone_ids) <= 10
        or any(
            not isinstance(drone_id, str) or not re.fullmatch(rf"{namespace}-d[0-9]{{3}}", drone_id)
            for drone_id in drone_ids
        )
    ):
        raise unavailable()
    return Owner(user_id, namespace, tuple(drone_ids))
