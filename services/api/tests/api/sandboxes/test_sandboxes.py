"""Sandboxes over HTTP (#85, #111, #314, ADR 0019): a start and its first heartbeats, a
heartbeat timeout, the demo area, the stop, the capacity, the daily allowance and the admin's,
a new simulation, idempotency keys of an earlier run, activity, and the human check. Moved from
the integration folder in phase 4 of docs/architecture/test-architecture.md.

The simulator is the fake of its control API (the ``sandbox_control`` seam): it records what
it was asked and plays each drone's first heartbeat. Nothing sleeps: starts and stops are
awaited with ``sandboxes.settle()``. The reaper is a background job no request reaches, so its
sweeps stay in integration (``test_sandbox_reaper.py``); the start and stop races are in
``test_races.py``, the fault actions in ``test_faults.py``."""

from __future__ import annotations

import json
import secrets
import threading
import urllib.parse
import uuid
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from datetime import timedelta
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import ClassVar

import pytest
from api_environment.broker import BrokerListener
from api_environment.skyhaul import Skyhaul, SkyhaulWithSandboxes
from skyhaul_fleet_core.models import (
    Command,
    CommandStatus,
    Drone,
    Mission,
    MissionState,
    Sandbox,
    SandboxState,
)
from sqlalchemy import select

from tests.client.models import GeoPoint, Waypoint
from tests.client.models import SandboxState as RunState

pytestmark = pytest.mark.integration

S = SandboxState
STARTS_PER_HOUR = 5  # Config's SANDBOX_STARTS_PER_USER, which an admin goes past
OUTSIDE_THE_DEMO_AREA = GeoPoint(lat=31.9, lon=34.8)


@pytest.fixture(autouse=True)
def _no_live_sandboxes(skyhaul_with_sandboxes: SkyhaulWithSandboxes) -> Iterator[None]:
    """Every test starts and ends with no live sandbox, so the capacity sum is its own."""
    skyhaul_with_sandboxes.sandboxes.end_live()
    yield
    skyhaul_with_sandboxes.sandboxes.end_live()


def _sandbox_row(skyhaul: Skyhaul, namespace: str) -> Sandbox:
    with skyhaul.db.session() as db:
        return db.scalars(select(Sandbox).where(Sandbox.namespace == namespace)).one()


def test_a_start_answers_starting_and_patrols_wait_for_every_first_heartbeat(
    skyhaul_with_sandboxes: SkyhaulWithSandboxes, broker: BrokerListener
) -> None:
    skyhaul = skyhaul_with_sandboxes
    simulator = skyhaul.sandboxes.simulator
    simulator.heartbeats = False  # the test plays the heartbeats itself
    visitor = skyhaul.new_visitor()
    points = (GeoPoint(lat=32.05, lon=34.79), GeoPoint(lat=32.1, lon=34.82))

    started = visitor.api.sandbox.start(positions=points, patrols=True)

    assert started.status_code == HTTPStatus.ACCEPTED
    run = started.data
    namespace = run.namespace
    assert (run.state, run.drone_ids, run.error) == (
        RunState.STARTING,
        (f"{namespace}-d001", f"{namespace}-d002"),
        None,
    )
    for drone_id in run.drone_ids:
        broker.listen(drone_id)  # a bound queue, so the patrol's commands are routable
    simulator.wait_for(lambda fake: len(fake.drones.get(namespace, [])) == 2)
    # Spawned where asked and registered, and no patrol before a heartbeat.
    spawned = [home for spawned_in, home in simulator.spawns if spawned_in == namespace]
    assert spawned == [point.model_dump() for point in points]
    assert skyhaul.db.count_rows(Drone, namespace) == 2
    for drone_id in run.drone_ids:  # registered by the system, not by the visitor
        (registered,) = skyhaul.db.audit_entries(action="drone.create", target_id=drone_id)
        assert (registered.actor_user_id, registered.data["actor"]) == (None, "system:sandbox")
    assert visitor.api.sandbox.current().data.state is RunState.STARTING
    assert all(visitor.api.missions.list(drone_id=d).data.items == () for d in run.drone_ids)

    for drone_id in run.drone_ids:
        simulator.heartbeat(drone_id)
    skyhaul.sandboxes.settle()

    current = visitor.api.sandbox.current().data
    assert (current.state, current.patrols) == (RunState.RUNNING, True)
    assert current.idle_expires_at is not None
    for drone_id in run.drone_ids:
        (patrol,) = visitor.api.missions.list(drone_id=drone_id).data.items
        assert patrol.created_by == visitor.user.id
        # The drone was LANDED when its patrol launched, so ARM went first (newest is first).
        assert visitor.api.drones.commands(drone_id).data.items[-1].type == "ARM"


