import pytest

from tests.clients.events import FleetEvents


def test_foreign_telemetry_cannot_fill_the_owned_inbox() -> None:
    events = FleetEvents("example-d001")
    receive = events._handler("drone.state")
    for _ in range(256):
        receive({"drone_id": "another-d001"})
    receive({"drone_id": "example-d001", "state": "first"})

    assert events.wait("drone.state", lambda event: True, "owned state")["state"] == "first"


def test_disconnect_wakes_waiter_with_resource_id() -> None:
    events = FleetEvents("example-d001")
    events._disconnected()

    with pytest.raises(RuntimeError, match="example-d001: fleet socket disconnected"):
        events.wait("drone.state", lambda event: True, "owned state")
