from typing import Any

from werkzeug.test import TestResponse

from api_support.base import ApiBase, Query


class DroneApi(ApiBase):
    def register(self, body: dict[str, Any], **options: Any) -> TestResponse:
        return self._post("/drones", json=body, **options)

    def get(self, drone_id: str, **options: Any) -> TestResponse:
        return self._get(f"/drones/{drone_id}", **options)

    def remove(self, drone_id: str, **options: Any) -> TestResponse:
        return self._delete(f"/drones/{drone_id}", **options)

    def telemetry(
        self, drone_id: str, *, query: Query | None = None, **options: Any
    ) -> TestResponse:
        return self._get(f"/drones/{drone_id}/telemetry", query_string=query, **options)

    def commands(self, drone_id: str, **options: Any) -> TestResponse:
        return self._get(f"/drones/{drone_id}/commands", **options)

    def send(self, drone_id: str, body: dict[str, Any], **options: Any) -> TestResponse:
        return self._post(f"/drones/{drone_id}/commands", json=body, **options)

    def fly_to(self, drone_id: str, body: dict[str, Any], **options: Any) -> TestResponse:
        return self._post(f"/drones/{drone_id}/fly-to", json=body, **options)