def test_a_heartbeat_timeout_ends_failed_and_resets_the_namespace(
    skyhaul_with_sandboxes_on: Callable[..., AbstractContextManager[SkyhaulWithSandboxes]],
) -> None:
    with skyhaul_with_sandboxes_on(sandbox_heartbeat_timeout_s=0.5) as skyhaul:
        simulator = skyhaul.sandboxes.simulator
        simulator.heartbeats = False  # the drones never report
        visitor = skyhaul.new_visitor()

        namespace = visitor.api.sandbox.start(drone_count=1).data.namespace
        skyhaul.sandboxes.settle()

        failed = visitor.api.sandbox.current().data
        assert (failed.state, failed.error, failed.idle_expires_at) == (
            RunState.FAILED,
            "heartbeat_timeout",
            None,
        )
        assert namespace in simulator.resets
        assert simulator.drones.get(namespace) is None
        assert skyhaul.db.count_rows(Drone, namespace) == 0


def test_a_fly_to_outside_the_demo_area_is_422_and_sends_nothing(
    skyhaul_with_sandboxes: SkyhaulWithSandboxes,
) -> None:
    # #273: refused before the drone would arm and take off for a GOTO it cannot fly.
    skyhaul = skyhaul_with_sandboxes
    visitor = skyhaul.new_visitor()
    (drone_id,) = skyhaul.sandboxes.start_for(visitor.api).drone_ids

    response = visitor.api.drones.fly_to(drone_id, OUTSIDE_THE_DEMO_AREA, 20)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.error == "validation_failed"
    assert visitor.api.drones.commands(drone_id).data.items == ()


def test_stop_is_idempotent_and_clears_the_simulator_redis_and_the_rows(
    skyhaul_with_sandboxes: SkyhaulWithSandboxes, broker: BrokerListener
) -> None:
    skyhaul = skyhaul_with_sandboxes
    simulator = skyhaul.sandboxes.simulator
    visitor = skyhaul.new_visitor()
    run = skyhaul.sandboxes.start_for(visitor.api, drone_count=2)
    namespace, drone_id = run.namespace, run.drone_ids[0]
    broker.listen(drone_id)  # a bound queue, so the mandatory publish is routable
    # Spends from the sandbox's limiter bucket.
    assert visitor.api.drones.send(drone_id, "LAND").status_code == HTTPStatus.ACCEPTED
    assert len(skyhaul.redis.live_states(namespace)) == 2
    assert skyhaul.redis.sandbox_limits(namespace)

    first = visitor.api.sandbox.stop()
    assert first.status_code == HTTPStatus.ACCEPTED
    assert first.data.state is RunState.STOPPING
    # Again: 202 while it stops, or 204 once it has.
    assert visitor.api.sandbox.stop().status_code in {HTTPStatus.ACCEPTED, HTTPStatus.NO_CONTENT}
    skyhaul.sandboxes.settle()
    assert visitor.api.sandbox.stop().status_code == HTTPStatus.NO_CONTENT  # nothing left to stop

    stopped = visitor.api.sandbox.current().data
    assert (stopped.state, stopped.error) == (RunState.STOPPED, None)
    assert simulator.drones.get(namespace) is None
    assert skyhaul.db.count_rows(Drone, namespace) == 0
    assert skyhaul.db.count_rows(Command, namespace) == 0
    assert skyhaul.redis.live_states(namespace) == []
    assert skyhaul.redis.sandbox_limits(namespace) == []
    # The visitor now sees no fleet at all.
    assert visitor.api.drones.list().data.items == ()


