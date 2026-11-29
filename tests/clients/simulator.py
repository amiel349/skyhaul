import httpx

from tests.clients.fleet import require_status


class SimulatorClient:
    def __init__(self, connection: httpx.Client) -> None:
        self.connection = connection

    def reset(self, namespace: str) -> None:
        response = self.connection.post("/reset", json={"namespace": namespace})
        if response.status_code == 503:
            # The simulator has advanced the epoch but could not confirm its in-flight send.
            response = self.connection.post("/reset", json={"namespace": namespace})
        require_status(response, 200)

    def spawn(self, namespace: str, home: dict[str, float]) -> str:
        response = self.connection.post(
            "/drones", json={"namespace": namespace, "count": 1, "home": home}
        )
        require_status(response, 201)
        return str(response.json()["drones"][0]["drone_id"])
