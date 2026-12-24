"""The simulator's control API (services/drone_sim/openapi.yaml, ADR 0009) over HTTP: the
simulator runs in process on a real RabbitMQ and is called with the shared client. What drones
publish is read from the broker."""

import json
import logging
import time
from collections.abc import Callable
from http import HTTPStatus
from typing import Any

import pytest
from sim_support.command_client import CommandClient, Received
from sim_support.messages import minimal_command_payload
from skyhaul_contracts import MessageType

from tests.client.domains.simulator import NO_SUCH_ROUTE
from tests.client.models import GeoPoint
from tests.client.refusal import refused
from tests.client.route import Route
from tests.client.routes import (
    SIMULATOR_DELETE_DRONE,
    SIMULATOR_GET_DRONE,
    SIMULATOR_GET_STATS,
    SIMULATOR_HEALTHZ,
    SIMULATOR_LIST_DRONES,
    SIMULATOR_RESET_NAMESPACE,
    SIMULATOR_SPAWN_DRONES,
)

from .conftest import SEEDED, Served, production_log

pytestmark = pytest.mark.integration

UNAUTHORIZED = {"error": "unauthorized", "detail": "a valid bearer token is required"}
WAIT_S = 10.0

# --- access ----------------------------------------------------------------------------

OPERATIONS: list[tuple[Route, dict[str, object] | None, dict[str, str]]] = [
    (SIMULATOR_SPAWN_DRONES, {"namespace": "{ns}", "count": 1}, {}),
    (SIMULATOR_LIST_DRONES, None, {}),
    (SIMULATOR_GET_DRONE, None, {"drone_id": "{ns}-d001"}),
    (SIMULATOR_GET_DRONE, None, {"drone_id": "{ns}-d999"}),
    (SIMULATOR_DELETE_DRONE, None, {"drone_id": "{ns}-d001"}),
    (SIMULATOR_RESET_NAMESPACE, {"namespace": "{ns}"}, {}),
    (SIMULATOR_GET_STATS, None, {}),
    (NO_SUCH_ROUTE, None, {}),
]


def _fill(value: Any, namespace: str) -> Any:
    return json.loads(json.dumps(value).replace("{ns}", namespace))


@pytest.mark.parametrize(
    "authorization",
    ["none", "", "Bearer", "Bearer wrong", "Basic {token}", "Bearer {token}x"],
)
@pytest.mark.parametrize(
    ("route", "body", "params"),
    OPERATIONS,
    ids=[
        "spawn",
        "list",
        "get",
        "get-missing",
        "delete",
        "reset",
        "stats",
        "no-such-route",
    ],
)
def test_no_or_wrong_token_gets_401_changes_nothing_and_never_logs_the_token(
    simulator: Served,
    namespace: Callable[..., str],
    caplog: pytest.LogCaptureFixture,
    authorization: str,
    route: Route,
    body: dict[str, object] | None,
    params: dict[str, str],
) -> None:
    ns, token = namespace(), simulator.config.control_token
    simulator.api().spawn(ns)
    sent = None if authorization == "none" else authorization.format(token=token)
    watched = [token, UNAUTHORIZED["detail"]]

    with caplog.at_level(logging.DEBUG):
        answer = simulator.api(None).attempt(
            route, _fill(body, ns), authorization=sent, watch=watched, **_fill(params, ns)
        )

    assert (answer.status, answer.error, answer.keys) == (
        HTTPStatus.UNAUTHORIZED,
        "unauthorized",
        set(UNAUTHORIZED),
    )
    assert answer.mentioned == {UNAUTHORIZED["detail"]}  # and never the token
    assert [drone.drone_id for drone in simulator.api().drones(ns)] == [f"{ns}-d001"]
    assert simulator.api().reset(ns).epoch == 1  # no reset happened before this one
    logged = production_log(caplog.records)
    assert "skyhaul_drone_sim" in logged  # the request was logged
    assert token not in logged
    assert "authorization" not in logged.lower()


# --- health and stats ------------------------------------------------------------------


