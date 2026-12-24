"""Drones for tests, by intent. A factory is bound to one namespace, so every drone it makes
is removed with that namespace; tests never handle ids, namespaces or timeouts."""

from __future__ import annotations

from collections.abc import Callable
from http import HTTPStatus
from typing import Final

from tests.client.domains.alerts import AlertsApi
from tests.client.domains.drones import DronesApi
from tests.client.models import Alert, Drone, GeoPoint
from tests.infra.drones.fake import FULL_CHARGE_PCT, FakeDrone
from tests.infra.drones.fleet import FakeFleet
from tests.infra.namespace import Namespace, demo_center
from tests.infra.sim.control import ScopedSimulator
from tests.infra.utils.geo import distance_m
from tests.infra.waiting import Waiter

LANDED: Final = "LANDED"
ARMED: Final = "ARMED"
HOVERING: Final = "HOVERING"
LINK_LOST: Final = "LINK_LOST"
LINK_LOSS_S: Final = 600
"""The longest fault the simulator takes: it outlasts any test, and the namespace reset
removes it."""
CRUISE_ALTITUDE_M: Final = 15
AT_HOME_M: Final = 3.0
"""How near its home a drone that came back is: it lands on the point, and positions are
reported without drift."""


class DroneFactory:
    def __init__(
        self,
        namespace: Namespace,
        api: DronesApi,
        alerts: AlertsApi,
        simulator: ScopedSimulator,
        waiter: Waiter,
        *,
        fakes: FakeFleet,
        launch_timeout: float,
    ) -> None:
        """``api`` and ``alerts`` are an admin's. ``launch_timeout`` is the default of
        ``launch`` and the limit of the other slow operations."""
        self._namespace = namespace
        self._api = api
        self._alerts = alerts
        self._simulator = simulator
        self._waiter = waiter
        self._fakes = fakes
        self._launch_timeout = launch_timeout

    def register(self, *, name: str | None = None, home: GeoPoint | None = None) -> Drone:
        """A registered drone that nobody simulates: it never reports or answers."""
        spec = self._namespace.drone_spec(home)
        return self._api.register(spec.id, name or spec.name, spec.home).data

    def fake(
        self,
        *,
        name: str | None = None,
        home: GeoPoint | None = None,
        battery_pct: float = FULL_CHARGE_PCT,
    ) -> FakeDrone:
        """A drone the test plays itself (``fake.py``), returned once the API shows it landed
        with this battery. It is on until its factory closes: with the test, or with the
        suite for ``suite_drones``. What a drone does of its own accord (real flight, the
        battery draining, injected faults) needs ``launch``."""
        drone = self._fakes.power_on(self.register(name=name, home=home), battery_pct)
        self._waiter.wait_until(
            lambda: self._api.get(drone.id).data,
            lambda current: _is_live(current, battery_pct),
            description=f"the first telemetry of the fake {drone.id} ({LANDED})",
        )
        return drone

    def raise_alert(self, drone: FakeDrone, code: str) -> Alert:
        """Have a fake drone raise ``code``, and return the alert the system stored for it:
        a page's alert row is addressed by its id."""
        before = {alert.id for alert in self._alerts.list(drone_id=drone.id).data.items}
        drone.raise_alert(code)
        (raised,) = self._waiter.wait_until(
            lambda: [
                a
                for a in self._alerts.list(drone_id=drone.id).data.items
                if a.code == code and a.id not in before
            ],
            bool,
            description=f"the {code} alert of {drone.id}",
        )
        return raised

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
        assert self._api.send(drone.id, "ARM").status_code == HTTPStatus.ACCEPTED
        self._wait_for_state(drone.id, ARMED)
        takeoff = self._api.send(drone.id, "TAKEOFF", {"altitude_m": altitude_m})
        assert takeoff.status_code == HTTPStatus.ACCEPTED
        self._wait_for_state(drone.id, HOVERING)

    def wait_until_away_from_home(self, drone: Drone, metres: float) -> None:
        """Until a flying drone reports a position at least ``metres`` from its home."""
        self._waiter.wait_until(
            lambda: self._api.get(drone.id).data,
            lambda current: _is_away(current, metres),
            description=f"{drone.id} to be {metres:g} m from home",
            timeout=self._launch_timeout,
        )

    def wait_for_flight[T](
        self, probe: Callable[[], T], condition: Callable[[T], bool], *, description: str
    ) -> T:
        """Until what ``probe`` sees of a flight meets ``condition``, for what has no method
        of its own, such as a marker moving on the map. A flight takes real time, so the
        limit is that of every slow operation."""
        return self._waiter.wait_until(
            probe, condition, description=description, timeout=self._launch_timeout
        )

    def wait_until_landed_at_home(self, drone: Drone) -> None:
        """Until the drone reports that it is on the ground, at its home."""
        self._waiter.wait_until(
            lambda: self._api.get(drone.id).data,
            _is_landed_at_home,
            description=f"{drone.id} to be {LANDED} within {AT_HOME_M:g} m of home",
            timeout=self._launch_timeout,
        )

    def lose_link(self, drone: Drone) -> Alert:
        """Cut a launched drone's radio link through the simulator, and return the LINK_LOST
        alert the system raises for it once its heartbeats stop."""
        self._simulator.lose_link(drone.id, LINK_LOSS_S)
        raised = self._waiter.wait_until(
            lambda: [
                a for a in self._alerts.list(drone_id=drone.id).data.items if a.code == LINK_LOST
            ],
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
        return self._api.register(drone_id, name or f"E2E {drone_id}", where).data.id

    def _wait_until_live(self, drone_id: str, timeout: float | None) -> Drone:
        return self._waiter.wait_until(
            lambda: self._api.get(drone_id).data,
            lambda drone: drone.state is not None and drone.state.flight_state == LANDED,
            description=f"the first telemetry of {drone_id} ({LANDED})",
            timeout=self._launch_timeout if timeout is None else timeout,
        )

    def _wait_for_state(self, drone_id: str, flight_state: str) -> None:
        self._waiter.wait_until(
            lambda: self._api.get(drone_id).data,
            lambda drone: drone.state is not None and drone.state.flight_state == flight_state,
            description=f"{drone_id} to be {flight_state}",
            timeout=self._launch_timeout,
        )


def _is_live(drone: Drone, battery_pct: float) -> bool:
    state = drone.state
    return state is not None and (state.flight_state, state.battery_pct) == (LANDED, battery_pct)


def _metres_from_home(drone: Drone) -> float | None:
    """None until the drone has reported a position."""
    if drone.state is None or drone.state.position is None:
        return None
    return distance_m(drone.home, drone.state.position)


def _is_away(drone: Drone, metres: float) -> bool:
    distance = _metres_from_home(drone)
    return distance is not None and distance >= metres


def _is_landed_at_home(drone: Drone) -> bool:
    distance = _metres_from_home(drone)
    on_the_ground = drone.state is not None and drone.state.flight_state == LANDED
    return on_the_ground and distance is not None and distance <= AT_HOME_M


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
