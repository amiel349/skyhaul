"""The simulator's test-only control API (services/drone_sim/openapi.yaml), as E2E uses it: on
the shared client's ``SimulatorApi``, with a reset that asks again until it is confirmed."""

from __future__ import annotations

from tests.client.domains.simulator import RESET_UNCONFIRMED, SimulatorApi
from tests.client.models import GeoPoint
from tests.client.transport import ApiError, HttpTransport
from tests.infra.waiting import Waiter


class SimulatorControl:
    def __init__(self, transport: HttpTransport, waiter: Waiter) -> None:
        self._api = SimulatorApi(transport)
        self._waiter = waiter

    def spawn(self, namespace: str, home: GeoPoint) -> str:
        """One landed drone at ``home``; returns its id."""
        (drone_id,) = self._api.spawn(namespace, home=home)
        return drone_id

    def lose_link(self, drone_id: str, duration_s: float) -> None:
        """The drone publishes nothing and drops commands for ``duration_s``."""
        self._api.add_fault(drone_id, "LINK_LOSS", duration_s=duration_s)

    def reset(self, namespace: str) -> None:
        """Remove the namespace's drones, jobs and faults, and fence its queued messages."""
        self._waiter.wait_until(
            lambda: self._try_reset(namespace),
            bool,
            description=f"the simulator to confirm the reset of {namespace}",
        )

    def _try_reset(self, namespace: str) -> bool:
        try:
            self._api.reset(namespace)
        except ApiError as exc:
            if exc.code != RESET_UNCONFIRMED:  # that one means: reset done, ask again (ADR 0009)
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