def test_healthz_is_200_ok_without_a_token_while_every_part_runs(simulator: Served) -> None:
    answer = simulator.api(None).attempt(SIMULATOR_HEALTHZ)

    assert (answer.status, answer.state, answer.keys) == (HTTPStatus.OK, "ok", {"status"})


def test_healthz_is_503_degraded_while_the_broker_cannot_be_reached(
    simulator_without_a_broker: Served,
) -> None:
    answer = simulator_without_a_broker.api(None).attempt(SIMULATOR_HEALTHZ)

    assert (answer.status, answer.state, answer.keys) == (
        HTTPStatus.SERVICE_UNAVAILABLE,
        "degraded",
        {"status"},
    )


def test_stats_count_commands_for_unknown_drones_and_have_every_counter(
    simulator: Served, namespace: Callable[..., str], listener: CommandClient
) -> None:
    api = simulator.api()
    before = api.stats()
    unknown = f"{namespace()}-d042"

    for _ in range(3):
        listener.send(MessageType.ARM, unknown, minimal_command_payload("ARM"))
    deadline = time.monotonic() + WAIT_S
    while api.stats().unknown_drone_commands < before.unknown_drone_commands + 3:
        assert time.monotonic() < deadline, "the simulator never counted the three commands"
        time.sleep(0.05)
    after = api.stats()

    assert after.unknown_drone_commands == before.unknown_drone_commands + 3
    assert set(after.model_dump()) == {
        "outbox_depth",
        "published",
        "dropped_stale",
        "encode_errors",
        "unknown_drone_commands",
        "nacks_by_reason",
        "codec_rejects",
    }
    assert after.nacks_by_reason["INVALID_STATE"] == before.nacks_by_reason["INVALID_STATE"]


# --- spawn and state -------------------------------------------------------------------

SEEDED_NAMESPACE = SEEDED.split("-", 1)[0]


@pytest.mark.parametrize(
    "body",
    [
        {"namespace": SEEDED_NAMESPACE, "count": 0},
        {"namespace": SEEDED_NAMESPACE, "count": 101},
        {"namespace": SEEDED_NAMESPACE, "count": 1, "battery_pct": -1},
        {"namespace": SEEDED_NAMESPACE, "count": 1, "battery_pct": 100.5},
        {"namespace": "W1", "count": 1},
        {"namespace": "w-1", "count": 1},
        {"namespace": "a" * 17, "count": 1},
    ],
)
def test_existing_ids_get_409_and_out_of_range_values_get_400(
    simulator: Served, body: dict[str, object]
) -> None:
    api = simulator.api()

    with refused(HTTPStatus.CONFLICT, "conflict"):
        api.spawn(SEEDED_NAMESPACE, count=2)  # its d001 was seeded at startup
    invalid = simulator.api(None).attempt(
        SIMULATOR_SPAWN_DRONES, body, authorization=f"Bearer {simulator.config.control_token}"
    )

    assert (invalid.status, invalid.keys) == (HTTPStatus.BAD_REQUEST, {"error", "detail"})
    assert [drone.drone_id for drone in api.drones(SEEDED_NAMESPACE)] == [SEEDED]


def test_listing_a_namespace_shows_only_its_drones_with_their_state(
    simulator: Served, namespace: Callable[..., str]
) -> None:
    api, ns = simulator.api(), namespace("l")
    api.spawn(ns, count=2)
    api.spawn(f"{ns}x")
    api.spawn(f"{ns}1")
    api.spawn(f"{ns}10")

    drones = api.drones(ns)

    assert [drone.drone_id for drone in drones] == [f"{ns}-d001", f"{ns}-d002"]
    assert [drone.drone_id for drone in api.drones(f"{ns}1")] == [f"{ns}1-d001"]  # never 10's
    home = {"lat": simulator.config.home_lat, "lon": simulator.config.home_lon}
    assert drones[0].model_dump() == {
        "drone_id": f"{ns}-d001",
        "state": "LANDED",
        "armed": False,
        "pos": {**home, "altitude_m": 0.0},
        "battery_pct": 100.0,
        "mission": None,
        "faults": (),
    }


