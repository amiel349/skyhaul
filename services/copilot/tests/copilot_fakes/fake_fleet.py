"""A fake of the fleet API for the copilot's API-layer tests, served over HTTP.

Copilot reads the caller's identity, sandbox and fleet from the fleet API with the caller's own
bearer token. Below E2E a test runs one Skyhaul service, so this stands in for the fleet: each
test registers a ``Visitor`` under an opaque token, and the fake answers that token's requests
from the visitor's state and records them. The answers it builds itself follow
``contracts/openapi/fleet-api.v1.json``; ``test_fake_fleet.py`` validates them against it. A test
may also ``override`` one path with any status, body or headers: an outage, a redirect, or an
answer off the contract on purpose."""

from __future__ import annotations

import secrets
import threading
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from flask import Flask, Response, jsonify, request

API = "/api/v1"
NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC).isoformat().replace("+00:00", "Z")
HOME = {"lat": 32.0809, "lon": 34.7806}


def new_namespace() -> str:
    """A sandbox namespace: sb plus 10 lowercase base32 characters."""
    alphabet = "abcdefghijklmnopqrstuvwxyz234567"
    return "sb" + "".join(secrets.choice(alphabet) for _ in range(10))


def live_state(**fields: object) -> dict[str, object]:
    """A drone's live state as the fleet serves it: landed, linked, 80 %, unless ``fields`` say
    otherwise."""
    state: dict[str, object] = {
        "flight_state": "LANDED",
        "armed": False,
        "battery_pct": 80,
        "est_remaining_s": None,
        "position": None,
        "target": None,
        "mission_id": None,
        "link": "UP",
        "last_heartbeat_at": NOW,
        "last_seen_at": NOW,
        "ts": NOW,
    }
    return {**state, **fields}


def drone(
    drone_id: str,
    name: str = "Courier 1",
    home: Mapping[str, float] = HOME,
    **state: object,
) -> dict[str, object]:
    return {
        "id": drone_id,
        "name": name,
        "home": dict(home),
        "created_at": NOW,
        "state": live_state(**state),
    }


def alert(
    drone_id: str,
    code: str = "LINK_LOST",
    *,
    severity: str = "WARNING",
    message: str = "Telemetry lost",
    raised_at: str = NOW,
    acknowledged: bool = False,
) -> dict[str, object]:
    """An open alert as the fleet serves it."""
    return {
        "id": str(uuid.uuid4()),
        "drone_id": drone_id,
        "code": code,
        "severity": severity,
        "message": message,
        "value": None,
        "source": "DERIVED" if code in ("LINK_LOST", "MISSION_FAILED") else "DRONE",
        "raised_at": raised_at,
        "acknowledged_by": str(uuid.uuid4()) if acknowledged else None,
        "acknowledged_at": NOW if acknowledged else None,
        "cleared_at": None,
    }


@dataclass(frozen=True)
class Recorded:
    """One request the fake received: what copilot sent, and with which credentials."""

    method: str
    path: str
    """Below ``/api/v1/``, e.g. ``auth/me`` or ``drones/sbaaaaaaaaaa-d001``."""
    query: Mapping[str, str]
    authorization: str
    idempotency_key: str | None


@dataclass(frozen=True)
class Override:
    status: int
    body: Mapping[str, object] | None = None
    headers: Mapping[str, str] = field(default_factory=dict)