def test_capacity_is_503_above_40_drones_across_all_sandboxes(
    skyhaul_with_sandboxes: SkyhaulWithSandboxes,
) -> None:
    skyhaul = skyhaul_with_sandboxes
    for _ in range(4):
        skyhaul.seed.add_sandbox(skyhaul.new_visitor().user.id, S.RUNNING, drone_count=9)  # 36
    visitor = skyhaul.new_visitor()

    full = visitor.api.sandbox.start(drone_count=5)  # 41

    assert full.status_code == HTTPStatus.SERVICE_UNAVAILABLE
    assert full.error == "sandbox_capacity"
    assert visitor.api.sandbox.current().status_code == HTTPStatus.NOT_FOUND
    assert visitor.api.sandbox.start(drone_count=4).data.drone_count == 4  # 40
    skyhaul.sandboxes.settle()


def test_the_daily_cap_per_client_ip_is_429_and_counts_only_started_sandboxes(
    skyhaul_with_sandboxes_on: Callable[..., AbstractContextManager[SkyhaulWithSandboxes]],
) -> None:
    with skyhaul_with_sandboxes_on(sandbox_daily_per_ip=2) as skyhaul:
        first, second, third = (skyhaul.new_visitor() for _ in range(3))
        invalid = first.api.sandbox.start(body={"drone_count": 0})  # does not count
        assert invalid.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
        assert invalid.error == "validation_failed"
        assert first.api.sandbox.start(drone_count=1).status_code == HTTPStatus.ACCEPTED
        assert second.api.sandbox.start(drone_count=1).status_code == HTTPStatus.ACCEPTED

        capped = third.api.sandbox.start(drone_count=1)

        assert capped.status_code == HTTPStatus.TOO_MANY_REQUESTS
        assert capped.error == "sandbox_daily_limit"
        assert "retry-after" in capped.headers
        skyhaul.sandboxes.settle()


def test_a_visitor_starts_at_most_5_sandboxes_an_hour_new_simulation_included(
    skyhaul_with_sandboxes_on: Callable[..., AbstractContextManager[SkyhaulWithSandboxes]],
) -> None:
    with skyhaul_with_sandboxes_on(sandbox_daily_per_ip=STARTS_PER_HOUR + 5) as skyhaul:
        visitor = skyhaul.new_visitor()
        # The first start, then New simulation four times: each stops the one running.
        for _ in range(STARTS_PER_HOUR):
            assert visitor.api.sandbox.start(drone_count=1).status_code == HTTPStatus.ACCEPTED
            skyhaul.sandboxes.settle()

        capped = visitor.api.sandbox.start(drone_count=1)

        assert capped.status_code == HTTPStatus.TOO_MANY_REQUESTS
        assert capped.error == "rate_limited"
        assert "retry-after" in capped.headers


def test_an_admin_starts_sandboxes_past_the_daily_and_hourly_allowance(
    skyhaul_with_sandboxes_on: Callable[..., AbstractContextManager[SkyhaulWithSandboxes]],
) -> None:
    with skyhaul_with_sandboxes_on(sandbox_daily_per_ip=1) as skyhaul:
        visitor, other = skyhaul.new_visitor(), skyhaul.new_visitor()
        admin = skyhaul.admin
        assert visitor.api.sandbox.start(drone_count=1).status_code == HTTPStatus.ACCEPTED
        capped = other.api.sandbox.start(drone_count=1)
        assert capped.status_code == HTTPStatus.TOO_MANY_REQUESTS
        assert capped.error == "sandbox_daily_limit"
        skyhaul.sandboxes.settle()

        # Same address, past the day's allowance, and more starts than the hourly one.
        for _ in range(STARTS_PER_HOUR + 1):
            assert admin.api.sandbox.start(drone_count=1).status_code == HTTPStatus.ACCEPTED
            skyhaul.sandboxes.settle()


