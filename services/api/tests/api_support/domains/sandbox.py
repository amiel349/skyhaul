from typing import Any

from werkzeug.test import TestResponse

from api_support.base import ApiBase


class SandboxApi(ApiBase):
    def get(self, **options: Any) -> TestResponse:
        return self._get("/sandbox", **options)

    def start(self, body: dict[str, Any] | None = None, **options: Any) -> TestResponse:
        """``POST /sandbox`` with ``body`` (``{}``, the defaults, when omitted)."""
        return self._post("/sandbox", json={} if body is None else body, **options)

    def stop(self, **options: Any) -> TestResponse:
        return self._delete("/sandbox", **options)
