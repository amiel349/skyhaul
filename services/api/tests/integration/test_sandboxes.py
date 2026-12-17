"""The sandbox manager and reaper against real Postgres and Redis with a fake simulator (#85,
ADR 0019, m3b-sandboxes section 5). One test per acceptance criterion; the pure parts are in
``test_sandbox_units.py`` and the three races in ``test_sandbox_races.py``.

Nothing sleeps: background starts and stops are awaited with ``Sandboxes.settle()``, and the
fake simulator signals the calls it got.
"""

from __future__ import annotations

import json
import secrets
import threading
import urllib.parse
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, ClassVar

import pytest
import redis
from api_support.skyhaul_client import Actor
from flask import Flask
from skyhaul_api.database import SESSIONS_KEY
from skyhaul_api.sandbox import area as geo
from skyhaul_api.sandbox.control import FAULT_BODIES, FaultAction
from skyhaul_api.sandbox.reaper import Reaper
from skyhaul_contracts.message import format_ts
from skyhaul_fleet_core.clock import FakeClock
from skyhaul_fleet_core.keys import drone_state_key
from skyhaul_fleet_core.models import (
    Command,
    CommandStatus,
    Drone,
    Mission,
    MissionState,
    RefreshToken,
    Role,
    Sandbox,
    SandboxState,
    User,
)
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session
from stack_support import Stack

from .conftest import Sandboxes, switch_on_sandboxes

pytestmark = pytest.mark.integration

MakeActor = Callable[[Role], Actor]
S = SandboxState


def row(session: Session, namespace: str) -> Sandbox:
    session.expire_all()
    return session.scalars(select(Sandbox).where(Sandbox.namespace == namespace)).one()


def started(response: Any) -> dict[str, Any]:
    assert response.status_code == 202, response.get_json()
    body: dict[str, Any] = response.get_json()
    return body


def exists(session: Session, model: type[User] | type[Sandbox], row_id: uuid.UUID) -> bool:
    return session.scalar(select(model.id).where(model.id == row_id)) is not None


def fleet_rows(session: Session, namespace: str) -> int:
    session.expire_all()
    return (
        session.scalar(select(func.count()).select_from(Drone).where(Drone.namespace == namespace))
        or 0
    )


def add_sandbox(
    session: Session,
    user: User,
    state: SandboxState,
    drone_count: int = 1,
    *,
    age: timedelta = timedelta(0),
) -> Sandbox:
    """A sandbox row as the manager leaves it, ``age`` old (activity and state change)."""
    when = datetime.now(UTC) - age
    sandbox = Sandbox(
        user_id=user.id,
        namespace=geo.new_namespace(),
        state=state,
        drone_count=drone_count,
        options={"positions": [], "patrols": False},
        last_activity_at=when,
        state_changed_at=when,
    )
    session.add(sandbox)
    session.commit()
    return sandbox


def test_a_start_answers_starting_and_patrols_wait_for_every_first_heartbeat(
    sandboxes: Sandboxes, make_actor: MakeActor, db_session: Session
) -> None:
    sandboxes.control.heartbeats = False  # the test plays the heartbeats itself
    visitor = make_actor(Role.VISITOR)
    points = [{"lat": 32.05, "lon": 34.79}, {"lat": 32.1, "lon": 34.82}]
    body = started(
        visitor.client.sandbox.start({"drone_count": 2, "positions": points, "patrols": True})
    )
    namespace = body["namespace"]
    assert (body["state"], body["drone_ids"], body["error"]) == (
        "STARTING",
        [f"{namespace}-d001", f"{namespace}-d002"],
        None,
    )

    sandboxes.control.wait_for(lambda fake: len(fake.drones.get(namespace, [])) == 2)
    # Spawned where asked, registered as the system actor, and no patrol before a heartbeat.
    assert [home for _, home in sandboxes.control.spawns] == points
    assert fleet_rows(db_session, namespace) == 2
    assert row(db_session, namespace).state is S.STARTING
    assert db_session.scalar(select(func.count()).where(Mission.namespace == namespace)) == 0

    for drone_id in body["drone_ids"]:
        sandboxes.control.heartbeat(drone_id)
    sandboxes.settle()
    assert row(db_session, namespace).state is S.RUNNING
    missions = db_session.scalars(select(Mission).where(Mission.namespace == namespace)).all()
    assert {m.drone_id for m in missions} == set(body["drone_ids"])
    assert all(m.created_by == visitor.user.id for m in missions)
    # The drones were LANDED when the patrol launched, so ARM went first.
    types = db_session.scalars(
        select(Command.type).where(Command.namespace == namespace).order_by(Command.created_at)
    ).all()
    assert types.count("ARM") == 2
    current = visitor.client.sandbox.get().get_json()
    assert (current["state"], current["patrols"]) == ("RUNNING", True)
    assert current["idle_expires_at"] is not None