def test_new_simulation_stops_the_running_one_and_starts_a_new_namespace(
    skyhaul_with_sandboxes: SkyhaulWithSandboxes,
) -> None:
    skyhaul = skyhaul_with_sandboxes
    visitor = skyhaul.new_visitor()
    old = skyhaul.sandboxes.start_for(visitor.api).namespace

    # 409 while it is still starting is the race tests'; a RUNNING one restarts.
    new = visitor.api.sandbox.start(drone_count=2).data

    assert new.namespace != old
    assert new.state is RunState.STARTING
    assert _sandbox_row(skyhaul, old).state is S.STOPPED
    assert old in skyhaul.sandboxes.simulator.resets
    assert skyhaul.db.count_rows(Drone, old) == 0
    skyhaul.sandboxes.settle()
    current = visitor.api.sandbox.current().data
    assert (current.namespace, current.state) == (new.namespace, RunState.RUNNING)
    assert {d.id for d in visitor.api.drones.list().data.items} == set(new.drone_ids)


def _add_command_and_mission(
    skyhaul: Skyhaul, drone_id: str, owner_id: str, waypoint: dict[str, float], key: str
) -> None:
    """A command and a mission that ``owner_id`` once sent with the idempotency key ``key``."""
    owner = uuid.UUID(owner_id)
    with skyhaul.db.session() as db:
        db.add(
            Command(
                id=uuid.uuid4(),
                drone_id=drone_id,
                type="LAND",
                payload={},
                correlation_id=uuid.uuid4(),
                status=CommandStatus.SENT,
                requested_by=owner,
                idempotency_key=key,
            )
        )
        db.add(
            Mission(
                drone_id=drone_id,
                state=MissionState.PLANNED,
                waypoints=[waypoint],
                correlation_id=uuid.uuid4(),
                created_by=owner,
                idempotency_key=key,
            )
        )
        db.commit()


def test_an_idempotency_key_used_in_an_earlier_namespace_is_409_not_500(
    skyhaul_with_sandboxes: SkyhaulWithSandboxes,
) -> None:
    """#82: rows of the visitor's earlier namespace keep their (user, key) pair; the scoped
    lookup cannot see them."""
    skyhaul = skyhaul_with_sandboxes
    visitor = skyhaul.new_visitor()
    earlier = skyhaul.seed.add_sandbox(visitor.user.id, S.FAILED)
    leftover, key = f"{earlier.namespace}-d001", "reused-key"
    where = {"lat": 32.07, "lon": 34.8, "altitude_m": 30.0}
    skyhaul.seed.add_drone(leftover)
    _add_command_and_mission(skyhaul, leftover, visitor.user.id, where, key)
    (drone_id,) = skyhaul.sandboxes.start_for(visitor.api).drone_ids

    command = visitor.api.drones.send(drone_id, "LAND", idempotency_key=key)
    mission = visitor.api.missions.create(
        drone_id, [Waypoint(**where)], start=False, idempotency_key=key
    )

    assert command.status_code == HTTPStatus.CONFLICT
    assert command.error == "idempotency_key_reused"
    assert earlier.namespace not in str(command)
    assert mission.status_code == HTTPStatus.CONFLICT
    assert mission.error == "idempotency_key_reused"
    assert earlier.namespace not in str(mission)


def test_activity_moves_the_idle_expiry_at_most_every_30_s(
    skyhaul_with_sandboxes: SkyhaulWithSandboxes,
) -> None:
    skyhaul = skyhaul_with_sandboxes
    visitor = skyhaul.new_visitor()
    sandbox = skyhaul.seed.add_sandbox(visitor.user.id, S.RUNNING, age=timedelta(minutes=5))
    before = _sandbox_row(skyhaul, sandbox.namespace).last_activity_at

    current = visitor.api.sandbox.current().data

    moved = _sandbox_row(skyhaul, sandbox.namespace).last_activity_at
    assert moved > before + timedelta(minutes=4)
    assert current.idle_expires_at is not None
    # Within 30 s nothing is written again.
    assert visitor.api.drones.list().status_code == HTTPStatus.OK
    assert _sandbox_row(skyhaul, sandbox.namespace).last_activity_at == moved


