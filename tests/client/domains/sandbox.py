from collections.abc import Mapping, Sequence

from tests.client.base import ApiBase
from tests.client.models import GeoPoint, Sandbox
from tests.client.routes import (
    GET_SANDBOX,
    GET_SANDBOX_CHALLENGE,
    INJECT_SANDBOX_FAULT,
    START_SANDBOX,
    STOP_SANDBOX,
)
from tests.client.transport import ApiError

NOT_FOUND = 404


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
    ) -> Sandbox:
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
        return Sandbox.model_validate(self._post(START_SANDBOX, sent, expect=202))

    def current(self) -> Sandbox | None:
        """The caller's most recent simulation in any state, or None if there never was one."""
        try:
            return Sandbox.model_validate(self._get(GET_SANDBOX))
        except ApiError as exc:
            if exc.status != NOT_FOUND:
                raise
            return None

    def stop(self) -> Sandbox | None:
        """End the caller's live simulation. Idempotent: None (204) when there is none to end,
        the simulation (202) when it is now stopping. Returns at once; the state follows in
        ``current``."""
        answer = self._delete(STOP_SANDBOX, expect=(202, 204))
        return None if answer is None else Sandbox.model_validate(answer)

    def fault(self, drone_id: str, action: str) -> None:
        """A fault (``NACK_NEXT``) for one drone of the caller's own running simulation. The
        202 has no body (the contract defines none)."""
        body = {"drone_id": drone_id, "action": action}
        answer = self._post(INJECT_SANDBOX_FAULT, body, expect=202)
        assert answer is None, "a fault's 202 carried a body"

    def challenge(self) -> str:
        """The human check's public site key; 404 when the check is off."""
        site_key: str = self._get(GET_SANDBOX_CHALLENGE)["site_key"]
        return site_key
