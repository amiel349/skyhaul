"""Fleet API operations. Responses stay intact for contract and negative assertions."""

from typing import Any
from uuid import UUID

from werkzeug.test import TestResponse

from api_support.base import ApiBase

Id = str | UUID
Query = dict[str, str | int]


class AuthApi(ApiBase):
    def login(self, email: str, password: str, **options: Any) -> TestResponse:
        return self._post("/auth/login", json={"email": email, "password": password}, **options)

    def me(self, **options: Any) -> TestResponse:
        return self._get("/auth/me", **options)

    def refresh(
        self, refresh_token: str | None = None, csrf: str | None = None, **options: Any
    ) -> TestResponse:
        return self._session_request("refresh", refresh_token, csrf, **options)

    def logout(
        self, refresh_token: str | None = None, csrf: str | None = None, **options: Any
    ) -> TestResponse:
        return self._session_request("logout", refresh_token, csrf, **options)

    def _session_request(
        self, action: str, refresh_token: str | None, csrf: str | None, **options: Any
    ) -> TestResponse:
        headers = dict(options.pop("headers", None) or {})
        if refresh_token is not None:
            headers["Cookie"] = f"skyhaul_refresh={refresh_token}"
        if csrf is not None:
            headers["X-CSRF-Token"] = csrf
        return self._post(f"/auth/{action}", headers=headers, **options)


class FleetApi(ApiBase):
    def get_fleet(self, *, query: Query | None = None, **options: Any) -> TestResponse:
        return self._get("/drones", query_string=query, **options)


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


class CommandApi(ApiBase):
    def get(self, command_id: Id, **options: Any) -> TestResponse:
        return self._get(f"/commands/{command_id}", **options)


class MissionApi(ApiBase):
    def list(self, **options: Any) -> TestResponse:
        return self._get("/missions", **options)

    def create(self, body: dict[str, Any], **options: Any) -> TestResponse:
        return self._post("/missions", json=body, **options)

    def get(self, mission_id: Id, **options: Any) -> TestResponse:
        return self._get(f"/missions/{mission_id}", **options)

    def events(self, mission_id: Id, **options: Any) -> TestResponse:
        return self._get(f"/missions/{mission_id}/events", **options)

    def start(self, mission_id: Id, **options: Any) -> TestResponse:
        return self._post(f"/missions/{mission_id}/start", **options)

    def cancel(self, mission_id: Id, **options: Any) -> TestResponse:
        return self._post(f"/missions/{mission_id}/cancel", **options)

    def abort(self, mission_id: Id, body: dict[str, Any], **options: Any) -> TestResponse:
        return self._post(f"/missions/{mission_id}/abort", json=body, **options)


class AlertApi(ApiBase):
    def list(self, *, query: Query | None = None, **options: Any) -> TestResponse:
        return self._get("/alerts", query_string=query, **options)

    def acknowledge(self, alert_id: Id, **options: Any) -> TestResponse:
        return self._post(f"/alerts/{alert_id}/ack", **options)

    def remove(self, alert_id: Id, **options: Any) -> TestResponse:
        return self._delete(f"/alerts/{alert_id}", **options)

    def remove_bulk(self, body: dict[str, Any], **options: Any) -> TestResponse:
        return self._post("/alerts/remove", json=body, **options)


class UserApi(ApiBase):
    def list(self, **options: Any) -> TestResponse:
        return self._get("/users", **options)

    def create(self, body: dict[str, Any], **options: Any) -> TestResponse:
        return self._post("/users", json=body, **options)

    def update(self, user_id: Id, body: dict[str, Any], **options: Any) -> TestResponse:
        return self._patch(f"/users/{user_id}", json=body, **options)


class AuditApi(ApiBase):
    def list(self, *, query: Query | None = None, **options: Any) -> TestResponse:
        return self._get("/audit", query_string=query, **options)


class HealthApi(ApiBase):
    def liveness(self, *, versioned: bool = False) -> TestResponse:
        return self._probe("/healthz", versioned)

    def readiness(self, *, versioned: bool = False) -> TestResponse:
        return self._probe("/readyz", versioned)

    def _probe(self, path: str, versioned: bool) -> TestResponse:
        return self._connection.request("GET", (self.prefix if versioned else "") + path)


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