def test_a_read_the_app_marks_as_automatic_does_not_count_as_activity(
    skyhaul_with_sandboxes: SkyhaulWithSandboxes,
) -> None:
    """The resync after a reconnect or token refresh must not keep a forgotten tab's
    sandbox alive (issue 123)."""
    skyhaul = skyhaul_with_sandboxes
    visitor = skyhaul.new_visitor()
    sandbox = skyhaul.seed.add_sandbox(visitor.user.id, S.RUNNING, age=timedelta(minutes=5))
    before = _sandbox_row(skyhaul, sandbox.namespace).last_activity_at

    assert visitor.api.drones.list(automatic=True).status_code == HTTPStatus.OK

    assert _sandbox_row(skyhaul, sandbox.namespace).last_activity_at == before
    assert visitor.api.drones.list().status_code == HTTPStatus.OK
    assert _sandbox_row(skyhaul, sandbox.namespace).last_activity_at > before + timedelta(minutes=4)


def test_an_admins_sandbox_runs_like_a_visitors_and_a_stop_clears_its_fault_counter(
    skyhaul_with_sandboxes: SkyhaulWithSandboxes, broker: BrokerListener
) -> None:
    """#111: start, activity and the per-sandbox fault counter (cleared by the stop) work for
    an admin as for a visitor. Their commands keep the staff counter. The reaper expiring an
    idle admin's sandbox is in ``test_sandbox_reaper.py``."""
    skyhaul = skyhaul_with_sandboxes
    admin = skyhaul.admin
    run = skyhaul.sandboxes.start_for(admin.api)
    namespace, drone_id = run.namespace, run.drone_ids[0]

    skyhaul.sandboxes.idle_for(namespace, timedelta(minutes=5))
    assert admin.api.drones.list().status_code == HTTPStatus.OK  # any request is activity
    assert skyhaul.db.sandbox_idle_time(namespace) < timedelta(minutes=1)

    broker.listen(drone_id)  # a bound queue, so the mandatory publish is routable
    assert admin.api.drones.send(drone_id, "LAND").status_code == HTTPStatus.ACCEPTED
    assert admin.api.sandbox.fault(drone_id, "NACK_NEXT").status_code == HTTPStatus.ACCEPTED
    # The fault counter is the sandbox's; the command went to the admin's per-user counter.
    (limit,) = skyhaul.redis.sandbox_limits(namespace)
    assert f"rl:sbx:{namespace}:faults" in limit
    assert (drone_id, {"kind": "NACK_NEXT", "count": 1}) in skyhaul.sandboxes.simulator.faults

    assert admin.api.sandbox.stop().status_code == HTTPStatus.ACCEPTED
    skyhaul.sandboxes.settle()

    assert namespace in skyhaul.sandboxes.simulator.resets
    assert skyhaul.redis.sandbox_limits(namespace) == []


# The human check (#314): Cloudflare Turnstile's siteverify, faked on a port of its own.
GOOD_TOKEN = secrets.token_urlsafe(24)  # what the fake Cloudflare accepts
FORGED = secrets.token_urlsafe(24)  # what it refuses
SITE_KEY = "0x4AAAAAAAtest-site-key"
TURNSTILE_SECRET = secrets.token_urlsafe(24)
NOBODY = "http://127.0.0.1:9/siteverify"  # the discard port: nothing listens there
REFUSED_CHECKS_A_MINUTE = 10


class FakeSiteverify(BaseHTTPRequestHandler):
    """Cloudflare's siteverify: accepts GOOD_TOKEN with the right secret, refuses the rest."""

    seen: ClassVar[list[dict[str, list[str]]]] = []

    def do_POST(self) -> None:
        form = urllib.parse.parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
        FakeSiteverify.seen.append(form)
        good = form.get("secret") == [TURNSTILE_SECRET] and form.get("response") == [GOOD_TOKEN]
        body = {"success": good, "error-codes": [] if good else ["invalid-input-response"]}
        payload = json.dumps(body).encode()
        self.send_response(HTTPStatus.OK)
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


def _human_check(verify_url: str) -> dict[str, str]:
    """The settings that turn the check on, with ``verify_url`` in Cloudflare's place."""
    return {
        "turnstile_site_key": SITE_KEY,
        "turnstile_secret_key": TURNSTILE_SECRET,
        "turnstile_verify_url": verify_url,
    }


