"""Missions and alerts against real Postgres, Redis and RabbitMQ, with the ingestor (a thread)
and the simulator (a subprocess) as the drones (#28). One behavior test per acceptance
criterion; the transition table and the link-loss detector are unit tests.

Deferred to #19 (light test mode): a heartbeat flap near the threshold, clock skew, alert
dedup under redelivery storms, a late MISSION_STATUS after FAILED, the watchdog with 200
drones, the 60 s dispatch timeout end to end (covered on Postgres in the ingestor tests).
"""

from __future__ import annotations

import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from typing import Any

import pika
import pytest
import redis
from api_support.skyhaul_client import Actor, SkyhaulClient
from flask import Flask
from sim_support.control_client import ControlClient
from skyhaul_api.config import Config
from skyhaul_api.errors import ApiError
from skyhaul_api.missions import service
from skyhaul_api.tenancy import principal_for
from skyhaul_contracts.codec import Codec
from skyhaul_contracts.topology import COMMAND_EXCHANGE, TELEMETRY_EXCHANGE
from skyhaul_contracts.types import MessageType
from skyhaul_contracts.v1 import AlertPayload
from skyhaul_fleet_core.keys import EVENTS_CHANNEL
from skyhaul_fleet_core.models import (
    Alert,
    AuditEntry,
    Command,
    Drone,
    Mission,
    Role,
    Telemetry,
    User,
)
from skyhaul_ingestor.config import IngestorConfig
from skyhaul_ingestor.consumer import run
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from .conftest import AMQP_USER, Stack

pytestmark = [pytest.mark.integration, pytest.mark.timeout(180)]

NAMESPACE = f"m{secrets.token_hex(3)}"
FLYER = f"{NAMESPACE}-d001"  # flies a short mission to COMPLETED
ABORTER = f"{NAMESPACE}-d002"  # flies a long mission, then is told to LAND
RACER = f"{NAMESPACE}-d003"  # N concurrent launches
REFUSER = f"{NAMESPACE}-d004"  # its ARM is NACKed by an injected fault
PLANNER = f"{NAMESPACE}-d005"  # plan, start, cancel; nothing flies
MUTE = f"{NAMESPACE}-d006"  # flies a long mission while its link is cut
REMOVER = f"{NAMESPACE}-d007"  # names, renames and removes missions; a delete races a start
LIVER = f"{NAMESPACE}-d008"  # holds a live mission that cannot be removed
REDIRECTER = f"{NAMESPACE}-d009"  # flies a long mission, then is sent elsewhere (#272)
LAUNCHER = f"{NAMESPACE}-d010"  # flown from the ground with one fly-to (#273)
GROUNDED = f"{NAMESPACE}-d011"  # its fly-to is refused at ARM
AIRBORNE = f"{NAMESPACE}-d012"  # already flying: a fly-to is 409
UNSENT = f"{NAMESPACE}-d013"  # a row only, no simulator: its START_MISSION is returned
HOME = (32.0, 34.8)


@pytest.fixture(scope="module")
def sim(stack: Stack, tmp_path_factory: pytest.TempPathFactory) -> Iterator[ControlClient]:
    """Registers the drones, then runs the ingestor and the simulator for the module."""
    drones = [
        *(FLYER, ABORTER, RACER, REFUSER, PLANNER, MUTE, REMOVER, LIVER, REDIRECTER),
        *(LAUNCHER, GROUNDED, AIRBORNE),
    ]
    engine = create_engine(stack.database_url)
    with Session(engine) as session, session.begin():
        for drone_id in drones:
            session.add(Drone(id=drone_id, name="Test drone", home_lat=HOME[0], home_lon=HOME[1]))
    engine.dispose()

    tmp = tmp_path_factory.mktemp("missions")
    config = IngestorConfig(
        database_url=stack.ingestor_database_url,
        redis_url=stack.redis_url,
        rabbitmq_host=stack.amqp_host,
        rabbitmq_port=stack.amqp_port,
        rabbitmq_user=AMQP_USER,
        rabbitmq_password=stack.amqp_password,
        alive_file=str(tmp / "alive"),
    )
    stop = threading.Event()
    ingestor = threading.Thread(target=run, args=(config, stop), name="ingestor", daemon=True)
    ingestor.start()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    control = ControlClient(f"http://127.0.0.1:{port}", secrets.token_hex(32))
    env = {
        "PATH": os.environ.get("PATH", ""),
        "RABBITMQ_HOST": stack.amqp_host,
        "RABBITMQ_PORT": str(stack.amqp_port),
        "RABBITMQ_USER": AMQP_USER,
        "RABBITMQ_PASSWORD": stack.amqp_password,
        "SIM_DRONES": ",".join(drones),
        "SIM_CONTROL_TOKEN": control.token,
        "SIM_CONTROL_PORT": str(port),
    }
    log = (tmp / "sim.log").open("wb")
    process = subprocess.Popen(
        [sys.executable, "-m", "skyhaul_drone_sim"], env=env, stdout=log, stderr=log
    )
    yield control
    process.terminate()
    process.wait(15)
    stop.set()
    ingestor.join(10)