def test_getting_a_drone_shows_its_state_and_jobs_and_an_unknown_id_is_404(
    simulator_on_a_fake_clock: Served, namespace: Callable[..., str]
) -> None:
    api, ns = simulator_on_a_fake_clock.api(), namespace()
    api.spawn(ns, battery_pct=80, home=GeoPoint(lat=10.0, lon=20.0))

    drone = api.drone(f"{ns}-d001")

    assert drone.pos.model_dump() == {"lat": 10.0, "lon": 20.0, "altitude_m": 0.0}
    assert (drone.battery_pct, drone.target, drone.cruise_mps) == (80.0, None, 10.0)
    # The clock has not moved since the spawn: each job is due one period from now.
    assert [job.model_dump() for job in drone.jobs] == [
        {"type": "HEARTBEAT", "period_s": 1.0, "next_due_in_s": 1.0},
        {"type": "BATTERY", "period_s": 5.0, "next_due_in_s": 5.0},
    ]
    with refused(HTTPStatus.NOT_FOUND):
        api.drone(f"{ns}-d002")


def test_deleting_a_drone_removes_it_and_stops_its_telemetry_and_an_unknown_id_is_404(
    simulator: Served, namespace: Callable[..., str], listener: CommandClient
) -> None:
    api, ns = simulator.api(), namespace()
    first, second = api.spawn(ns, count=2)
    listener.watch(first)
    listener.watch(second)
    listener.pump(0.2)  # what the broker delivered before the delete counts as before it
    deleted = len(listener.received)

    api.remove(first)
    with refused(HTTPStatus.NOT_FOUND):
        api.remove(first)

    assert [drone.drone_id for drone in api.drones(ns)] == [second]
    # The publisher sends in order, so a message of the removed drone that was queued before
    # the delete arrives before the other drone's second heartbeat after it.
    after = _heartbeats(listener, second, since=deleted, count=4)
    fence = [index for index, item in enumerate(after) if _is_heartbeat(item, second)][1]
    assert all(item.message.drone_id == second for item in after[fence:])


def _is_heartbeat(item: Received, drone_id: str) -> bool:
    return item.message.drone_id == drone_id and item.message.type is MessageType.HEARTBEAT


def _heartbeats(
    listener: CommandClient, drone_id: str, *, since: int, count: int
) -> list[Received]:
    """What arrived after ``since`` once ``count`` heartbeats of ``drone_id`` are among it."""
    deadline = time.monotonic() + WAIT_S
    while sum(_is_heartbeat(item, drone_id) for item in listener.received[since:]) < count:
        assert time.monotonic() < deadline, f"{drone_id} sent fewer than {count} heartbeats"
        listener.pump(0.1)
    return listener.received[since:]


# --- reset -----------------------------------------------------------------------------


def test_reset_removes_the_namespace_only_and_spawning_starts_again_from_d001(
    simulator: Served, namespace: Callable[..., str]
) -> None:
    api, ns, other = simulator.api(), namespace(), namespace()
    api.spawn(ns, count=3)
    api.spawn(other)

    result = api.reset(ns)

    assert result.model_dump() == {
        "namespace": ns,
        "drones_removed": 3,
        "jobs_removed": 6,
        "epoch": 1,
    }
    assert api.drones(ns) == ()
    assert [drone.drone_id for drone in api.drones(other)] == [f"{other}-d001"]
    assert api.spawn(ns) == (f"{ns}-d001",)


@pytest.mark.parametrize("body", [{}, {"namespace": "*"}, {"namespace": ""}, {"namespace": None}])
def test_an_empty_namespace_resets_twice_and_a_missing_or_wildcard_one_is_400(
    simulator: Served, namespace: Callable[..., str], body: dict[str, object]
) -> None:
    api, ns = simulator.api(), namespace()

    first, second = api.reset(ns), api.reset(ns)
    invalid = simulator.api(None).attempt(
        SIMULATOR_RESET_NAMESPACE, body, authorization=f"Bearer {simulator.config.control_token}"
    )

    assert (first.epoch, second.epoch) == (1, 2)
    assert (invalid.status, invalid.keys) == (HTTPStatus.BAD_REQUEST, {"error", "detail"})
