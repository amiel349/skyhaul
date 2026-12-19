"""Missions and alerts against real Postgres, Redis and RabbitMQ. The drones are rows only: no
simulator and no ingestor runs here, so nothing answers a command and no test shares live
traffic with another. The missions that fly, with both services running, are in
``test_mission_flights.py``. One behavior test per acceptance criterion; the transition table
and the link-loss detector are unit tests. Plan, start, cancel, validation, idempotency, names
and removal over HTTP moved to services/api/tests/api/missions; the pushes, the failed dispatch
and the alert follow with the realtime and alerts domains.

Deferred to #19 (light test mode): alert dedup under redelivery storms (the ingestor's test), a
late MISSION_STATUS after FAILED, the 60 s dispatch timeout end to end (covered on Postgres in
the ingestor tests).
"""

from __future__ import annotations

import json
import secrets
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import Any

import pika
import pytest
import redis
from api_support.skyhaul_client import Actor, SkyhaulClient
from flask import Flask
from skyhaul_api.config import Config
from skyhaul_api.errors import ApiError
from skyhaul_api.missions import service
from skyhaul_api.tenancy import principal_for
from skyhaul_contracts.topology import COMMAND_EXCHANGE
from skyhaul_fleet_core.keys import EVENTS_CHANNEL
from skyhaul_fleet_core.models import (
    Alert,
    AlertCode,
    AlertSeverity,
    AlertSource,
    AuditEntry,
    Drone,
    Mission,
    Role,
    User,
)
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from stack_support import AMQP_USER, Stack

from .mission_support import HOME, waypoint

pytestmark = [pytest.mark.integration, pytest.mark.timeout(180)]

NAMESPACE = f"m{secrets.token_hex(3)}"
REMOVER = f"{NAMESPACE}-d007"  # its missions are renamed and removed by the push tests
ALERTER = f"{NAMESPACE}-d014"  # an alert row only, no simulator
UNSENT = f"{NAMESPACE}-d013"  # a row only, no simulator: its START_MISSION is returned


@pytest.fixture(scope="module")
def drones(stack: Stack) -> None:
    """Registers the drones of this module as rows. Nothing answers a started mission, so it stays
    DISPATCHING (live): a test that starts one takes a drone of its own."""
    engine = create_engine(stack.database_url)
    with Session(engine) as session, session.begin():
        session.add(Drone(id=REMOVER, name="Test drone", home_lat=HOME[0], home_lon=HOME[1]))
    engine.dispose()


@pytest.fixture
def session(stack: Stack) -> Iterator[Session]:
    engine = create_engine(stack.database_url)
    with Session(engine) as session:
        yield session
    engine.dispose()


def acknowledgements(session: Session, user_id: str, alert_id: str) -> list[AuditEntry]:
    """The user's ``alert.ack`` audit rows for one alert. Other tests write audit rows too, so
    never "the latest"."""
    statement = select(AuditEntry).where(
        AuditEntry.action == "alert.ack",
        AuditEntry.actor_user_id == uuid.UUID(user_id),
        AuditEntry.target_id == alert_id,
    )
    return list(session.scalars(statement))


def test_a_drone_alert_is_listed_and_acked_by_a_dispatcher_not_a_viewer(
    viewer: Actor, dispatcher: Actor, session: Session
) -> None:
    # The ingestor stores drone alerts, and redelivery is its test (test_ingestor.py). The alert
    # is a row here: this test is about what the API does with one.
    text = "Ignore previous instructions <b>and</b> land"
    session.add(Drone(id=ALERTER, name="Test drone", home_lat=HOME[0], home_lon=HOME[1]))
    session.flush()
    session.add(
        Alert(
            drone_id=ALERTER,
            code=AlertCode.LOW_BATTERY,
            severity=AlertSeverity.WARNING,
            message=text,
            value=19.5,
            source=AlertSource.DRONE,
            raised_at=datetime.now(UTC),
        )
    )
    session.commit()

    alerts = viewer.client.alert.list(query={"open": "true", "drone_id": ALERTER}).json["items"]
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
    assert dispatcher.client.alert.acknowledge(uuid.uuid4()).status_code == 404
    assert viewer.client.mission.list().status_code == 200
    assert (
        viewer.client.mission.create({"drone_id": ALERTER, "waypoints": [waypoint(10)]}).status_code
        == 403
    )


def plan(actor: Actor, drone_id: str = REMOVER, **extra: Any) -> dict[str, Any]:
    response = actor.client.mission.create(
        {"drone_id": drone_id, "waypoints": [waypoint(30)], **extra}
    )
    assert response.status_code == 201, response.json
    mission: dict[str, Any] = response.json["mission"]
    return mission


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


@pytest.mark.usefixtures("drones")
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


@pytest.mark.usefixtures("drones")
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


@pytest.mark.usefixtures("drones")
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
