"""A drone that really answers: spawned in the simulator, registered through the API."""

from __future__ import annotations

from tests.infra.api.models import Drone
from tests.infra.namespace import demo_center
from tests.infra.skyhaul import Skyhaul

LANDED = "LANDED"


def launch_simulated_drone(skyhaul: Skyhaul, *, timeout: float) -> Drone:
    """Returns the drone once the API shows it landed, so it can take commands.

    The ingestor drops the telemetry of unregistered drones and remembers that for a few
    seconds, so the first state is slow: pass the slow-operation timeout.
    """
    home = demo_center()
    drone_id = skyhaul.sim.spawn(home)
    skyhaul.api.drones.register(drone_id, f"E2E {drone_id}", home)
    return skyhaul.waiter.wait_until(
        lambda: skyhaul.api.drones.get(drone_id),
        lambda drone: drone.state is not None and drone.state.flight_state == LANDED,
        description=f"the first telemetry of {drone_id} (LANDED)",
        timeout=timeout,
    )
