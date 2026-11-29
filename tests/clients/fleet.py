"""Domain clients for the deployed API. One transport and cookie jar per caller."""

from dataclasses import dataclass, field
from typing import Any

import httpx


@dataclass(frozen=True)
class Credentials:
    email: str = field(repr=False)
    password: str = field(repr=False)

    def body(self) -> dict[str, str]:
        return {"email": self.email, "password": self.password}


def require_status(response: httpx.Response, expected: int) -> None:
    if response.status_code != expected:
        raise RuntimeError(
            f"{response.request.method} {response.request.url.path} returned "
            f"HTTP {response.status_code}, expected {expected}"
        )


class AuthApi:
    def __init__(self, connection: httpx.Client) -> None:
        self.connection = connection

    def login(self, credentials: Credentials) -> httpx.Response:
        return self.connection.post("auth/login", json=credentials.body())


class DroneApi:
    def __init__(self, connection: httpx.Client) -> None:
        self.connection = connection

    def register(self, drone_id: str, home: dict[str, float]) -> httpx.Response:
        return self.connection.post("drones", json={"id": drone_id, "name": drone_id, "home": home})

    def send(self, drone_id: str, kind: str, payload: dict[str, float]) -> httpx.Response:
        return self.connection.post(
            f"drones/{drone_id}/commands", json={"type": kind, "payload": payload}
        )

    def remove(self, drone_id: str) -> httpx.Response:
        return self.connection.delete(f"drones/{drone_id}")


class UserApi:
    def __init__(self, connection: httpx.Client) -> None:
        self.connection = connection

    def create_dispatcher(self, credentials: Credentials) -> httpx.Response:
        return self.connection.post("users", json={**credentials.body(), "role": "dispatcher"})

    def deactivate(self, user_id: str) -> httpx.Response:
        return self.connection.patch(f"users/{user_id}", json={"is_active": False})


class FleetClient:
    def __init__(self, connection: httpx.Client) -> None:
        self.auth = AuthApi(connection)
        self.drone = DroneApi(connection)
        self.user = UserApi(connection)
        self._connection = connection

    def sign_in(self, credentials: Credentials) -> None:
        response = self.auth.login(credentials)
        require_status(response, 200)
        data: dict[str, Any] = response.json()
        self._connection.headers["Authorization"] = f"Bearer {data['access_token']}"
