from typing import Any

from werkzeug.test import TestResponse

from api_support.base import ApiBase, Id, Query


class FeedbackApi(ApiBase):
    def send(self, body: dict[str, Any], **options: Any) -> TestResponse:
        return self._post("/feedback", json=body, **options)

    def list(self, *, query: Query | None = None, **options: Any) -> TestResponse:
        return self._get("/feedback", query_string=query, **options)

    def delete(self, feedback_id: Id, **options: Any) -> TestResponse:
        return self._delete(f"/feedback/{feedback_id}", **options)
