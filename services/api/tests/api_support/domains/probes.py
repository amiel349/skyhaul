from typing import Any

from werkzeug.test import TestResponse

from api_support.base import ApiBase


class TestEndpoints(ApiBase):
    """Requests specific to the test app's error and auth guard probes."""

    def missing(self, **options: Any) -> TestResponse:
        return self._get("/nowhere", **options)

    def reject_health_delete(self, **options: Any) -> TestResponse:
        return self._delete("/healthz", **options)

    def echo(
        self, body: bytes | str, *, content_type: str = "application/json", **options: Any
    ) -> TestResponse:
        return self._post("/_test/echo", data=body, content_type=content_type, **options)

    def fault(self, **options: Any) -> TestResponse:
        return self._get("/_test/fault", **options)

    def unmarked(self) -> TestResponse:
        return self._get("/_test/unmarked")
