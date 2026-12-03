"""Use the fleet API as the authority for login and sandbox ownership (ADR 0022)."""

import re
from dataclasses import dataclass
from uuid import UUID

import httpx


class ChatError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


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


def _get(client: httpx.Client, path: str) -> dict[str, object]:
    try:
        response = client.get(path)
        if response.status_code == 401:
            raise unauthorized()
        if response.status_code == 403 or (path == "sandbox" and response.status_code == 404):
            raise forbidden()
        if response.status_code != 200:
            raise unavailable()
        data = response.json()
    except (httpx.RequestError, ValueError):
        raise unavailable() from None
    if not isinstance(data, dict):
        raise unavailable()
    return data


def sandbox_owner(client: httpx.Client) -> Owner:
    user = _get(client, "auth/me")
    if user.get("is_active") is not True or user.get("role") not in ("visitor", "admin"):
        raise forbidden()
    try:
        user_id = UUID(str(user.get("id")))
    except ValueError:
        raise unavailable() from None
    sandbox = _get(client, "sandbox")
    if sandbox.get("state") != "RUNNING":
        raise forbidden()
    namespace = sandbox.get("namespace")
    if not isinstance(namespace, str) or not re.fullmatch(r"sb[a-z2-7]{10}", namespace):
        raise unavailable()
    return Owner(user_id, namespace)