def test_a_heartbeat_timeout_ends_failed_and_resets_the_namespace(
    sandboxes: Sandboxes,
    make_actor: MakeActor,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sandboxes.control.heartbeats = False  # the drones never report
    monkeypatch.setattr(sandboxes.manager, "_heartbeat_timeout_s", 0.5)
    visitor = make_actor(Role.VISITOR)
    namespace = started(visitor.client.sandbox.start({"drone_count": 1}))["namespace"]
    sandboxes.settle()

    failed = row(db_session, namespace)
    assert (failed.state, failed.error) == (S.FAILED, "heartbeat_timeout")
    assert namespace in sandboxes.control.resets
    assert sandboxes.control.drones.get(namespace) is None
    assert fleet_rows(db_session, namespace) == 0
    body = visitor.client.sandbox.get().get_json()
    assert (body["state"], body["error"], body["idle_expires_at"]) == (
        "FAILED",
        "heartbeat_timeout",
        None,
    )


def test_a_fly_to_outside_the_demo_area_is_422_and_sends_nothing(
    sandboxes: Sandboxes, make_actor: MakeActor
) -> None:
    # #273: refused before the drone would arm and take off for a GOTO it cannot fly.
    visitor = make_actor(Role.VISITOR)
    namespace = started(visitor.client.sandbox.start({"drone_count": 1}))["namespace"]
    sandboxes.settle()
    drone = f"{namespace}-d001"

    refused = visitor.client.drone.fly_to(drone, {"lat": 31.9, "lon": 34.8, "altitude_m": 20})

    assert (refused.status_code, refused.get_json()["error"]) == (422, "validation_failed")
    assert visitor.client.drone.commands(drone).get_json()["items"] == []


def test_stop_is_idempotent_and_clears_the_simulator_redis_and_the_rows(
    sandboxes: Sandboxes, make_actor: MakeActor, db_session: Session, stack: Stack
) -> None:
    visitor = make_actor(Role.VISITOR)
    namespace = started(visitor.client.sandbox.start({"drone_count": 2}))["namespace"]
    sandboxes.settle()
    drone = f"{namespace}-d001"
    # A command spends from the sandbox's limiter bucket.
    assert visitor.client.drone.send(drone, {"type": "LAND"}).status_code == 202
    client = redis.Redis.from_url(stack.redis_url)
    assert client.exists(drone_state_key(drone))
    assert list(client.scan_iter(match=f"*rl:sbx:{namespace}:*"))

    first = visitor.client.sandbox.stop()
    assert first.status_code == 202
    assert first.get_json()["state"] == "STOPPING"
    again = visitor.client.sandbox.stop()
    assert again.status_code in (202, 204)
    sandboxes.settle()
    assert visitor.client.sandbox.stop().status_code == 204

    stopped = row(db_session, namespace)
    assert (stopped.state, stopped.error) == (S.STOPPED, None)
    assert sandboxes.control.drones.get(namespace) is None
    assert fleet_rows(db_session, namespace) == 0
    assert db_session.scalar(select(func.count()).where(Command.namespace == namespace)) == 0
    assert not list(client.scan_iter(match=f"drone:{namespace}-*"))
    assert not list(client.scan_iter(match=f"*rl:sbx:{namespace}:*"))
    client.close()
    # The visitor now sees no fleet at all, and the run as STOPPED.
    assert visitor.client.fleet.get_fleet().get_json()["items"] == []
    assert visitor.client.sandbox.get().get_json()["state"] == "STOPPED"


def test_capacity_is_503_above_40_drones_across_all_sandboxes(
    sandboxes: Sandboxes,
    make_actor: MakeActor,
    make_user: Callable[[Role], User],
    db_session: Session,
) -> None:
    for _ in range(4):
        add_sandbox(db_session, make_user(Role.VISITOR), S.RUNNING, drone_count=9)  # 36
    visitor = make_actor(Role.VISITOR)

    full = visitor.client.sandbox.start({"drone_count": 5})  # 41
    assert full.status_code == 503
    assert full.get_json()["error"] == "sandbox_capacity"
    assert db_session.scalar(select(func.count()).where(Sandbox.user_id == visitor.user.id)) == 0
    assert started(visitor.client.sandbox.start({"drone_count": 4}))["drone_count"] == 4  # 40
    sandboxes.settle()


def test_the_daily_cap_per_client_ip_is_429_and_counts_only_started_sandboxes(
    api_app: Flask, stack: Stack, monkeypatch: pytest.MonkeyPatch, make_actor: MakeActor
) -> None:
    with switch_on_sandboxes(api_app, stack, monkeypatch, sandbox_daily_per_ip=2) as on:
        first, second, third = (make_actor(Role.VISITOR) for _ in range(3))
        # A refused start (422) does not count.
        assert first.client.sandbox.start({"drone_count": 0}).status_code == 422
        started(first.client.sandbox.start())
        started(second.client.sandbox.start())
        capped = third.client.sandbox.start()
        assert capped.status_code == 429
        assert capped.get_json()["error"] == "sandbox_daily_limit"
        assert "Retry-After" in capped.headers
        on.settle()


def test_an_admin_starts_sandboxes_past_the_daily_and_hourly_allowance(
    api_app: Flask, stack: Stack, monkeypatch: pytest.MonkeyPatch, make_actor: MakeActor
) -> None:
    with switch_on_sandboxes(api_app, stack, monkeypatch, sandbox_daily_per_ip=1) as on:
        visitor, other, admin = (make_actor(role) for role in (Role.VISITOR,) * 2 + (Role.ADMIN,))
        started(visitor.client.sandbox.start({"drone_count": 1}))
        assert other.client.sandbox.start().get_json()["error"] == "sandbox_daily_limit"
        on.settle()
        # Same address, past the day's allowance, and more starts than the hourly one.
        for _ in range(6):  # SANDBOX_STARTS_PER_USER is 5/hour
            started(admin.client.sandbox.start({"drone_count": 1}))
            on.settle()


def test_new_simulation_stops_the_running_one_and_starts_a_new_namespace(
    sandboxes: Sandboxes, make_actor: MakeActor, db_session: Session
) -> None:
    visitor = make_actor(Role.VISITOR)
    old = started(visitor.client.sandbox.start({"drone_count": 1}))["namespace"]
    sandboxes.settle()
    # 409 while it is still starting is covered by the race tests; RUNNING restarts.
    new = started(visitor.client.sandbox.start({"drone_count": 2}))
    assert new["namespace"] != old
    assert new["state"] == "STARTING"
    assert row(db_session, old).state is S.STOPPED
    assert old in sandboxes.control.resets
    assert fleet_rows(db_session, old) == 0
    sandboxes.settle()
    assert row(db_session, new["namespace"]).state is S.RUNNING
    drones = visitor.client.fleet.get_fleet().get_json()["items"]
    assert {d["id"] for d in drones} == set(new["drone_ids"])


def test_an_idempotency_key_used_in_an_earlier_namespace_is_409_not_500(
    sandboxes: Sandboxes, make_actor: MakeActor, db_session: Session
) -> None:
    """#82: rows of the visitor's earlier namespace keep their (user, key) pair; the scoped
    lookup cannot see them."""
    visitor = make_actor(Role.VISITOR)
    earlier = add_sandbox(db_session, visitor.user, S.FAILED)
    leftover = f"{earlier.namespace}-d001"
    db_session.add(Drone(id=leftover, name="left", home_lat=32.07, home_lon=34.8))
    db_session.flush()
    db_session.add(
        Command(
            id=uuid.uuid4(),
            drone_id=leftover,
            type="LAND",
            payload={},
            correlation_id=uuid.uuid4(),
            status=CommandStatus.SENT,
            requested_by=visitor.user.id,
            idempotency_key="reused-key",
        )
    )
    db_session.add(
        Mission(
            drone_id=leftover,
            state=MissionState.PLANNED,
            waypoints=[{"lat": 32.07, "lon": 34.8, "altitude_m": 30.0}],
            correlation_id=uuid.uuid4(),
            created_by=visitor.user.id,
            idempotency_key="reused-key",
        )
    )
    db_session.commit()
    current = started(visitor.client.sandbox.start({"drone_count": 1}))
    sandboxes.settle()
    drone = current["drone_ids"][0]
    key = {"Idempotency-Key": "reused-key"}

    command = visitor.client.drone.send(drone, {"type": "LAND"}, headers=key)
    waypoints = [{"lat": 32.07, "lon": 34.8, "altitude_m": 30.0}]
    mission = visitor.client.mission.create(
        {"drone_id": drone, "waypoints": waypoints}, headers=key
    )
    for response in (command, mission):
        assert response.status_code == 409, response.get_json()
        assert response.get_json()["error"] == "idempotency_key_reused"
        assert earlier.namespace not in response.get_data(as_text=True)


def test_activity_moves_the_idle_expiry_at_most_every_30_s(
    sandboxes: Sandboxes, make_actor: MakeActor, db_session: Session
) -> None:
    visitor = make_actor(Role.VISITOR)
    sandbox = add_sandbox(db_session, visitor.user, S.RUNNING, age=timedelta(minutes=5))
    before = row(db_session, sandbox.namespace).last_activity_at

    body = visitor.client.sandbox.get().get_json()
    moved = row(db_session, sandbox.namespace).last_activity_at
    assert moved > before + timedelta(minutes=4)
    assert body["idle_expires_at"] is not None
    # Within 30 s nothing is written again.
    visitor.client.fleet.get_fleet()
    assert row(db_session, sandbox.namespace).last_activity_at == moved


def test_a_read_the_app_marks_as_automatic_does_not_count_as_activity(
    sandboxes: Sandboxes, make_actor: MakeActor, db_session: Session
) -> None:
    """The resync after a reconnect or token refresh must not keep a forgotten tab's
    sandbox alive (issue 123)."""
    visitor = make_actor(Role.VISITOR)
    sandbox = add_sandbox(db_session, visitor.user, S.RUNNING, age=timedelta(minutes=5))
    before = row(db_session, sandbox.namespace).last_activity_at

    automatic = visitor.client.fleet.get_fleet(headers={"X-Skyhaul-Automatic": "1"})

    assert automatic.status_code == 200
    assert row(db_session, sandbox.namespace).last_activity_at == before
    visitor.client.fleet.get_fleet()
    assert row(db_session, sandbox.namespace).last_activity_at > before + timedelta(minutes=4)


@pytest.fixture
def visitor_session(
    make_user: Callable[[Role], User], db_session: Session
) -> Callable[[bool], User]:
    """A visitor whose session family is live, or has ended (then only a live sandbox, or
    fleet rows pointing at them, keep them from being pruned)."""

    def make(live: bool) -> User:
        user = make_user(Role.VISITOR)
        issued = datetime.now(UTC) - (timedelta(minutes=1) if live else timedelta(hours=3))
        db_session.add(
            RefreshToken(
                user_id=user.id,
                family_id=uuid.uuid4(),
                token_hash=uuid.uuid4().bytes,
                csrf_hash=b"x",
                issued_at=issued,
                expires_at=issued + timedelta(hours=2),
            )
        )
        db_session.commit()
        return user

    return make


def test_one_reaper_pass_runs_all_four_sweeps_then_prunes_finished_visitors(
    sandboxes: Sandboxes,
    db_session: Session,
    visitor_session: Callable[[bool], User],
    stack: Stack,
) -> None:
    def sandbox(state: SandboxState, age: timedelta) -> Sandbox:
        return add_sandbox(db_session, visitor_session(True), state, age=age)

    idle = sandbox(S.RUNNING, timedelta(minutes=11))
    stuck = sandbox(S.STARTING, timedelta(minutes=3))
    lost = sandbox(S.RUNNING, timedelta(minutes=2))
    ended = sandbox(S.STOPPED, timedelta(minutes=1))
    fresh = sandbox(S.RUNNING, timedelta(minutes=2))
    old_beat = json.dumps(format_ts(datetime.now(UTC) - timedelta(seconds=90)))
    client = redis.Redis.from_url(stack.redis_url)
    client.hset(drone_state_key(f"{lost.namespace}-d001"), "last_heartbeat_at", old_beat)
    client.close()
    sandboxes.control.heartbeat(f"{fresh.namespace}-d001")
    gone = visitor_session(False).id  # session over, no sandbox: pruned
    kept_user = visitor_session(False)
    kept = kept_user.id
    kept_sandbox = add_sandbox(db_session, kept_user, S.STOPPING).id  # session over, sandbox live

    assert sandboxes.reaper.run_once() is True

    def outcome(of: Sandbox) -> tuple[SandboxState, str | None]:
        current = row(db_session, of.namespace)
        return current.state, current.error

    assert outcome(idle) == (S.STOPPED, "idle_expired")
    assert outcome(stuck) == (S.FAILED, "operation_timeout")
    assert outcome(lost) == (S.STOPPED, "simulator_lost")
    assert outcome(ended) == (S.STOPPED, None)
    assert outcome(fresh) == (S.RUNNING, None)
    # Every stop reset its namespace, and the recently ended run was reset again.
    resets = set(sandboxes.control.resets)
    assert {idle.namespace, stuck.namespace, lost.namespace, ended.namespace} <= resets
    assert fresh.namespace not in resets
    db_session.expire_all()
    assert not exists(db_session, User, gone)
    assert exists(db_session, User, kept)

    # Once that sandbox is terminal the next pass prunes its visitor; the row goes with them.
    db_session.execute(update(Sandbox).where(Sandbox.id == kept_sandbox).values(state=S.FAILED))
    db_session.commit()
    assert sandboxes.reaper.run_once() is True
    db_session.expire_all()
    assert not exists(db_session, User, kept)
    assert not exists(db_session, Sandbox, kept_sandbox)


def test_a_one_drone_sandbox_under_the_visitors_link_loss_is_not_stopped_by_the_reaper(
    sandboxes: Sandboxes, make_user: Callable[[Role], User], db_session: Session, stack: Stack
) -> None:
    """#86: LINK_LOSS_30S silences the only drone for 30 s, plus up to one heartbeat period
    and the ingest delay. The reaper's simulator_lost rule must not take that for a lost
    simulator."""
    sandbox = add_sandbox(db_session, make_user(Role.VISITOR), S.RUNNING, age=timedelta(minutes=2))
    link_loss_s = FAULT_BODIES[FaultAction.LINK_LOSS_30S]["duration_s"]
    assert isinstance(link_loss_s, int)
    silent_since = datetime.now(UTC) - timedelta(seconds=link_loss_s + 5)
    client = redis.Redis.from_url(stack.redis_url)
    client.hset(
        drone_state_key(f"{sandbox.namespace}-d001"),
        "last_heartbeat_at",
        json.dumps(format_ts(silent_since)),
    )
    client.close()

    assert sandboxes.reaper.run_once() is True
    current = row(db_session, sandbox.namespace)
    assert (current.state, current.error) == (S.RUNNING, None)
    assert sandbox.namespace not in sandboxes.control.resets


def test_the_reaper_judges_silence_on_the_apps_clock(
    sandboxes: Sandboxes,
    api_app: Flask,
    visitor_session: Callable[[bool], User],
    db_session: Session,
    stack: Stack,
) -> None:
    """A heartbeat is lost after 60 s of the clock the reaper was given: the test moves that
    clock, and the heartbeat stays where it was."""
    clock = FakeClock(wall_start=datetime.now(UTC))
    reaper = Reaper(
        sandboxes.manager,
        api_app.extensions["skyhaul.engine"],
        api_app.extensions[SESSIONS_KEY],
        api_app.extensions["skyhaul.redis"],
        every_s=3600,
        clock=clock,
    )
    sandbox = add_sandbox(db_session, visitor_session(True), S.RUNNING, age=timedelta(minutes=2))
    client = redis.Redis.from_url(stack.redis_url)
    client.hset(
        drone_state_key(f"{sandbox.namespace}-d001"),
        "last_heartbeat_at",
        json.dumps(format_ts(clock.utcnow())),
    )
    client.close()

    assert reaper.run_once() is True
    assert row(db_session, sandbox.namespace).state is S.RUNNING

    clock.advance(59)
    assert reaper.run_once() is True
    assert row(db_session, sandbox.namespace).state is S.RUNNING

    clock.advance(2)
    assert reaper.run_once() is True
    current = row(db_session, sandbox.namespace)
    assert (current.state, current.error) == (S.STOPPED, "simulator_lost")


def idle_for(session: Session, namespace: str, idle: timedelta) -> None:
    session.execute(
        update(Sandbox)
        .where(Sandbox.namespace == namespace)
        .values(last_activity_at=func.now() - idle)
    )
    session.commit()


def test_an_admins_sandbox_runs_like_a_visitors_and_their_activity_keeps_it_alive(
    sandboxes: Sandboxes, admin: Actor, db_session: Session, stack: Stack
) -> None:
    """#111: start, activity, the per-sandbox fault counter (cleared by the stop) and idle
    expiry work for an admin as for a visitor. Their commands keep the staff counter."""
    body = started(admin.client.sandbox.start({"drone_count": 1}))
    namespace, drone = body["namespace"], body["drone_ids"][0]
    sandboxes.settle()
    assert row(db_session, namespace).state is S.RUNNING
    assert admin.client.sandbox.get().get_json()["namespace"] == namespace

    idle_for(db_session, namespace, timedelta(minutes=5))
    assert admin.client.fleet.get_fleet().status_code == 200  # any request is activity
    moved = row(db_session, namespace).last_activity_at
    assert db_session.scalar(select(func.now() - moved)) < timedelta(minutes=1)

    assert admin.client.drone.send(drone, {"type": "LAND"}).status_code == 202
    fault = admin.client.sandbox.fault({"drone_id": drone, "action": "NACK_NEXT"})
    assert fault.status_code == 202
    client = redis.Redis.from_url(stack.redis_url)
    keys = [key.decode() for key in client.scan_iter(match=f"*rl:sbx:{namespace}:*")]
    # The fault counter is the sandbox's; the command went to the admin's per-user counter.
    assert len(keys) == 1
    assert f"rl:sbx:{namespace}:faults" in keys[0]

    idle_for(db_session, namespace, timedelta(minutes=11))
    assert sandboxes.reaper.run_once() is True
    stopped = row(db_session, namespace)
    assert (stopped.state, stopped.error) == (S.STOPPED, "idle_expired")
    assert namespace in sandboxes.control.resets
    assert not list(client.scan_iter(match=f"*rl:sbx:{namespace}:*"))
    client.close()


def test_the_reaper_never_prunes_an_admin_whose_session_and_sandbox_have_ended(
    sandboxes: Sandboxes,
    make_user: Callable[[Role], User],
    visitor_session: Callable[[bool], User],
    db_session: Session,
) -> None:
    """#111: pruning is for visitors only, whatever an admin's sessions and sandboxes are."""
    admin = make_user(Role.ADMIN)
    issued = datetime.now(UTC) - timedelta(days=30)
    db_session.add(
        RefreshToken(
            user_id=admin.id,
            family_id=uuid.uuid4(),
            token_hash=uuid.uuid4().bytes,
            csrf_hash=b"x",
            issued_at=issued,
            expires_at=issued + timedelta(days=7),
        )
    )
    db_session.commit()
    add_sandbox(db_session, admin, S.STOPPED, age=timedelta(hours=1))
    visitor = visitor_session(False).id  # a visitor in the same state is pruned

    assert sandboxes.reaper.run_once() is True
    db_session.expire_all()
    assert exists(db_session, User, admin.id)
    assert not exists(db_session, User, visitor)


GOOD_TOKEN = secrets.token_urlsafe(24)  # what the fake Cloudflare accepts
SITE_KEY = "0x4AAAAAAAtest-site-key"
TURNSTILE_SECRET = secrets.token_urlsafe(24)


class FakeSiteverify(BaseHTTPRequestHandler):
    """Cloudflare's siteverify: accepts GOOD_TOKEN with the right secret, refuses the rest."""

    seen: ClassVar[list[dict[str, list[str]]]] = []

    def do_POST(self) -> None:
        form = urllib.parse.parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
        FakeSiteverify.seen.append(form)
        good = form.get("secret") == [TURNSTILE_SECRET] and form.get("response") == [GOOD_TOKEN]
        body = {"success": good, "error-codes": [] if good else ["invalid-input-response"]}
        payload = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *_args: object) -> None:
        return None


