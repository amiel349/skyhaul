from typing import Any

from werkzeug.test import TestResponse

from api_support.base import ApiBase


class SandboxApi(ApiBase):
    def get(self, **options: Any) -> TestResponse:
        return self._get("/sandbox", **options)

    def start(self, body: dict[str, Any] | None = None, **options: Any) -> TestResponse:
        """``POST /sandbox`` with ``body`` (``{}``, the defaults, when omitted)."""
        return self._post("/sandbox", json={} if body is None else body, **options)

    def challenge(self, **options: Any) -> TestResponse:
        return self._get("/sandbox/challenge", **options)

    def stop(self, **options: Any) -> TestResponse:
        return self._delete("/sandbox", **options)

    def fault(self, body: dict[str, Any], **options: Any) -> TestResponse:
        """``POST /sandbox/faults`` with ``{drone_id, action}`` (or any body, to test refusals)."""
        return self._post("/sandbox/faults", json=body, **options)
