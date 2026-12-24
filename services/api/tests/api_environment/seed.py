from __future__ import annotations

import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from skyhaul_api.auth.passwords import hash_password
from skyhaul_api.sandbox import area as geo
from skyhaul_fleet_core.models import (
    Alert,
    AlertCode,
    AlertSeverity,
    AlertSource,
    Command,
    CommandStatus,
    Drone,
    Mission,
    MissionEvent,
    MissionState,
    Role,
    Sandbox,
    SandboxState,
    Telemetry,
    User,
)
from stack_support import PASSWORD

from tests.client.client import Credentials
from tests.client.redaction import Redactor

from .database import Database
from .redis_state import RedisState


@dataclass(frozen=True)
class SandboxRows:
    """A RUNNING sandbox with one of each row its owner can reach: a drone, a mission with an
    event, a live alert and a removed one, a command and a telemetry row."""

    namespace: str
    drone: str
    mission: str
    alert: str
    removed_alert: str
    command: str

    def ids(self) -> set[str]:
        return {self.drone, self.mission, self.alert, self.removed_alert, self.command}


class SeedData:
    """Test data, written straight to Postgres and Redis: what a test needs before its first
    request. The drones are rows only: no simulator flies them, so none of them answers."""

    def __init__(self, db: Database, redis: RedisState, redactor: Redactor) -> None:
        self._db = db
        self._redis = redis
        self._redactor = redactor

    def add_user(self, role: Role) -> Credentials:
        """A new staff user who is not signed in: for the sign-in tests, which count logins.
        ``skyhaul.new_actor(role)`` is one who is."""
        email = f"{role.value}-{uuid.uuid4().hex[:8]}@example.com"
        with self._db.session() as db:
            db.add(User(email=email, password_hash=hash_password(PASSWORD), role=role))
            db.commit()
        return Credentials(email, self._redactor.secret(PASSWORD))

    def add_drone(self, drone_id: str | None = None, *, flight_state: str | None = None) -> str:
        """A registered drone, in a namespace of its own unless ``drone_id`` names one; returns
        its id. ``flight_state`` is what the ingestor last heard from it."""
        drone_id = drone_id or f"m{secrets.token_hex(4)}-d001"
        with self._db.session() as db:
            db.add(Drone(id=drone_id, name="Test drone", home_lat=32.0, home_lon=34.8))
            db.commit()
        if flight_state is not None:
            self._redis.set_live_state(drone_id, {"flight_state": flight_state})
        return drone_id

    def add_sandbox(
        self,
        owner_id: str,
        state: SandboxState,
        *,
        drone_count: int = 1,
        age: timedelta = timedelta(0),
    ) -> Sandbox:
        """A sandbox row as the manager leaves it, ``age`` old (its last activity and state
        change), with no drone in the simulator: other owners' load, an earlier run, or a run
        idle for minutes, which no request reaches without waiting."""
        when = datetime.now(UTC) - age
        sandbox = Sandbox(
            user_id=uuid.UUID(owner_id),
            namespace=geo.new_namespace(),
            state=state,
            drone_count=drone_count,
            options={"positions": [], "patrols": False},
            last_activity_at=when,
            state_changed_at=when,
        )
        with self._db.session() as db:
            db.add(sandbox)
            db.commit()
        return sandbox

    def add_sandbox_rows(self, owner_id: str) -> SandboxRows:
        """A RUNNING sandbox of ``owner_id`` with one of each namespaced row, written as the
        simulator, the ingestor and earlier requests would have left them (none of them runs
        in this layer). The namespace column of each row is generated from its drone."""
        namespace = self.add_sandbox(owner_id, SandboxState.RUNNING).namespace
        now = datetime.now(UTC)
        drone = f"{namespace}-d001"
        owner = uuid.UUID(owner_id)
        with self._db.session() as db:
            db.add(Drone(id=drone, name="Sandbox drone", home_lat=32.0, home_lon=34.8))
            db.flush()
            mission = Mission(
                drone_id=drone,
                state=MissionState.PLANNED,
                waypoints=[{"lat": 32.0, "lon": 34.8, "altitude_m": 30.0}],
                correlation_id=uuid.uuid4(),
                created_by=owner,
            )
            alerts = [
                Alert(
                    drone_id=drone,
                    code=AlertCode.LOW_BATTERY,
                    severity=AlertSeverity.WARNING,
                    message="Battery low",
                    source=AlertSource.DRONE,
                    raised_at=now,
                    deleted_at=deleted_at,
                    deleted_by=owner if deleted_at else None,
                )
                for deleted_at in (None, now)
            ]
            command = Command(
                id=uuid.uuid4(),
                drone_id=drone,
                type="LAND",
                payload={},
                correlation_id=uuid.uuid4(),
                status=CommandStatus.SENT,
                requested_by=owner,
            )
            db.add_all([mission, *alerts, command])
            db.flush()
            db.add(MissionEvent(mission_id=mission.id, ts=now, kind="created", data={}))
            db.add(
                Telemetry(
                    msg_id=uuid.uuid4(), drone_id=drone, type="BATTERY", ts=now, payload={"pct": 50}
                )
            )
            db.commit()
            return SandboxRows(
                namespace,
                drone,
                str(mission.id),
                str(alerts[0].id),
                str(alerts[1].id),
                str(command.id),
            )
