"""Shared Flask transport for the test client and all its API domains."""

from typing import Any
from uuid import UUID

from flask import Flask
from flask.testing import FlaskClient
from werkzeug.test import TestResponse

Id = str | UUID
Query = dict[str, str | int]


class ApiConnection:
    def __init__(self, app: Flask, *, token: str | None, use_cookies: bool) -> None:
        self.client: FlaskClient = app.test_client(use_cookies=use_cookies)
        self.token = token

    def request(self, method: str, path: str, **options: Any) -> TestResponse:
        headers = options.pop("headers", None) or {}
        defaults = {} if self.token is None else {"Authorization": f"Bearer {self.token}"}
        return self.client.open(path, method=method, headers=defaults | headers, **options)


class ApiBase:
    prefix = "/api/v1"

    def __init__(self, connection: ApiConnection) -> None:
        self._connection = connection

    def _get(self, path: str, **options: Any) -> TestResponse:
        return self._connection.request("GET", self.prefix + path, **options)

    def _post(self, path: str, **options: Any) -> TestResponse:
        return self._connection.request("POST", self.prefix + path, **options)

    def _put(self, path: str, **options: Any) -> TestResponse:
        return self._connection.request("PUT", self.prefix + path, **options)

    def _patch(self, path: str, **options: Any) -> TestResponse:
        return self._connection.request("PATCH", self.prefix + path, **options)

    def _delete(self, path: str, **options: Any) -> TestResponse:
        return self._connection.request("DELETE", self.prefix + path, **options)
