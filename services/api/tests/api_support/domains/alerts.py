from typing import Any

from werkzeug.test import TestResponse

from api_support.base import ApiBase, Id, Query


class AlertApi(ApiBase):
    def list(self, *, query: Query | None = None, **options: Any) -> TestResponse:
        return self._get("/alerts", query_string=query, **options)

    def acknowledge(self, alert_id: Id, **options: Any) -> TestResponse:
        return self._post(f"/alerts/{alert_id}/ack", **options)

    def remove(self, alert_id: Id, **options: Any) -> TestResponse:
        return self._delete(f"/alerts/{alert_id}", **options)

    def remove_bulk(self, body: dict[str, Any], **options: Any) -> TestResponse:
        return self._post("/alerts/remove", json=body, **options)
