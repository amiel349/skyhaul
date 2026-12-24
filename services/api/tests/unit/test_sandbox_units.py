"""The sandbox manager's pure parts (#85, ADR 0019): namespaces, start points and patrols in
the demo area, the start body, the ``Sandbox`` shape, the settings, the control client's
handling of the token, and the fixed fault bodies (#86). The flows run over HTTP in
``api/sandboxes/test_sandboxes.py``, and the reaper in ``integration/test_sandbox_reaper.py``."""

from __future__ import annotations

import json
import random
import secrets
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
import yaml
from flask import Flask
from jsonschema import Draft202012Validator
from marshmallow import ValidationError
from skyhaul_api.auth.tokens import TOKEN_TTL, expiry, issue_for, verify_claims
from skyhaul_api.config import load_config
from skyhaul_api.sandbox import SANDBOX_KEY
from skyhaul_api.sandbox import area as geo
from skyhaul_api.sandbox.control import FAULT_BODIES, ControlError, FaultAction, HttpControlClient
from skyhaul_api.sandbox.manager import sandbox_json
from skyhaul_api.sandbox.routes import SandboxFaultSchema, SandboxStartSchema
from skyhaul_fleet_core.models import Sandbox, SandboxError, SandboxState
from skyhaul_fleet_core.namespaces import is_reserved
from skyhaul_fleet_core.settings import SettingsError

AREA_FILE = Path(__file__).resolve().parents[4] / "contracts" / "geo" / "demo-area.v1.json"
AREA = geo.load_area(AREA_FILE)
BASE_ENV = {
    "DATABASE_URL": "postgresql+psycopg://u@db/x",
    "REDIS_URL": "redis://redis:6379/0",
    "JWT_SECRET": "j" * 32,
    "RABBITMQ_HOST": "mq",
    "RABBITMQ_USER": "u",
    "RABBITMQ_PASSWORD": "p",
}


def schema_validator(contract: dict[str, Any], name: str) -> Draft202012Validator:
    schema = {**contract["components"]["schemas"][name], "components": contract["components"]}
    return Draft202012Validator(schema)


def test_a_namespace_is_sb_plus_ten_base32_characters_and_never_repeats() -> None:
    names = {geo.new_namespace() for _ in range(500)}
    assert len(names) == 500
    assert all(name.startswith("sb") and len(name) == 12 for name in names)
    assert all(set(name[2:]) <= set("abcdefghijklmnopqrstuvwxyz234567") for name in names)
    assert all(is_reserved(name) for name in names)
    assert not is_reserved("dev")
    assert not is_reserved("s1")


def test_random_points_and_patrols_stay_inside_the_demo_area() -> None:
    # The file the manager finds by itself is the contract's.
    assert geo.find_area_file() == AREA_FILE
    points = geo.random_positions(200, AREA, random.Random(5))  # noqa: S311 - test points
    assert len(points) == 200
    assert all(AREA.contains(point) for point in points)
    corner = {"lat": AREA.lat_max, "lon": AREA.lon_min}
    for index, home in enumerate([*points[:10], corner]):
        waypoints = geo.patrol(home, index, AREA)
        assert len(waypoints) == geo.PATROL_POINTS
        assert all(AREA.contains(w) and 5 <= w["altitude_m"] <= 120 for w in waypoints)
    assert geo.drone_ids("sbabcdefghij", 3) == [
        "sbabcdefghij-d001",
        "sbabcdefghij-d002",
        "sbabcdefghij-d003",
    ]


def test_the_start_body_is_checked_before_anything_reaches_the_simulator() -> None:
    schema = SandboxStartSchema(AREA)
    inside = {"lat": 32.07, "lon": 34.8}
    assert schema.load({}) == {"drone_count": 5, "patrols": False}
    assert schema.load({"drone_count": 2, "positions": [inside, inside], "patrols": True}) == {
        "drone_count": 2,
        "positions": [inside, inside],
        "patrols": True,
    }
    for body, field in (
        ({"drone_count": 0}, "drone_count"),
        ({"drone_count": 11}, "drone_count"),
        ({"drone_count": "5"}, "drone_count"),
        ({"drone_count": True}, "drone_count"),
        ({"drone_count": 5.0}, "drone_count"),
        ({"patrols": 1}, "patrols"),
        ({"namespace": "sbabcdefghij"}, "namespace"),
        ({"drone_count": 2, "positions": [inside]}, "positions"),
        ({"drone_count": 1, "positions": [{"lat": 0.0, "lon": 0.0}]}, "positions"),
        ({"positions": []}, "positions"),
    ):
        with pytest.raises(ValidationError) as refused:
            schema.load(body)
        assert field in refused.value.messages_dict, body


