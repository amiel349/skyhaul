from collections.abc import Mapping, Sequence
from typing import Any

from tests.client.answer import Request
from tests.client.base import ApiBase, nothing, operation
from tests.client.models import GeoPoint, Sandbox
from tests.client.routes import (
    GET_SANDBOX,
    GET_SANDBOX_CHALLENGE,
    INJECT_SANDBOX_FAULT,
    START_SANDBOX,
    STOP_SANDBOX,
)


class SandboxApi(ApiBase):
    """Start, read or stop the caller's own simulation."""

    @operation
    def start(
        self,
        *,
        positions: Sequence[GeoPoint] | None = None,
        drone_count: int | None = None,
        patrols: bool = False,
        challenge_token: str | None = None,
        body: Mapping[str, object] | None = None,
    ) -> Request[Sandbox]:
        """Ask the server to allocate a simulation: one drone at each of ``positions``, or
        ``drone_count`` drones at random points, or the server's default with neither.
        ``challenge_token`` is the human check's token. ``body`` is merged over the rest: a
        validation test's invalid field (``{"drone_count": 0}``)."""
        sent: dict[str, object] = {"patrols": patrols}
        if positions is not None:
            sent["positions"] = [point.model_dump() for point in positions]
            sent["drone_count"] = len(positions)
        if drone_count is not None:
            sent["drone_count"] = drone_count
        if challenge_token is not None:
            sent["challenge_token"] = challenge_token
        sent.update(body or {})
        return Request(START_SANDBOX, Sandbox.model_validate, frozenset({202}), body=sent)

    @operation
    def current(self) -> Request[Sandbox | None]:
        """The caller's most recent simulation in any state, or None if there never was one."""
        return Request(GET_SANDBOX, _sandbox_or_none, none_on=frozenset({404}))

    @operation
    def stop(self) -> Request[Sandbox | None]:
        """End the caller's live simulation. Idempotent: None (204) when there is none to end,
        the simulation (202) when it is now stopping. Returns at once; the state follows in
        ``current``."""
        return Request(STOP_SANDBOX, _sandbox_or_none, frozenset({202, 204}))

    @operation
    def fault(self, drone_id: str, action: str) -> Request[None]:
        """A fault (``NACK_NEXT``) for one drone of the caller's own running simulation. The
        202 has no body (the contract defines none)."""
        body: dict[str, object] = {"drone_id": drone_id, "action": action}
        return Request(INJECT_SANDBOX_FAULT, nothing, frozenset({202}), body=body)

    @operation
    def challenge(self) -> Request[str]:
        """The human check's public site key; 404 when the check is off."""
        return Request(GET_SANDBOX_CHALLENGE, _site_key)


def _sandbox_or_none(body: Any) -> Sandbox | None:
    return None if body is None else Sandbox.model_validate(body)


def _site_key(body: Any) -> str:
    site_key: str = body["site_key"]
    return site_key