@pytest.fixture
def siteverify() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeSiteverify)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    FakeSiteverify.seen = []
    yield f"http://127.0.0.1:{server.server_address[1]}/siteverify"
    server.shutdown()
    server.server_close()


def checked(siteverify: str) -> dict[str, object]:
    return {
        "turnstile_site_key": SITE_KEY,
        "turnstile_secret_key": TURNSTILE_SECRET,
        "turnstile_verify_url": siteverify,
    }


def visitor_sandboxes(session: Session, visitor: Actor) -> int:
    return session.scalar(select(func.count()).where(Sandbox.user_id == visitor.user.id)) or 0


def test_with_the_human_check_on_a_visitor_starts_only_with_a_token_cloudflare_accepts(
    api_app: Flask,
    stack: Stack,
    monkeypatch: pytest.MonkeyPatch,
    make_actor: MakeActor,
    db_session: Session,
    siteverify: str,
) -> None:
    with switch_on_sandboxes(api_app, stack, monkeypatch, **checked(siteverify)) as on:
        visitor = make_actor(Role.VISITOR)
        assert visitor.client.sandbox.challenge().get_json() == {"site_key": SITE_KEY}

        missing = visitor.client.sandbox.start({"drone_count": 1})
        refused = visitor.client.sandbox.start({"drone_count": 1, "challenge_token": "forged"})
        assert [r.status_code for r in (missing, refused)] == [403, 403]
        assert refused.get_json()["error"] == "challenge_failed"
        assert visitor_sandboxes(db_session, visitor) == 0

        started(visitor.client.sandbox.start({"drone_count": 1, "challenge_token": GOOD_TOKEN}))
        # Cloudflare was asked with the token and the server's secret: the fake refuses others.
        assert [form["response"] for form in FakeSiteverify.seen] == [["forged"], [GOOD_TOKEN]]
        on.settle()


