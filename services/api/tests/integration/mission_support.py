"""Shared by the mission tests: home, a point north of it, and waits on what the API reports."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from api_support.skyhaul_client import SkyhaulClient

HOME = (32.0, 34.8)


def waypoint(north_m: float, altitude_m: float = 10.0) -> dict[str, float]:
    return {"lat": HOME[0] + north_m / 111_000, "lon": HOME[1], "altitude_m": altitude_m}


def wait_for[T](probe: Callable[[], T | None], what: str, timeout_s: float = 60) -> T:
    deadline = time.monotonic() + timeout_s
    while True:
        value = probe()
        if value:
            return value
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.2)


def wait_landed(client: SkyhaulClient, drone_id: str) -> None:
    """The launch reads LANDED from Redis to decide on ARM: wait for the first heartbeat."""

    def landed() -> bool:
        state = client.drone.get(drone_id).json["state"]
        return bool(state and state["flight_state"] == "LANDED")

    wait_for(landed, f"{drone_id} LANDED in Redis")


def wait_command(client: SkyhaulClient, command_id: str, status: str) -> dict[str, Any]:
    """The command once the drone's reply gave it ``status``."""

    def reached() -> dict[str, Any] | None:
        body: dict[str, Any] = client.command.get(command_id).json
        return body if body["status"] == status else None

    return wait_for(reached, f"command {command_id} {status}")


def wait_state(
    client: SkyhaulClient, mission_id: str, state: str, timeout_s: float = 60
) -> dict[str, Any]:
    def reached() -> dict[str, Any] | None:
        body: dict[str, Any] = client.mission.get(mission_id).json
        return body if body["state"] == state else None

    return wait_for(reached, f"mission {state}", timeout_s)
