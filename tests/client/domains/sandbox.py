from collections.abc import Mapping, Sequence

from tests.client.base import ApiBase
from tests.client.models import GeoPoint, Sandbox, SandboxChallenge
from tests.client.response import ApiResponse, NoContent
from tests.client.routes import (
    GET_SANDBOX,
    GET_SANDBOX_CHALLENGE,
    INJECT_SANDBOX_FAULT,
    START_SANDBOX,
    STOP_SANDBOX,
)


class SandboxApi(ApiBase):
    """Start, read or stop the caller's own simulation."""

    def start(
        self,
        *,
        positions: Sequence[GeoPoint] | None = None,
        drone_count: int | None = None,
        patrols: bool = False,
        challenge_token: str | None = None,
        body: Mapping[str, object] | None = None,
    ) -> ApiResponse[Sandbox]:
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
        return self._call(START_SANDBOX, Sandbox, body=sent)

    def current(self) -> ApiResponse[Sandbox]:
        """The caller's most recent simulation in any state; 404 if there never was one."""
        return self._call(GET_SANDBOX, Sandbox)

    def stop(self) -> ApiResponse[Sandbox]:
        """End the caller's live simulation. 202 with the simulation when it is now stopping
        (the state follows in ``current``), 204 without data when there is none to end."""
        return self._call(STOP_SANDBOX, Sandbox)

    def fault(self, drone_id: str, action: str) -> ApiResponse[NoContent]:
        """A fault (``NACK_NEXT``) for one drone of the caller's own running simulation. The
        202 has no body."""
        body = {"drone_id": drone_id, "action": action}
        return self._call(INJECT_SANDBOX_FAULT, NoContent, body=body)

    def challenge(self) -> ApiResponse[SandboxChallenge]:
        """The human check's public site key; 404 when the check is off."""
        return self._call(GET_SANDBOX_CHALLENGE, SandboxChallenge)
