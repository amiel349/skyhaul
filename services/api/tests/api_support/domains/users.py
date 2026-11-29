from typing import Any

from werkzeug.test import TestResponse

from api_support.base import ApiBase, Id, Query


class UserApi(ApiBase):
    def list(self, *, query: Query | None = None, **options: Any) -> TestResponse:
        return self._get("/users", query_string=query, **options)

    def create(self, body: dict[str, Any], **options: Any) -> TestResponse:
        return self._post("/users", json=body, **options)

    def update(self, user_id: Id, body: dict[str, Any], **options: Any) -> TestResponse:
        return self._patch(f"/users/{user_id}", json=body, **options)