def test_the_admin_is_not_checked_and_no_keys_means_no_check(
    api_app: Flask,
    stack: Stack,
    monkeypatch: pytest.MonkeyPatch,
    make_actor: MakeActor,
    siteverify: str,
) -> None:
    with switch_on_sandboxes(api_app, stack, monkeypatch, **checked(siteverify)) as on:
        started(make_actor(Role.ADMIN).client.sandbox.start({"drone_count": 1}))
        on.settle()
    off = {"turnstile_site_key": "", "turnstile_secret_key": ""}
    with switch_on_sandboxes(api_app, stack, monkeypatch, **off) as on:
        visitor = make_actor(Role.VISITOR)
        assert visitor.client.sandbox.challenge().status_code == 404
        started(visitor.client.sandbox.start({"drone_count": 1}))
        on.settle()
    assert FakeSiteverify.seen == []


def test_an_unreachable_siteverify_is_503_and_starts_nothing(
    api_app: Flask,
    stack: Stack,
    monkeypatch: pytest.MonkeyPatch,
    make_actor: MakeActor,
    db_session: Session,
) -> None:
    nobody = "http://127.0.0.1:9/siteverify"  # the discard port: nothing listens there
    with switch_on_sandboxes(api_app, stack, monkeypatch, **checked(nobody)):
        visitor = make_actor(Role.VISITOR)

        down = visitor.client.sandbox.start({"drone_count": 1, "challenge_token": GOOD_TOKEN})

        assert (down.status_code, down.get_json()["error"]) == (503, "challenge_unavailable")
        assert visitor_sandboxes(db_session, visitor) == 0


def test_after_ten_refused_checks_a_minute_the_address_is_429_before_cloudflare_is_asked(
    api_app: Flask,
    stack: Stack,
    monkeypatch: pytest.MonkeyPatch,
    make_actor: MakeActor,
    siteverify: str,
) -> None:
    with switch_on_sandboxes(api_app, stack, monkeypatch, **checked(siteverify)) as on:
        visitor = make_actor(Role.VISITOR)
        forged = {"drone_count": 1, "challenge_token": "forged"}
        refused = [visitor.client.sandbox.start(forged).status_code for _ in range(10)]

        # A new visitor session from the same address is counted too.
        limited = make_actor(Role.VISITOR).client.sandbox.start(forged)

        assert refused == [403] * 10
        assert (limited.status_code, limited.get_json()["error"]) == (429, "rate_limited")
        assert len(FakeSiteverify.seen) == 10
        on.settle()