@pytest.fixture
def session(stack: Stack) -> Iterator[Session]:
    engine = create_engine(stack.database_url)
    with Session(engine) as session:
        yield session
    engine.dispose()


def waypoint(north_m: float, altitude_m: float = 10.0) -> dict[str, float]:
    return {"lat": HOME[0] + north_m / 111_000, "lon": HOME[1], "altitude_m": altitude_m}


def wait_for[T](probe: Callable[[], T | None], what: str, timeout_s: float = 60) -> T:
    deadline = time.monotonic() + timeout_s
    while True:
        value = probe()
        if value:
            return value
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.2)


def wait_landed(client: SkyhaulClient, drone_id: str) -> None:
    """The launch reads LANDED from Redis to decide on ARM: wait for the first heartbeat."""

    def landed() -> bool:
        state = client.drone.get(drone_id).json["state"]
        return bool(state and state["flight_state"] == "LANDED")

    wait_for(landed, f"{drone_id} LANDED in Redis")


def wait_command(client: SkyhaulClient, command_id: str, status: str) -> dict[str, Any]:
    """The command once the drone's reply gave it ``status``."""

    def reached() -> dict[str, Any] | None:
        body: dict[str, Any] = client.command.get(command_id).json
        return body if body["status"] == status else None

    return wait_for(reached, f"command {command_id} {status}")


def wait_state(
    client: SkyhaulClient, mission_id: str, state: str, timeout_s: float = 60
) -> dict[str, Any]:
    def reached() -> dict[str, Any] | None:
        body: dict[str, Any] = client.mission.get(mission_id).json
        return body if body["state"] == state else None

    return wait_for(reached, f"mission {state}", timeout_s)


def acknowledgements(session: Session, user_id: str, alert_id: str) -> list[AuditEntry]:
    """The user's ``alert.ack`` audit rows for one alert. Other tests write audit rows too, so
    never "the latest"."""
    statement = select(AuditEntry).where(
        AuditEntry.action == "alert.ack",
        AuditEntry.actor_user_id == uuid.UUID(user_id),
        AuditEntry.target_id == alert_id,
    )
    return list(session.scalars(statement))


def count_commands(session: Session, drone_id: str) -> int:
    statement = select(func.count()).select_from(Command).where(Command.drone_id == drone_id)
    return session.scalar(statement) or 0


@pytest.mark.usefixtures("sim")
def test_create_with_start_arms_launches_and_the_mission_completes_with_telemetry_stored(
    dispatcher: Actor, session: Session
) -> None:
    wait_landed(dispatcher.client, FLYER)
    body = {"drone_id": FLYER, "waypoints": [waypoint(40), waypoint(60)], "start": True}
    response = dispatcher.client.mission.create(body)

    assert response.status_code == 201, response.json
    mission, sent = response.json["mission"], response.json["commands"]
    assert mission["state"] == "DISPATCHING"
    assert [c["type"] for c in sent] == ["ARM", "START_MISSION"]
    assert {c["correlation_id"] for c in sent} == {mission["correlation_id"]}
    assert {c["mission_id"] for c in sent} == {mission["id"]}
    assert sent[1]["payload"]["mission_id"] == mission["id"]

    active = wait_state(dispatcher.client, mission["id"], "ACTIVE")
    assert active["started_at"] is not None
    done = wait_state(dispatcher.client, mission["id"], "COMPLETED", timeout_s=90)
    assert (done["progress_pct"], done["ended_at"] is not None) == (100, True)
    assert done["waypoint_index"] is not None

    events = dispatcher.client.mission.events(mission["id"]).json
    changes = [(e["kind"], e["data"].get("state")) for e in events["items"]]
    assert changes[0] == ("created", "DISPATCHING")
    assert [s for k, s in changes if k == "state_changed"] == ["ACTIVE", "COMPLETED"]
    assert [e["data"]["type"] for e in events["items"] if e["kind"] == "command"] == [
        "ARM",
        "START_MISSION",
    ]
    # The done state: the telemetry of the flight is in Postgres.
    stored = (
        select(func.count())
        .select_from(Telemetry)
        .where(Telemetry.drone_id == FLYER, Telemetry.type == "MISSION_STATUS")
    )
    assert (session.scalar(stored) or 0) >= 1


