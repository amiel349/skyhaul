from typing import Any

from werkzeug.test import TestResponse

from api_support.base import ApiBase, Query


class AuditApi(ApiBase):
    def list(self, *, query: Query | None = None, **options: Any) -> TestResponse:
        return self._get("/audit", query_string=query, **options)