@pytest.mark.parametrize("state", list(SandboxState))
def test_the_sandbox_shape_is_the_contract_and_idle_expiry_shows_only_while_running(
    contract: dict[str, Any], state: SandboxState
) -> None:
    active = datetime(2026, 11, 29, 12, tzinfo=UTC)
    error = SandboxError.HEARTBEAT_TIMEOUT.value if state is SandboxState.FAILED else None
    sandbox = Sandbox(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        namespace="sbabcdefghij",
        state=state,
        drone_count=2,
        options={"positions": [], "patrols": True},
        last_activity_at=active,
        error=error,
    )
    body = sandbox_json(sandbox, idle_s=600)
    schema_validator(contract, "SandboxUpdatedEvent").validate(body)
    expected = (active + timedelta(minutes=10)).isoformat()
    assert body["idle_expires_at"] == (expected if state is SandboxState.RUNNING else None)
    assert body["drone_ids"] == ["sbabcdefghij-d001", "sbabcdefghij-d002"]
    assert str(sandbox.user_id) not in json.dumps(body)


def test_sandboxes_off_read_no_simulator_setting_and_on_require_both(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name, value in BASE_ENV.items():
        monkeypatch.setenv(name, value)
    for name in ("SANDBOX_ENABLED", "SIM_CONTROL_URL", "SIM_CONTROL_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    off = load_config()
    assert (off.sandbox_enabled, off.sim_control_url, off.sim_control_token) == (False, "", "")

    monkeypatch.setenv("SANDBOX_ENABLED", "true")
    with pytest.raises(SettingsError, match="SIM_CONTROL_URL"):
        load_config()
    monkeypatch.setenv("SIM_CONTROL_URL", "http://user:pw@sim:8100")
    with pytest.raises(SettingsError, match="SIM_CONTROL_URL") as refused:
        load_config()
    assert "pw" not in str(refused.value)
    monkeypatch.setenv("SIM_CONTROL_URL", "http://drone-sim-demo:8100/")
    with pytest.raises(SettingsError, match="SIM_CONTROL_TOKEN"):
        load_config()
    token = secrets.token_urlsafe(32)
    monkeypatch.setenv("SIM_CONTROL_TOKEN", token)
    on = load_config()
    assert (on.sandbox_enabled, on.sim_control_url) == (True, "http://drone-sim-demo:8100")
    assert (on.sandbox_max_drones_total, on.sandbox_idle_s, on.sandbox_daily_per_ip) == (
        40,
        600,
        10,
    )
    assert token not in repr(on)


def test_the_turnstile_keys_come_together_and_the_secret_stays_out_of_repr(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name, value in BASE_ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("SANDBOX_ENABLED", "true")
    monkeypatch.setenv("SIM_CONTROL_URL", "http://drone-sim-demo:8100")
    monkeypatch.setenv("SIM_CONTROL_TOKEN", secrets.token_urlsafe(32))
    for name in ("TURNSTILE_SITE_KEY", "TURNSTILE_SECRET_KEY"):
        monkeypatch.delenv(name, raising=False)
    assert load_config().turnstile_secret_key == ""  # no keys: no check

    monkeypatch.setenv("TURNSTILE_SITE_KEY", "0x4AAAAAAAsite")
    with pytest.raises(SettingsError, match="go together"):
        load_config()
    secret = secrets.token_urlsafe(24)
    monkeypatch.setenv("TURNSTILE_SECRET_KEY", secret)
    on = load_config()
    assert (on.turnstile_site_key, on.turnstile_secret_key) == ("0x4AAAAAAAsite", secret)
    assert secret not in repr(on)


def test_with_sandboxes_off_no_manager_or_reaper_exists(app: Flask) -> None:
    assert app.extensions["skyhaul.config"].sandbox_enabled is False
    assert SANDBOX_KEY not in app.extensions


class Recorder(BaseHTTPRequestHandler):
    """A stand-in simulator: answers from ``self.server.plan`` and records each request."""

    server: Any

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", 0))
        self.server.seen.append(
            (self.path, self.headers.get("Authorization"), json.loads(self.rfile.read(length)))
        )
        status, headers, body = self.server.plan.pop(0)
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def log_message(self, *_args: Any) -> None:
        pass


@contextmanager
def serve(plan: list[tuple[int, dict[str, str], Any]]) -> Iterator[ThreadingHTTPServer]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Recorder)
    server.plan, server.seen = plan, []  # type: ignore[attr-defined]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def other() -> Iterator[ThreadingHTTPServer]:
    with serve([(HTTPStatus.OK, {}, {})]) as server:
        yield server


def test_the_control_client_sends_fixed_bodies_and_never_leaks_the_token(
    other: ThreadingHTTPServer,
) -> None:
    token = secrets.token_urlsafe(32)
    marker = "simulator-text-that-must-not-leak"
    elsewhere = f"http://127.0.0.1:{other.server_port}/drones"
    plan = [
        (HTTPStatus.CREATED, {}, {"drones": [{"drone_id": "sbabcdefghij-d001"}]}),
        (HTTPStatus.SERVICE_UNAVAILABLE, {}, {"error": "x", "detail": marker}),
        (HTTPStatus.OK, {}, {"namespace": "sbabcdefghij", "epoch": 2}),
        (HTTPStatus.CONFLICT, {}, {"error": "conflict", "detail": marker}),
        (HTTPStatus.TEMPORARY_REDIRECT, {"Location": elsewhere}, {}),
    ]
    home = {"lat": 32.07, "lon": 34.8}
    with serve(plan) as server:
        client = HttpControlClient(f"http://127.0.0.1:{server.server_port}", token)
        assert client.spawn("sbabcdefghij", home) == "sbabcdefghij-d001"
        client.reset("sbabcdefghij")  # a 503 is retried
        with pytest.raises(ControlError) as refused:
            client.spawn("sbabcdefghij", home)
        with pytest.raises(ControlError) as redirected:
            client.spawn("sbabcdefghij", home)
        with pytest.raises(ValueError, match="sandbox namespace"):
            client.spawn("dev", home)  # never sent
        seen = server.seen  # type: ignore[attr-defined]
    failures = [str(refused.value), str(redirected.value)]
    assert failures == ["spawn: HTTP 409", "spawn: HTTP 307"]

    assert [path for path, _, _ in seen] == ["/drones", "/reset", "/reset", "/drones", "/drones"]
    assert all(auth == f"Bearer {token}" for _, auth, _ in seen)
    assert seen[0][2] == {"namespace": "sbabcdefghij", "count": 1, "home": home}
    assert seen[1][2] == {"namespace": "sbabcdefghij"}
    # The redirect target never saw a request, so never the token.
    assert other.seen == []  # type: ignore[attr-defined]
    for text in (*failures, repr(client)):
        assert token not in text
        assert marker not in text
        assert "127.0.0.1" not in text


def test_an_access_token_never_outlives_its_session_family() -> None:
    now = datetime.now(UTC)
    family_end = now + timedelta(minutes=4)
    assert expiry(now) == now + TOKEN_TTL
    assert expiry(now, family_end) == family_end
    assert expiry(now, now + timedelta(days=1)) == now + TOKEN_TTL
    secret = secrets.token_hex(32)
    token = issue_for({"sub": str(uuid.uuid4()), "role": "visitor"}, secret, now, family_end)
    assert verify_claims(token, secret).expires_at <= family_end


SIM_OPENAPI = Path(__file__).resolve().parents[3] / "drone_sim" / "openapi.yaml"
FAULT_EXAMPLES = AREA_FILE.parents[1] / "examples" / "api" / "SandboxFault"


def test_each_fault_action_sends_one_fixed_body_the_simulator_accepts() -> None:
    """#86: the action picks the body, the simulator's own schema takes it, every fault that
    lasts ends by itself, and no other request value gets through."""
    expected = {
        FaultAction.LINK_LOSS_30S: {"kind": "LINK_LOSS", "duration_s": 30},
        FaultAction.NACK_NEXT: {"kind": "NACK_NEXT", "count": 1},
        FaultAction.BATTERY_DRAIN: {"kind": "BATTERY_DRAIN", "factor": 20, "duration_s": 60},
    }
    assert {action: dict(body) for action, body in FAULT_BODIES.items()} == expected
    simulator = yaml.safe_load(SIM_OPENAPI.read_text())
    schemas = simulator["components"]["schemas"]
    fault_request = Draft202012Validator(
        {**schemas["FaultRequest"], "components": simulator["components"]}
    )
    for body in expected.values():
        fault_request.validate(body)
        assert body["kind"] == "NACK_NEXT" or body["duration_s"] is not None

    drone = "sbabcdefghij-d002"
    plan = [
        (HTTPStatus.CREATED, {}, {"fault": {"kind": "x", "expires_in_s": None}}) for _ in expected
    ]
    with serve(plan) as server:
        client = HttpControlClient(f"http://127.0.0.1:{server.server_port}", "t" * 32)
        for action in expected:
            client.add_fault(drone, action)
        for outside in ("dev-d001", "sbabcdefghij-d002/../../reset"):
            with pytest.raises(ValueError, match=r"^not a (drone id|sandbox namespace)$"):
                client.add_fault(outside, FaultAction.NACK_NEXT)  # never sent
        seen = server.seen  # type: ignore[attr-defined]
    assert [(path, body) for path, _, body in seen] == [
        (f"/drones/{drone}/faults", body) for body in expected.values()
    ]

    # The request body is the drone and the action only (the contract's examples).
    schema = SandboxFaultSchema()
    valid = json.loads((FAULT_EXAMPLES / "valid" / "link-loss.json").read_text())
    assert schema.load(valid) == {**valid, "action": FaultAction.LINK_LOSS_30S}
    invalid = sorted((FAULT_EXAMPLES / "invalid").glob("*.json"))
    assert len(invalid) == 3
    for example in invalid:
        with pytest.raises(ValidationError):
            schema.load(json.loads(example.read_text()))