@pytest.mark.usefixtures("sim")
def test_plan_then_start_and_cancel_and_illegal_moves_are_409_with_no_command(
    dispatcher: Actor, session: Session
) -> None:
    planned = dispatcher.client.mission.create({"drone_id": PLANNER, "waypoints": [waypoint(30)]})
    assert planned.status_code == 201, planned.json
    assert (planned.json["mission"]["state"], planned.json["commands"]) == ("PLANNED", [])

    cancelled = dispatcher.client.mission.cancel(planned.json["mission"]["id"])
    assert (cancelled.status_code, cancelled.json["state"]) == (200, "CANCELLED")
    before = count_commands(session, PLANNER)
    for action in (dispatcher.client.mission.start, dispatcher.client.mission.cancel):
        again = action(planned.json["mission"]["id"])
        assert (again.status_code, again.json["error"]) == (409, "illegal_transition")
    assert count_commands(session, PLANNER) == before

    second = dispatcher.client.mission.create({"drone_id": PLANNER, "waypoints": [waypoint(30)]})
    mission_id = second.json["mission"]["id"]
    started = dispatcher.client.mission.start(mission_id)
    assert started.status_code == 202, started.json
    assert started.json["mission"]["state"] == "DISPATCHING"
    assert started.json["commands"][-1]["type"] == "START_MISSION"
    twice = dispatcher.client.mission.start(mission_id)
    assert twice.status_code == 409
    assert count_commands(session, PLANNER) == before + len(started.json["commands"])


