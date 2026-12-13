"""One Skyhaul client per caller, sharing its credentials and cookies across domains."""

from dataclasses import dataclass, field
from typing import Any

from flask import Flask
from skyhaul_fleet_core.models import User
from werkzeug.test import TestResponse

from api_support.base import ApiConnection
from api_support.domains.alerts import AlertApi
from api_support.domains.audit import AuditApi
from api_support.domains.auth import AuthApi
from api_support.domains.commands import CommandApi
from api_support.domains.drones import DroneApi
from api_support.domains.feedback import FeedbackApi
from api_support.domains.fleet import FleetApi
from api_support.domains.health import HealthApi
from api_support.domains.logs import LogApi
from api_support.domains.missions import MissionApi
from api_support.domains.probes import TestEndpoints
from api_support.domains.sandbox import SandboxApi
from api_support.domains.users import UserApi


class SkyhaulClient:
    def __init__(self, app: Flask, *, token: str | None = None, use_cookies: bool = True) -> None:
        self._app = app
        self._use_cookies = use_cookies
        self._connection = ApiConnection(app, token=token, use_cookies=use_cookies)
        self.auth = AuthApi(self._connection)
        self.fleet = FleetApi(self._connection)
        self.drone = DroneApi(self._connection)
        self.command = CommandApi(self._connection)
        self.mission = MissionApi(self._connection)
        self.alert = AlertApi(self._connection)
        self.user = UserApi(self._connection)
        self.audit = AuditApi(self._connection)
        self.logs = LogApi(self._connection)
        self.sandbox = SandboxApi(self._connection)
        self.feedback = FeedbackApi(self._connection)
        self.health = HealthApi(self._connection)
        self.test_endpoints = TestEndpoints(self._connection)

    def with_token(self, token: str) -> "SkyhaulClient":
        return SkyhaulClient(self._app, token=token, use_cookies=self._use_cookies)

    def independent(self) -> "SkyhaulClient":
        """Create a separate transport for another thread using the same bearer token."""
        return SkyhaulClient(self._app, token=self._connection.token, use_cookies=self._use_cookies)

    def sign_in(self, email: str, password: str) -> None:
        response = self.auth.login(email, password)
        assert response.status_code == 200, f"Sign-in failed with HTTP {response.status_code}"
        self._connection.token = response.get_json()["access_token"]

    def probe_route(self, method: str, path: str, **options: Any) -> TestResponse:
        """Exercise routes discovered dynamically by the authorization matrix."""
        return self._connection.request(method, path, **options)


@dataclass(frozen=True)
class Actor:
    user: User
    client: SkyhaulClient = field(repr=False)
