from collections.abc import Sequence

from tests.client.base import ApiBase
from tests.client.models import GeoPoint, Sandbox
from tests.client.routes import GET_SANDBOX, START_SANDBOX, STOP_SANDBOX
from tests.client.transport import ApiError

NOT_FOUND = 404


class SandboxApi(ApiBase):
    """Start, read or stop the caller's own simulation."""

    def start(self, *, positions: Sequence[GeoPoint], patrols: bool = False) -> Sandbox:
        """Ask the server to allocate a simulation with one drone at each position."""
        body = {
            "drone_count": len(positions),
            "positions": [point.model_dump() for point in positions],
            "patrols": patrols,
        }
        return Sandbox.model_validate(self._post(START_SANDBOX, body, expect=202))

    def current(self) -> Sandbox | None:
        """The caller's most recent simulation in any state, or None if there never was one."""
        try:
            return Sandbox.model_validate(self._get(GET_SANDBOX))
        except ApiError as exc:
            if exc.status != NOT_FOUND:
                raise
            return None

    def stop(self) -> None:
        """End the caller's live simulation. Idempotent: 204 when there is none to end, 202
        when it is now stopping. Returns at once; the state follows in ``current``."""
        self._delete(STOP_SANDBOX, expect=(202, 204))