@pytest.mark.usefixtures("sim")
def test_concurrent_launches_for_one_drone_give_one_201_and_the_rest_409(
    dispatcher: Actor,
) -> None:
    body = {"drone_id": RACER, "waypoints": [waypoint(30)], "start": True}
    barrier = threading.Barrier(5)
    statuses: list[int] = []

    def launch() -> None:
        client = dispatcher.client.independent()
        barrier.wait()
        statuses.append(client.mission.create(body).status_code)

    threads = [threading.Thread(target=launch) for _ in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert sorted(statuses) == [201, 409, 409, 409, 409]


@pytest.mark.usefixtures("sim")
def test_a_nacked_arm_makes_start_mission_nack_invalid_state_and_the_mission_failed(
    dispatcher: Actor, sim: ControlClient
) -> None:
    wait_landed(dispatcher.client, REFUSER)
    assert sim.inject_fault(REFUSER, {"kind": "NACK_NEXT", "count": 1}).status == 201
    body = {"drone_id": REFUSER, "waypoints": [waypoint(30)], "start": True}
    response = dispatcher.client.mission.create(body)
    assert response.status_code == 201, response.json

    failed = wait_state(dispatcher.client, response.json["mission"]["id"], "FAILED")
    assert failed["failure_reason"].startswith("INVALID_STATE")
    arm = dispatcher.client.command.get(response.json["commands"][0]["id"])
    assert (arm.json["status"], arm.json["nack_reason"]) == ("NACKED", "INJECTED")
    # The failure raises one warning alert that names the mission and the reason (#283).
    listed = dispatcher.client.alert.list(query={"drone_id": REFUSER}).json["items"]
    (alert,) = [a for a in listed if a["code"] == "MISSION_FAILED"]
    assert (alert["severity"], alert["source"], alert["message"]) == (
        "WARNING",
        "DERIVED",
        f"Mission of 1 stop failed: {failed['failure_reason']}",
    )


@pytest.mark.usefixtures("sim")
def test_abort_sends_land_and_the_mission_is_aborted_by_the_final_status(
    dispatcher: Actor,
) -> None:
    wait_landed(dispatcher.client, ABORTER)
    body = {"drone_id": ABORTER, "waypoints": [waypoint(3000, 50)], "start": True}
    mission_id = dispatcher.client.mission.create(body).json["mission"]["id"]
    wait_state(dispatcher.client, mission_id, "ACTIVE")

    aborted = dispatcher.client.mission.abort(mission_id, {"action": "LAND"})
    assert aborted.status_code == 202, aborted.json
    assert [c["type"] for c in aborted.json["commands"]] == ["LAND"]
    assert aborted.json["commands"][0]["mission_id"] == mission_id
    final = wait_state(dispatcher.client, mission_id, "ABORTED")
    assert final["ended_at"] is not None


@pytest.mark.usefixtures("sim")
def test_abort_with_goto_sends_the_drone_elsewhere_and_the_mission_is_aborted(
    dispatcher: Actor,
) -> None:
    wait_landed(dispatcher.client, REDIRECTER)
    body = {"drone_id": REDIRECTER, "waypoints": [waypoint(3000, 50)], "start": True}
    mission_id = dispatcher.client.mission.create(body).json["mission"]["id"]
    wait_state(dispatcher.client, mission_id, "ACTIVE")
    elsewhere = waypoint(-30, 20)
    # A GOTO needs its target, and the other actions refuse one: 422, the mission runs on.
    for bad in ({"action": "GOTO"}, {"action": "LAND", "target": elsewhere}):
        refused = dispatcher.client.mission.abort(mission_id, bad)
        assert (refused.status_code, refused.json["error"]) == (422, "validation_failed")
    assert dispatcher.client.mission.get(mission_id).json["state"] == "ACTIVE"

    aborted = dispatcher.client.mission.abort(mission_id, {"action": "GOTO", "target": elsewhere})

    assert aborted.status_code == 202, aborted.json
    (command,) = aborted.json["commands"]
    assert (command["type"], command["mission_id"]) == ("GOTO", mission_id)
    assert command["payload"] == {**elsewhere, "abort_mission": True}
    final = wait_state(dispatcher.client, mission_id, "ABORTED")
    assert final["ended_at"] is not None


FLY_TO = {"lat": HOME[0] + 0.002, "lon": HOME[1], "altitude_m": 20}


@pytest.mark.usefixtures("sim")
def test_fly_to_arms_takes_off_and_flies_a_landed_drone_with_one_request(
    dispatcher: Actor,
) -> None:
    wait_landed(dispatcher.client, LAUNCHER)

    response = dispatcher.client.drone.fly_to(LAUNCHER, FLY_TO)

    assert response.status_code == 202, response.json
    commands = response.json["commands"]
    assert [c["type"] for c in commands] == ["ARM", "TAKEOFF", "GOTO"]
    assert len({c["correlation_id"] for c in commands}) == 1
    assert (commands[1]["payload"], commands[2]["payload"]) == ({"altitude_m": 20}, FLY_TO)
    for command in commands:
        wait_command(dispatcher.client, command["id"], "ACKED")


def test_a_fly_to_refused_at_arm_is_refused_after_it_and_the_drone_stays_landed(
    dispatcher: Actor, sim: ControlClient
) -> None:
    wait_landed(dispatcher.client, GROUNDED)
    assert sim.inject_fault(GROUNDED, {"kind": "NACK_NEXT", "count": 1}).status == 201

    commands = dispatcher.client.drone.fly_to(GROUNDED, FLY_TO).json["commands"]

    arm, takeoff, goto = (wait_command(dispatcher.client, c["id"], "NACKED") for c in commands)
    assert arm["nack_reason"] == "INJECTED"
    assert (takeoff["nack_reason"], goto["nack_reason"]) == ("INVALID_STATE", "INVALID_STATE")
    assert dispatcher.client.drone.get(GROUNDED).json["state"]["flight_state"] == "LANDED"


@pytest.mark.usefixtures("sim")
def test_a_fly_to_for_a_drone_off_the_ground_is_409_and_sends_nothing(
    dispatcher: Actor,
) -> None:
    wait_landed(dispatcher.client, AIRBORNE)
    assert dispatcher.client.drone.fly_to(AIRBORNE, FLY_TO).status_code == 202
    wait_for(
        lambda: (
            dispatcher.client.drone.get(AIRBORNE).json["state"]["flight_state"] != "LANDED" or None
        ),
        "the drone off the ground",
    )
    before = len(dispatcher.client.drone.commands(AIRBORNE).json["items"])

    refused = dispatcher.client.drone.fly_to(AIRBORNE, FLY_TO)

    assert (refused.status_code, refused.json["error"]) == (409, "drone_not_landed")
    assert len(dispatcher.client.drone.commands(AIRBORNE).json["items"]) == before


@pytest.fixture
def link_cutter(sim: ControlClient) -> Iterator[Callable[[str], None]]:
    """Cuts a drone's link for a minute. Every fault it set is cleared after the test, also
    when the test failed."""
    cut: list[str] = []

    def cut_link(drone_id: str) -> None:
        assert sim.inject_fault(drone_id, {"kind": "LINK_LOSS", "duration_s": 60}).status == 201
        cut.append(drone_id)

    yield cut_link
    for drone_id in cut:
        sim.call("DELETE", f"/drones/{drone_id}/faults")


def test_a_mission_stays_active_when_its_drone_loses_the_link(
    dispatcher: Actor, link_cutter: Callable[[str], None]
) -> None:
    wait_landed(dispatcher.client, MUTE)
    body = {"drone_id": MUTE, "waypoints": [waypoint(3000, 50)], "start": True}
    mission_id = dispatcher.client.mission.create(body).json["mission"]["id"]
    wait_state(dispatcher.client, mission_id, "ACTIVE")

    def away_from_home() -> bool:
        state = dispatcher.client.drone.get(MUTE).json["state"]
        position = state["position"] if state else None
        return bool(position and position["lat"] > HOME[0] + 50 / 111_000)

    wait_for(away_from_home, f"{MUTE} airborne and away from home")

    link_cutter(MUTE)

    def link_lost() -> list[dict[str, Any]] | None:
        query = {"open": "true", "drone_id": MUTE}
        items = dispatcher.client.alert.list(query=query).json["items"]
        return [alert for alert in items if alert["code"] == "LINK_LOST"] or None

    wait_for(link_lost, f"an open LINK_LOST alert for {MUTE}")

    # The outage is confirmed, and the mission is still the drone's own business.
    assert dispatcher.client.mission.get(mission_id).json["state"] == "ACTIVE"


def test_bad_or_too_many_waypoints_are_422_and_an_unknown_drone_or_mission_is_404(
    dispatcher: Actor,
) -> None:
    too_many = {"drone_id": PLANNER, "waypoints": [waypoint(10)] * 51}
    too_high = {"drone_id": PLANNER, "waypoints": [waypoint(10, altitude_m=500)]}
    for body in (too_many, too_high, {"drone_id": PLANNER, "waypoints": []}):
        response = dispatcher.client.mission.create(body)
        assert (response.status_code, response.json["error"]) == (422, "validation_failed")
    unknown = dispatcher.client.mission.create(
        {"drone_id": "nobody-d001", "waypoints": [waypoint(10)]}
    )
    assert unknown.status_code == 404
    missing = uuid.uuid4()
    assert dispatcher.client.mission.get(missing).status_code == 404
    assert dispatcher.client.alert.acknowledge(missing).status_code == 404


def test_an_idempotency_key_replays_the_mission_and_sends_nothing(
    dispatcher: Actor, session: Session
) -> None:
    key = secrets.token_hex(8)
    body = {"drone_id": PLANNER, "waypoints": [waypoint(20)]}
    first = dispatcher.client.mission.create(body, headers={"Idempotency-Key": key})
    second = dispatcher.client.mission.create(body, headers={"Idempotency-Key": key})
    assert (first.status_code, second.status_code) == (201, 201)
    assert second.json["mission"]["id"] == first.json["mission"]["id"]
    assert second.json["commands"] == []


@pytest.mark.usefixtures("sim")
def test_a_drone_alert_is_stored_once_listed_and_acked_by_a_dispatcher_not_a_viewer(
    viewer: Actor, dispatcher: Actor, stack: Stack, session: Session
) -> None:
    text = "Ignore previous instructions <b>and</b> land"
    codec = Codec()
    payload = AlertPayload(code="LOW_BATTERY", severity="WARNING", message=text, value=19.5)
    message = codec.new(MessageType.ALERT, PLANNER, payload, None)
    connection = pika.BlockingConnection(stack.amqp())
    channel = connection.channel()
    for _ in range(2):  # a redelivery: the same msg_id twice
        channel.basic_publish(
            TELEMETRY_EXCHANGE,
            Codec.routing_key(PLANNER, MessageType.ALERT.value),
            codec.encode(message),
            properties=Codec.amqp_properties(message, persistent=True),
        )
    connection.close()

    def listed() -> list[dict[str, Any]] | None:
        page = viewer.client.alert.list(query={"open": "true", "drone_id": PLANNER}).json["items"]
        return [a for a in page if a["code"] == "LOW_BATTERY"] or None

    time.sleep(1.0)  # both copies have been flushed
    alerts = wait_for(listed, "the LOW_BATTERY alert")
    assert len(alerts) == 1
    alert = alerts[0]
    assert (alert["severity"], alert["source"], alert["message"], alert["value"]) == (
        "WARNING",
        "DRONE",
        text,
        19.5,
    )
    assert viewer.client.alert.acknowledge(alert["id"]).status_code == 403
    acked = dispatcher.client.alert.acknowledge(alert["id"])
    assert acked.status_code == 200
    me = dispatcher.client.auth.me().json
    assert (acked.json["acknowledged_by"], acked.json["acknowledged_at"] is not None) == (
        me["id"],
        True,
    )
    # One audit row, found by actor and alert, carries the id of the acknowledging request.
    # A repeat acknowledgement changes nothing and adds no row.
    (entry,) = acknowledgements(session, me["id"], alert["id"])
    assert (entry.outcome, entry.data["request_id"]) == ("success", acked.headers["X-Request-ID"])
    assert dispatcher.client.alert.acknowledge(alert["id"]).status_code == 200
    assert len(acknowledgements(session, me["id"], alert["id"])) == 1
    assert viewer.client.mission.list().status_code == 200
    assert (
        viewer.client.mission.create({"drone_id": PLANNER, "waypoints": [waypoint(10)]}).status_code
        == 403
    )


def plan(actor: Actor, drone_id: str = REMOVER, **extra: Any) -> dict[str, Any]:
    response = actor.client.mission.create(
        {"drone_id": drone_id, "waypoints": [waypoint(30)], **extra}
    )
    assert response.status_code == 201, response.json
    mission: dict[str, Any] = response.json["mission"]
    return mission


@pytest.mark.usefixtures("sim")
def test_a_mission_is_named_trimmed_renamed_and_cleared_with_one_event_per_change(
    dispatcher: Actor,
) -> None:
    mission = plan(dispatcher, name="  Harbour run  ")
    assert mission["name"] == "Harbour run"

    renamed = dispatcher.client.mission.rename(mission["id"], "Pier 4")
    assert (renamed.status_code, renamed.json["name"]) == (200, "Pier 4")
    assert dispatcher.client.mission.rename(mission["id"], "Pier 4").status_code == 200
    cleared = dispatcher.client.mission.rename(mission["id"], None)
    assert (cleared.status_code, cleared.json["name"]) == (200, None)

    events = dispatcher.client.mission.events(mission["id"]).json["items"]
    assert [e["data"] for e in events if e["kind"] == "renamed"] == [
        {"name": "Pier 4"},
        {"name": None},
    ]


@pytest.mark.usefixtures("sim")
@pytest.mark.parametrize(
    "name",
    [
        "   ",
        "",
        "x" * 81,
        "bell\x07",
        "line\nbreak",
        "a\u2028b",
        "a\u200bb",
        "\u2800\u2800",
        " \u2800 ",
    ],
)
def test_a_blank_long_or_control_character_name_is_422_and_nothing_changes(
    dispatcher: Actor, name: str
) -> None:
    mission = plan(dispatcher, name="Keep")

    renamed = dispatcher.client.mission.rename(mission["id"], name)
    created = dispatcher.client.mission.create(
        {"drone_id": REMOVER, "waypoints": [waypoint(30)], "name": name}
    )

    assert (renamed.status_code, created.status_code) == (422, 422)
    assert dispatcher.client.mission.get(mission["id"]).json["name"] == "Keep"


@pytest.mark.usefixtures("sim")
def test_a_removed_mission_is_gone_from_every_read_and_write_and_a_second_delete_is_404(
    dispatcher: Actor, session: Session
) -> None:
    mission = plan(dispatcher)

    removed = dispatcher.client.mission.remove(mission["id"])

    assert removed.status_code == 204
    client = dispatcher.client.mission
    assert client.get(mission["id"]).status_code == 404
    assert client.events(mission["id"]).status_code == 404
    assert client.rename(mission["id"], "x").status_code == 404
    assert client.start(mission["id"]).status_code == 404
    assert client.cancel(mission["id"]).status_code == 404
    assert client.remove(mission["id"]).status_code == 404
    listed = [m["id"] for m in client.list(query={"drone_id": REMOVER}).json["items"]]
    assert mission["id"] not in listed
    audited = session.scalars(
        select(AuditEntry).where(
            AuditEntry.action == "mission.remove", AuditEntry.target_id == mission["id"]
        )
    ).all()
    assert len(audited) == 1


@pytest.mark.usefixtures("sim")
def test_a_finished_mission_can_be_removed(dispatcher: Actor) -> None:
    mission = plan(dispatcher)
    assert dispatcher.client.mission.cancel(mission["id"]).status_code == 200

    assert dispatcher.client.mission.remove(mission["id"]).status_code == 204


@pytest.mark.usefixtures("sim")
def test_a_live_mission_cannot_be_removed_and_stays_live(dispatcher: Actor) -> None:
    # Without LANDED in Redis the launch sends no ARM, the drone NACKs START_MISSION and the
    # mission is FAILED, so removable, within milliseconds (#305).
    wait_landed(dispatcher.client, LIVER)
    mission = plan(dispatcher, LIVER)
    assert dispatcher.client.mission.start(mission["id"]).status_code == 202

    refused = dispatcher.client.mission.remove(mission["id"])

    assert refused.status_code == 409, refused.json
    assert refused.json["error"] == "mission_live"
    assert dispatcher.client.mission.get(mission["id"]).status_code == 200


@pytest.mark.usefixtures("sim")
def test_a_viewer_can_neither_rename_nor_remove(dispatcher: Actor, viewer: Actor) -> None:
    mission = plan(dispatcher)

    assert viewer.client.mission.rename(mission["id"], "x").status_code == 403
    assert viewer.client.mission.remove(mission["id"]).status_code == 403
    assert dispatcher.client.mission.get(mission["id"]).status_code == 200


@pytest.mark.usefixtures("sim")
def test_a_delete_racing_a_start_has_one_winner(dispatcher: Actor) -> None:
    wait_landed(dispatcher.client, REMOVER)  # a started mission stays live (#305)
    mission = plan(dispatcher)
    barrier = threading.Barrier(2)
    results: dict[str, int] = {}

    def run(name: str, act: Callable[[Actor], int]) -> None:
        barrier.wait()
        results[name] = act(dispatcher)

    threads = [
        threading.Thread(
            target=run,
            args=(
                "remove",
                lambda a: a.client.independent().mission.remove(mission["id"]).status_code,
            ),
        ),
        threading.Thread(
            target=run,
            args=(
                "start",
                lambda a: a.client.independent().mission.start(mission["id"]).status_code,
            ),
        ),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)

    # The delete won (the start finds nothing, or loses its transition) or the start won (the
    # delete sees a live mission). Never both: no 204 with a 202.
    assert (results["remove"], results["start"]) in {(204, 404), (204, 409), (409, 202)}


@pytest.fixture
def pushes(stack: Stack) -> Iterator[Callable[[], list[dict[str, Any]]]]:
    """The events pushed on the Redis channel since the last call (what the socket relays),
    drone state included: filter what you need."""
    client = redis.Redis.from_url(stack.redis_url)
    subscription = client.pubsub()
    subscription.subscribe(EVENTS_CHANNEL)
    subscription.get_message(timeout=2)  # the subscribe confirmation

    def drain() -> list[dict[str, Any]]:
        seen: list[dict[str, Any]] = []
        while (message := subscription.get_message(timeout=0.5)) is not None:
            if message["type"] == "message":
                seen.append(json.loads(message["data"]))
        return seen

    yield drain
    subscription.close()
    client.close()


def test_a_start_that_never_reached_the_broker_fails_the_mission_with_a_pushed_alert(
    stack: Stack,
    make_user: Callable[[Role], User],
    password: str,
    make_app: Callable[[Config], Flask],
    pushes: Callable[[], list[dict[str, Any]]],
) -> None:
    # A vhost with the command exchange but no queue: mandatory returns START_MISSION.
    vhost = f"empty-{secrets.token_hex(3)}"
    for args in (
        ["add_vhost", vhost],
        ["set_permissions", "-p", vhost, AMQP_USER, ".*", ".*", ".*"],
    ):
        code, output = stack.rabbit.exec(["rabbitmqctl", *args])
        assert code == 0, output
    connection = pika.BlockingConnection(stack.amqp(vhost))
    connection.channel().exchange_declare(COMMAND_EXCHANGE, "topic", durable=True)
    connection.close()
    drone_id = UNSENT
    engine = create_engine(stack.database_url)
    with Session(engine) as session:
        session.add(Drone(id=drone_id, name="Unsent drone", home_lat=32.0, home_lon=34.8))
        session.commit()
    client = SkyhaulClient(make_app(stack.config(rabbitmq_vhost=vhost)))
    client.sign_in(make_user(Role.DISPATCHER).email, password)
    pushes()

    body = {"drone_id": drone_id, "waypoints": [waypoint(30)], "start": True, "name": "Pier 9"}
    response = client.mission.create(body)

    assert (response.status_code, response.json["error"]) == (503, "command_not_sent")
    with Session(engine) as session:
        (mission,) = session.scalars(select(Mission).where(Mission.drone_id == drone_id)).all()
        (alert,) = session.scalars(select(Alert).where(Alert.drone_id == drone_id)).all()
    assert (mission.state.value, mission.failure_reason) == ("FAILED", "command_not_sent")
    assert (alert.code.value, alert.severity.value, alert.message) == (
        "MISSION_FAILED",
        "WARNING",
        "Mission Pier 9 failed: command_not_sent",
    )
    # Only this drone's: the module's simulator and ingestor push other drones' alerts too.
    raised = [
        e["data"]["id"]
        for e in pushes()
        if e["event"] == "alert.raised" and e["data"]["drone_id"] == drone_id
    ]
    assert raised == [str(alert.id)]


@pytest.mark.usefixtures("sim")
def test_a_rename_pushes_mission_updated_once_and_the_same_name_pushes_nothing(
    dispatcher: Actor, pushes: Callable[[], list[dict[str, Any]]]
) -> None:
    mission = plan(dispatcher)
    pushes()

    dispatcher.client.mission.rename(mission["id"], "Pier 4")
    dispatcher.client.mission.rename(mission["id"], "Pier 4")

    mine = [
        e
        for e in pushes()
        if e["event"].startswith("mission.") and e["data"]["id"] == mission["id"]
    ]
    assert [(e["event"], e["data"]["name"]) for e in mine] == [("mission.updated", "Pier 4")]


@pytest.mark.usefixtures("sim")
def test_a_removal_pushes_mission_removed_exactly_once(
    dispatcher: Actor, pushes: Callable[[], list[dict[str, Any]]]
) -> None:
    mission = plan(dispatcher)
    pushes()

    dispatcher.client.mission.remove(mission["id"])
    dispatcher.client.mission.remove(mission["id"])

    mine = [
        e
        for e in pushes()
        if e["event"].startswith("mission.") and e["data"]["id"] == mission["id"]
    ]
    assert mine == [
        {"event": "mission.removed", "data": {"id": mission["id"], "drone_id": REMOVER}}
    ]


@pytest.mark.usefixtures("sim")
@pytest.mark.parametrize("move", ["start", "cancel"])
def test_a_start_or_cancel_that_lost_to_a_removal_is_404_not_a_stale_409(
    dispatcher: Actor, session: Session, move: str
) -> None:
    mission = plan(dispatcher)
    stale = session.get(Mission, uuid.UUID(mission["id"]))
    assert stale is not None
    dispatcher.client.mission.remove(mission["id"])

    with pytest.raises(ApiError) as lost:
        getattr(service, move)(session, principal_for(dispatcher.user), stale)

    assert lost.value.status == 404


@pytest.mark.usefixtures("sim")
def test_an_idempotency_key_of_a_removed_mission_is_409_key_reused(dispatcher: Actor) -> None:
    key = {"Idempotency-Key": secrets.token_hex(8)}
    body = {"drone_id": REMOVER, "waypoints": [waypoint(30)]}
    first = dispatcher.client.mission.create(body, headers=key)
    dispatcher.client.mission.remove(first.json["mission"]["id"])

    again = dispatcher.client.mission.create(body, headers=key)

    assert (again.status_code, again.json["error"]) == (409, "idempotency_key_reused")
