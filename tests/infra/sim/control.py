"""The simulator's test-only control API (services/drone_sim/openapi.yaml)."""

from __future__ import annotations

from typing import Final

from tests.infra.api.models import ApiModel, GeoPoint
from tests.infra.api.transport import ApiError, HttpTransport
from tests.infra.waiting import Waiter

UNCONFIRMED: Final = "reset_unconfirmed"


class _SpawnedDrone(ApiModel):
    drone_id: str


class _Spawned(ApiModel):
    drones: tuple[_SpawnedDrone, ...]


class SimulatorControl:
    def __init__(self, transport: HttpTransport, waiter: Waiter) -> None:
        self._transport = transport
        self._waiter = waiter

    def spawn(self, namespace: str, home: GeoPoint) -> str:
        """One landed drone at ``home``; returns its id."""
        body = {"namespace": namespace, "count": 1, "home": home.model_dump()}
        answer = self._transport.request("POST", "/drones", expect=201, body=body)
        return _Spawned.model_validate(answer).drones[0].drone_id

    def lose_link(self, drone_id: str, duration_s: float) -> None:
        """The drone publishes nothing and drops commands for ``duration_s``."""
        body = {"kind": "LINK_LOSS", "duration_s": duration_s}
        self._transport.request("POST", f"/drones/{drone_id}/faults", expect=201, body=body)

    def reset(self, namespace: str) -> None:
        """Remove the namespace's drones, jobs and faults, and fence its queued messages."""
        self._waiter.wait_until(
            lambda: self._try_reset(namespace),
            bool,
            description=f"the simulator to confirm the reset of {namespace}",
        )

    def _try_reset(self, namespace: str) -> bool:
        try:
            self._transport.request("POST", "/reset", expect=200, body={"namespace": namespace})
        except ApiError as exc:
            if exc.code != UNCONFIRMED:  # that one means: reset done, ask again (ADR 0009)
                raise
            return False
        return True


class ScopedSimulator:
    """The simulator as one test sees it: only its own namespace."""

    def __init__(self, control: SimulatorControl, namespace: str) -> None:
        self._control = control
        self._namespace = namespace

    def spawn(self, home: GeoPoint) -> str:
        return self._control.spawn(self._namespace, home)

    def lose_link(self, drone_id: str, duration_s: float) -> None:
        if not drone_id.startswith(f"{self._namespace}-"):
            raise ValueError(f"{drone_id} is not a drone of the namespace {self._namespace}")
        self._control.lose_link(drone_id, duration_s)
