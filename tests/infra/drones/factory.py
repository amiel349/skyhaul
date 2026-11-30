"""Drones for tests, by intent. A factory is bound to one namespace, so every drone it makes
is removed with that namespace; tests never handle ids, namespaces or timeouts."""

from __future__ import annotations

from typing import Final

from tests.infra.api.domains.alerts import AlertsApi
from tests.infra.api.domains.drones import DronesApi
from tests.infra.api.models import Alert, Drone, GeoPoint
from tests.infra.namespace import Namespace, demo_center
from tests.infra.sim.control import ScopedSimulator
from tests.infra.waiting import Waiter

LANDED: Final = "LANDED"
ARMED: Final = "ARMED"
HOVERING: Final = "HOVERING"
LINK_LOST: Final = "LINK_LOST"
LINK_LOSS_S: Final = 600
"""The longest fault the simulator takes: it outlasts any test, and the namespace reset
removes it."""
CRUISE_ALTITUDE_M: Final = 15


class DroneFactory:
    def __init__(
        self,
        namespace: Namespace,
        api: DronesApi,
        alerts: AlertsApi,
        simulator: ScopedSimulator,
        waiter: Waiter,
        *,
        launch_timeout: float,
    ) -> None:
        """``api`` and ``alerts`` are an admin's. ``launch_timeout`` is the default of
        ``launch`` and the limit of the other slow operations."""
        self._namespace = namespace
        self._api = api
        self._alerts = alerts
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
        return self._wait_until_live(self._spawn(name, home), timeout)

    def reserve(self, size: int) -> DroneReserve:
        """``size`` launched drones for the tests of a suite that change their drone: each
        takes one of its own. They are launched together, so the slow first telemetry is
        waited for once."""
        return DroneReserve(self, self._launch_together(size))

    def take_off(self, drone: Drone, *, altitude_m: float = CRUISE_ALTITUDE_M) -> None:
        """Arm a landed drone and take it off, returning once it hovers."""
        self._api.send(drone.id, "ARM")
        self._wait_for_state(drone.id, ARMED)
        self._api.send(drone.id, "TAKEOFF", {"altitude_m": altitude_m})
        self._wait_for_state(drone.id, HOVERING)

    def lose_link(self, drone: Drone) -> Alert:
        """Cut a launched drone's radio link through the simulator, and return the LINK_LOST
        alert the system raises for it once its heartbeats stop."""
        self._simulator.lose_link(drone.id, LINK_LOSS_S)
        raised = self._waiter.wait_until(
            lambda: [a for a in self._alerts.list(drone_id=drone.id) if a.code == LINK_LOST],
            bool,
            description=f"the {LINK_LOST} alert of {drone.id}",
            timeout=self._launch_timeout,
        )
        return raised[0]

    def _launch_together(self, count: int) -> list[Drone]:
        spawned = [self._spawn(None, None) for _ in range(count)]
        return [self._wait_until_live(drone_id, None) for drone_id in spawned]

    def _spawn(self, name: str | None, home: GeoPoint | None) -> str:
        """Spawned in the simulator and registered; its telemetry may not be in yet."""
        where = home or demo_center()
        drone_id = self._simulator.spawn(where)
        self._api.register(drone_id, name or f"E2E {drone_id}", where)
        return drone_id

    def _wait_until_live(self, drone_id: str, timeout: float | None) -> Drone:
        return self._waiter.wait_until(
            lambda: self._api.get(drone_id),
            lambda drone: drone.state is not None and drone.state.flight_state == LANDED,
            description=f"the first telemetry of {drone_id} ({LANDED})",
            timeout=self._launch_timeout if timeout is None else timeout,
        )

    def _wait_for_state(self, drone_id: str, flight_state: str) -> None:
        self._waiter.wait_until(
            lambda: self._api.get(drone_id),
            lambda drone: drone.state is not None and drone.state.flight_state == flight_state,
            description=f"{drone_id} to be {flight_state}",
            timeout=self._launch_timeout,
        )


class DroneReserve:
    """Launched, landed drones of a suite, each given out once. So no test sees what another
    did to its drone, in any order. A rerun takes a fresh one too: when the reserve is
    empty, another is launched."""

    def __init__(self, drones: DroneFactory, ready: list[Drone]) -> None:
        self._drones = drones
        self._ready = ready

    def take(self) -> Drone:
        """A drone nobody has used."""
        return self._ready.pop(0) if self._ready else self._drones.launch()

    def lose_link(self, drone: Drone) -> Alert:
        """As ``DroneFactory.lose_link``, for a drone of this reserve: it lives in the
        suite's namespace, which the test's own simulator access does not reach."""
        return self._drones.lose_link(drone)
