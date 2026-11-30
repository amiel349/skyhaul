"""Drones for tests, by intent. A factory is bound to one namespace, so every drone it makes
is removed with that namespace; tests never handle ids, namespaces or timeouts."""

from __future__ import annotations

from typing import Final

from tests.infra.api.domains.drones import DronesApi
from tests.infra.api.models import Drone, GeoPoint
from tests.infra.namespace import Namespace, demo_center
from tests.infra.sim.control import ScopedSimulator
from tests.infra.waiting import Waiter

LANDED: Final = "LANDED"


class DroneFactory:
    def __init__(
        self,
        namespace: Namespace,
        api: DronesApi,
        simulator: ScopedSimulator,
        waiter: Waiter,
        *,
        launch_timeout: float,
    ) -> None:
        """``api`` registers (an admin's). ``launch_timeout`` is the default of ``launch``."""
        self._namespace = namespace
        self._api = api
        self._simulator = simulator
        self._waiter = waiter
        self._launch_timeout = launch_timeout

    def register(self, *, name: str | None = None, home: GeoPoint | None = None) -> Drone:
        """A registered drone that nobody simulates: it never reports or answers."""
        spec = self._namespace.drone_spec(home)
        return self._api.register(spec.id, name or spec.name, spec.home)

    def launch(
        self,
        *,
        name: str | None = None,
        home: GeoPoint | None = None,
        timeout: float | None = None,
    ) -> Drone:
        """A simulated drone, returned once it is live: the API shows it landed, so it takes
        commands.

        The ingestor drops the telemetry of unregistered drones and remembers that for a few
        seconds, so the first state is slow: the default timeout is the slow-operation one.
        """
        where = home or demo_center()
        drone_id = self._simulator.spawn(where)
        self._api.register(drone_id, name or f"E2E {drone_id}", where)
        return self._waiter.wait_until(
            lambda: self._api.get(drone_id),
            lambda drone: drone.state is not None and drone.state.flight_state == LANDED,
            description=f"the first telemetry of {drone_id} ({LANDED})",
            timeout=self._launch_timeout if timeout is None else timeout,
        )
