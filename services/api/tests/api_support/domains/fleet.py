from typing import Any

from werkzeug.test import TestResponse

from api_support.base import ApiBase, Query


class FleetApi(ApiBase):
    def get_fleet(self, *, query: Query | None = None, **options: Any) -> TestResponse:
        return self._get("/drones", query_string=query, **options)