def test_with_the_human_check_on_a_visitor_starts_only_with_a_token_cloudflare_accepts(
    skyhaul_with_sandboxes_on: Callable[..., AbstractContextManager[SkyhaulWithSandboxes]],
    siteverify: str,
) -> None:
    with skyhaul_with_sandboxes_on(**_human_check(siteverify)) as skyhaul:
        visitor = skyhaul.new_visitor()
        assert visitor.api.sandbox.challenge().data.site_key == SITE_KEY

        without_token = visitor.api.sandbox.start(drone_count=1)
        forged = visitor.api.sandbox.start(drone_count=1, challenge_token=FORGED)

        assert without_token.status_code == HTTPStatus.FORBIDDEN
        assert forged.status_code == HTTPStatus.FORBIDDEN
        assert forged.error == "challenge_failed"
        assert visitor.api.sandbox.current().status_code == HTTPStatus.NOT_FOUND

        accepted = visitor.api.sandbox.start(drone_count=1, challenge_token=GOOD_TOKEN)
        assert accepted.status_code == HTTPStatus.ACCEPTED
        # Cloudflare was asked with the token and the server's secret: the fake refuses others.
        assert [form["response"] for form in FakeSiteverify.seen] == [[FORGED], [GOOD_TOKEN]]
        skyhaul.sandboxes.settle()


def test_the_admin_is_not_checked_and_no_keys_means_no_check(
    skyhaul_with_sandboxes_on: Callable[..., AbstractContextManager[SkyhaulWithSandboxes]],
    siteverify: str,
) -> None:
    with skyhaul_with_sandboxes_on(**_human_check(siteverify)) as skyhaul:
        admin = skyhaul.admin
        assert admin.api.sandbox.start(drone_count=1).status_code == HTTPStatus.ACCEPTED
        skyhaul.sandboxes.settle()
    with skyhaul_with_sandboxes_on(turnstile_site_key="", turnstile_secret_key="") as skyhaul:
        visitor = skyhaul.new_visitor()
        assert visitor.api.sandbox.challenge().status_code == HTTPStatus.NOT_FOUND
        assert visitor.api.sandbox.start(drone_count=1).status_code == HTTPStatus.ACCEPTED
        skyhaul.sandboxes.settle()
    assert FakeSiteverify.seen == []


def test_an_unreachable_siteverify_is_503_and_starts_nothing(
    skyhaul_with_sandboxes_on: Callable[..., AbstractContextManager[SkyhaulWithSandboxes]],
) -> None:
    with skyhaul_with_sandboxes_on(**_human_check(NOBODY)) as skyhaul:
        visitor = skyhaul.new_visitor()

        response = visitor.api.sandbox.start(drone_count=1, challenge_token=GOOD_TOKEN)

        assert response.status_code == HTTPStatus.SERVICE_UNAVAILABLE
        assert response.error == "challenge_unavailable"
        assert visitor.api.sandbox.current().status_code == HTTPStatus.NOT_FOUND


def test_after_ten_refused_checks_a_minute_the_address_is_429_before_cloudflare_is_asked(
    skyhaul_with_sandboxes_on: Callable[..., AbstractContextManager[SkyhaulWithSandboxes]],
    siteverify: str,
) -> None:
    with skyhaul_with_sandboxes_on(**_human_check(siteverify)) as skyhaul:
        visitor = skyhaul.new_visitor()
        for _ in range(REFUSED_CHECKS_A_MINUTE):
            forged = visitor.api.sandbox.start(drone_count=1, challenge_token=FORGED)
            assert forged.status_code == HTTPStatus.FORBIDDEN
            assert forged.error == "challenge_failed"

        # A new visitor session from the same address is counted too.
        newcomer = skyhaul.new_visitor()
        limited = newcomer.api.sandbox.start(drone_count=1, challenge_token=FORGED)

        assert limited.status_code == HTTPStatus.TOO_MANY_REQUESTS
        assert limited.error == "rate_limited"
        assert len(FakeSiteverify.seen) == REFUSED_CHECKS_A_MINUTE
