from tests.infra.api.base import ApiBase
from tests.infra.api.models import Sandbox
from tests.infra.api.transport import ApiError

NOT_FOUND = 404


class SandboxApi(ApiBase):
    """The caller's own simulation. A visitor starts one by opening the page, so there is
    deliberately no ``start`` here: the app does it, and the server picks the namespace."""

    def current(self) -> Sandbox | None:
        """The caller's most recent simulation in any state, or None if there never was one."""
        try:
            return Sandbox.model_validate(self._get("/sandbox"))
        except ApiError as exc:
            if exc.status != NOT_FOUND:
                raise
            return None

    def stop(self) -> None:
        """End the caller's live simulation. Idempotent: 204 when there is none to end, 202
        when it is now stopping. Returns at once; the state follows in ``current``."""
        self._delete("/sandbox", expect=(202, 204))
