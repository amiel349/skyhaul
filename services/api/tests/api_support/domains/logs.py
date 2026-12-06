from typing import Any

from werkzeug.test import TestResponse

from api_support.base import ApiBase, Query


class LogApi(ApiBase):
    def commands(self, *, query: Query | None = None, **options: Any) -> TestResponse:
        return self._get("/commands", query_string=query, **options)

    def mission_events(self, *, query: Query | None = None, **options: Any) -> TestResponse:
        return self._get("/mission-events", query_string=query, **options)