@dataclass
class Visitor:
    """One caller of copilot, as the fleet knows them: who they are, their sandbox and its
    drones, missions and alerts. ``token`` is opaque: copilot forwards it, the fake looks it up."""

    token: str = field(default_factory=lambda: secrets.token_urlsafe(24), repr=False)
    user_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    role: str = "visitor"
    is_active: bool = True
    namespace: str = field(default_factory=new_namespace)
    sandbox_state: str = "RUNNING"
    drones: list[dict[str, object]] = field(default_factory=list)
    missions: list[dict[str, object]] = field(default_factory=list)
    alerts: list[dict[str, object]] = field(default_factory=list)
    overrides: dict[str, Override] = field(default_factory=dict)
    requests: list[Recorded] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.drones:
            self.drones = [drone(f"{self.namespace}-d001")]

    @property
    def authorization(self) -> str:
        return f"Bearer {self.token}"

    @property
    def drone_ids(self) -> list[str]:
        return [str(row["id"]) for row in self.drones]

    @property
    def own(self) -> str:
        """The first drone's id."""
        return self.drone_ids[0]

    def override(
        self,
        path: str,
        status: int,
        body: Mapping[str, object] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        """Answer GET ``path`` (below ``/api/v1/``) with this instead of the visitor's state."""
        self.overrides[path] = Override(status, body, dict(headers or {}))

    def paths(self) -> list[str]:
        """The paths copilot asked for, in order."""
        return [r.path for r in self.requests]


class FakeFleet:
    """The fake's state: the visitors by token. ``app`` serves it."""

    def __init__(self) -> None:
        self._visitors: dict[str, Visitor] = {}
        self._lock = threading.Lock()
        self.app = _create_app(self)

    def add(self, visitor: Visitor | None = None) -> Visitor:
        visitor = visitor if visitor is not None else Visitor()
        with self._lock:
            self._visitors[visitor.token] = visitor
        return visitor

    def visitor(self, authorization: str) -> Visitor | None:
        scheme, _, token = authorization.partition(" ")
        if scheme != "Bearer":
            return None
        with self._lock:
            return self._visitors.get(token)


def _error(code: str, detail: str) -> dict[str, object]:
    """The contract's one error shape."""
    return {"error": code, "detail": detail, "request_id": str(uuid.uuid4())}


def _page(items: list[dict[str, object]]) -> dict[str, object]:
    return {"items": items, "next_cursor": None}


def answer(visitor: Visitor, path: str, query: Mapping[str, str]) -> tuple[int, Any]:
    """The fake's own answer to GET ``path`` for ``visitor``: what the contract test checks."""
    if path == "auth/me":
        return 200, {
            "id": visitor.user_id,
            "email": f"visitor-{visitor.user_id[:8]}@example.invalid",
            "role": visitor.role,
            "is_active": visitor.is_active,
            "created_at": NOW,
        }
    if path == "sandbox":
        return 200, {
            "namespace": visitor.namespace,
            "state": visitor.sandbox_state,
            "drone_count": len(visitor.drones),
            "drone_ids": visitor.drone_ids,
            "patrols": False,
            "idle_expires_at": None,
            "error": None,
        }
    if path == "drones":
        return 200, _page(visitor.drones)
    if path.startswith("drones/"):
        found = [row for row in visitor.drones if row["id"] == path.removeprefix("drones/")]
        return (200, found[0]) if found else (404, _error("not_found", "No drone."))
    if path == "missions":
        rows = [
            row
            for row in visitor.missions
            if all(str(row.get(name)) == value for name, value in query.items() if name in row)
        ]
        return 200, _page(rows)
    if path.startswith("missions/"):
        found = [row for row in visitor.missions if row["id"] == path.removeprefix("missions/")]
        return (200, found[0]) if found else (404, _error("not_found", "No mission."))
    if path == "alerts":
        return 200, _page(visitor.alerts)
    return 404, _error("not_found", "The fake fleet has no such route.")


def _create_app(fleet: FakeFleet) -> Flask:
    app = Flask(__name__, static_folder=None)

    @app.get(f"{API}/<path:path>")
    def read(path: str) -> tuple[Response, int]:
        authorization = request.headers.get("Authorization", "")
        visitor = fleet.visitor(authorization)
        if visitor is None:
            return jsonify(_error("unauthorized", "Unknown token.")), 401
        query = dict(request.args)
        visitor.requests.append(
            Recorded("GET", path, query, authorization, request.headers.get("Idempotency-Key"))
        )
        if (override := visitor.overrides.get(path)) is not None:
            response = jsonify(override.body) if override.body is not None else Response()
            response.headers.update(override.headers)
            return response, override.status
        status, body = answer(visitor, path, query)
        return jsonify(body), status

    return app
