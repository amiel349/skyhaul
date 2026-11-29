from typing import Any

from werkzeug.test import TestResponse

from api_support.base import ApiBase, Id


class UserApi(ApiBase):
    def list(self, **options: Any) -> TestResponse:
        return self._get("/users", **options)

    def create(self, body: dict[str, Any], **options: Any) -> TestResponse:
        return self._post("/users", json=body, **options)

    def update(self, user_id: Id, body: dict[str, Any], **options: Any) -> TestResponse:
        return self._patch(f"/users/{user_id}", json=body, **options)
