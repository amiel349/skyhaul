from typing import Any

from werkzeug.test import TestResponse

from api_support.base import ApiBase, Id, Query


class MissionApi(ApiBase):
    def list(self, *, query: Query | None = None, **options: Any) -> TestResponse:
        return self._get("/missions", query_string=query, **options)

    def create(self, body: dict[str, Any], **options: Any) -> TestResponse:
        return self._post("/missions", json=body, **options)

    def get(self, mission_id: Id, **options: Any) -> TestResponse:
        return self._get(f"/missions/{mission_id}", **options)

    def rename(self, mission_id: Id, name: str | None, **options: Any) -> TestResponse:
        return self._patch(f"/missions/{mission_id}", json={"name": name}, **options)

    def remove(self, mission_id: Id, **options: Any) -> TestResponse:
        return self._delete(f"/missions/{mission_id}", **options)

    def events(self, mission_id: Id, **options: Any) -> TestResponse:
        return self._get(f"/missions/{mission_id}/events", **options)

    def start(self, mission_id: Id, **options: Any) -> TestResponse:
        return self._post(f"/missions/{mission_id}/start", **options)

    def cancel(self, mission_id: Id, **options: Any) -> TestResponse:
        return self._post(f"/missions/{mission_id}/cancel", **options)

    def abort(self, mission_id: Id, body: dict[str, Any], **options: Any) -> TestResponse:
        return self._post(f"/missions/{mission_id}/abort", json=body, **options)
