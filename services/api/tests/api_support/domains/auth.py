from typing import Any

from werkzeug.test import TestResponse

from api_support.base import ApiBase


class AuthApi(ApiBase):
    def login(self, email: str, password: str, **options: Any) -> TestResponse:
        return self._post("/auth/login", json={"email": email, "password": password}, **options)

    def start_visitor(self, **options: Any) -> TestResponse:
        """``POST /auth/visitor`` with the JSON body ``{}`` unless ``json`` or ``data`` is given."""
        if "data" not in options and "json" not in options:
            options["json"] = {}
        return self._post("/auth/visitor", **options)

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
