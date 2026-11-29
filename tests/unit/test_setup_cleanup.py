from unittest.mock import patch

import httpx
import pytest

from tests.clients.events import FleetEvents
from tests.clients.fleet import FleetClient
from tests.clients.simulator import SimulatorClient
from tests.fixtures.drones import hovering_flight


def test_socket_setup_failure_resets_namespace_and_removes_registration() -> None:
    calls = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        status = 200 if request.url.path == "/reset" else 201
        if request.method == "DELETE":
            status = 204
        return httpx.Response(status)

    with (
        httpx.Client(
            base_url="http://fixture.invalid", transport=httpx.MockTransport(respond)
        ) as http,
        patch.object(FleetEvents, "connect", side_effect=ConnectionError("socket offline")),
        pytest.raises(ConnectionError, match="socket offline"),
        hovering_flight("example", FleetClient(http), SimulatorClient(http), "", ""),
    ):
        pytest.fail("Setup should fail before yielding a drone")

    assert calls == [
        ("POST", "/reset"),
        ("POST", "/drones"),
        ("POST", "/reset"),
        ("DELETE", "/drones/example-d001"),
    ]
