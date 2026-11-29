import json
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path

from tests.clients.events import FleetEvents
from tests.clients.fleet import FleetClient, require_status
from tests.clients.simulator import SimulatorClient

AREA = Path(__file__).resolve().parents[2] / "contracts/geo/demo-area.v1.json"


@dataclass
class Flight:
    id: str
    home: dict[str, float]
    client: FleetClient
    events: FleetEvents

    def send(self, kind: str, **payload: float) -> None:
        response = self.client.drone.send(self.id, kind, payload)
        require_status(response, 202)
        command_id = response.json()["id"]
        reply = self.events.wait(
            "command.updated",
            lambda e: e["id"] == command_id and e["status"] not in {"PENDING", "SENT"},
            f"{kind} reply for {command_id}",
        )
        if reply["status"] != "ACKED":
            raise RuntimeError(f"{kind} {command_id} settled as {reply['status']}")

    @property
    def target_lat(self) -> float:
        return round(self.home["lat"] + 0.001, 4)

    def go_north(self) -> None:
        self.send("GOTO", lat=self.target_lat, lon=self.home["lon"], altitude_m=6, speed_mps=16)


@contextmanager
def hovering_flight(
    namespace: str, admin: FleetClient, sim: SimulatorClient, url: str, token: str
) -> Iterator[Flight]:
    home = json.loads(AREA.read_text())["center"]
    drone_id = f"{namespace}-d001"
    events = FleetEvents(drone_id)

    def remove_registration() -> None:
        require_status(admin.drone.remove(drone_id), 204)

    with ExitStack() as cleanup:
        sim.reset(namespace)
        require_status(admin.drone.register(drone_id, home), 201)
        cleanup.callback(remove_registration)
        cleanup.callback(sim.reset, namespace)
        cleanup.callback(events.close)
        events.connect(url, token)
        if sim.spawn(namespace, home) != drone_id:
            raise RuntimeError(f"Simulator returned an unexpected ID for {namespace}")
        flight = Flight(drone_id, home, admin, events)
        events.wait("drone.state", lambda e: e["state"]["flight_state"] == "LANDED", "LANDED")
        flight.send("ARM")
        flight.send("TAKEOFF", altitude_m=6)
        events.wait("drone.state", lambda e: e["state"]["flight_state"] == "HOVERING", "HOVERING")
        yield flight
