"""Missions flown by the real simulator, with the ingestor (a thread) applying its replies
and the simulator (a subprocess) as the drones (#28). Everything here needs both services
running beside the API, which is why these tests are apart from the ones that only need rows
(``test_missions.py``). Phase 4 of docs/architecture/test-architecture.md covers them in E2E and
the ingestor's integration tests, and deletes them.

Deferred to #19 (light test mode): a heartbeat flap near the threshold, clock skew, a late
MISSION_STATUS after FAILED, the watchdog with 200 drones.
"""

from __future__ import annotations

import os
import secrets
import socket
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from api_support.skyhaul_client import Actor
from sim_support.control_client import ControlClient
from skyhaul_fleet_core.models import Drone, Telemetry
from skyhaul_ingestor.config import IngestorConfig
from skyhaul_ingestor.consumer import run
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session
from stack_support import AMQP_USER, Stack

from .mission_support import HOME, wait_command, wait_for, wait_landed, wait_state, waypoint

pytestmark = [pytest.mark.integration, pytest.mark.timeout(180)]

NAMESPACE = f"m{secrets.token_hex(3)}"
FLYER = f"{NAMESPACE}-d001"  # flies a short mission to COMPLETED
ABORTER = f"{NAMESPACE}-d002"  # flies a long mission, then is told to LAND
REFUSER = f"{NAMESPACE}-d004"  # its ARM is NACKed by an injected fault
MUTE = f"{NAMESPACE}-d006"  # flies a long mission while its link is cut
REDIRECTER = f"{NAMESPACE}-d009"  # flies a long mission, then is sent elsewhere (#272)
LAUNCHER = f"{NAMESPACE}-d010"  # flown from the ground with one fly-to (#273)
GROUNDED = f"{NAMESPACE}-d011"  # its fly-to is refused at ARM
AIRBORNE = f"{NAMESPACE}-d012"  # already flying: a fly-to is 409


@pytest.fixture(scope="module")
def sim(stack: Stack, tmp_path_factory: pytest.TempPathFactory) -> Iterator[ControlClient]:
    """Registers the drones, then runs the ingestor and the simulator for the module."""
    drones = [FLYER, ABORTER, REFUSER, MUTE, REDIRECTER, LAUNCHER, GROUNDED, AIRBORNE]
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


FLY_TO = {"lat": HOME[0] + 0.002, "lon": HOME[1], "altitude_m": 20}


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
