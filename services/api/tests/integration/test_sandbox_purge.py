"""The purge of a stopped sandbox against a writer that has not committed yet (#319), on real
Postgres: the ingestor may still be storing what the old run's drones sent. A request cannot
place the two transactions, so the test calls the purge itself."""

from __future__ import annotations

import secrets
import time
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest
from skyhaul_api import tenancy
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
    User,
)
from sqlalchemy import Engine, create_engine, func, select, text
from sqlalchemy.orm import Session
from stack_support import Stack

pytestmark = [pytest.mark.integration, pytest.mark.timeout(60)]

WAIT_S = 10.0


@pytest.fixture
def engine(stack: Stack) -> Iterator[Engine]:
    engine = create_engine(stack.database_url)
    yield engine
    engine.dispose()


def _sandbox_namespace() -> str:
    return "sb" + "".join(secrets.choice("abcdefghijklmnopqrstuvwxyz234567") for _ in range(10))


def _late_event(mission: Mission) -> MissionEvent:
    return MissionEvent(mission_id=mission.id, ts=datetime.now(UTC), kind="state_changed", data={})


def _late_alert(mission: Mission) -> Alert:
    return Alert(
        drone_id=mission.drone_id,
        msg_id=uuid.uuid4(),
        code=AlertCode.LOW_BATTERY,
        severity=AlertSeverity.WARNING,
        message="Low battery",
        source=AlertSource.DRONE,
        raised_at=datetime.now(UTC),
    )


def _late_command(mission: Mission) -> Command:
    return Command(
        id=uuid.uuid4(),
        drone_id=mission.drone_id,
        mission_id=mission.id,
        type="LAND",
        payload={},
        correlation_id=uuid.uuid4(),
        status=CommandStatus.PENDING,
        requested_by=mission.created_by,
    )


def _wait_until_blocked_by(engine: Engine, pid: int) -> None:
    """Returns once some session waits for a lock that the session ``pid`` holds."""
    waiting = text("SELECT count(*) FROM pg_stat_activity WHERE :pid = ANY(pg_blocking_pids(pid))")
    deadline = time.monotonic() + WAIT_S
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        while not connection.scalar(waiting, {"pid": pid}):
            assert time.monotonic() < deadline, "the purge never waited for the writer"
            time.sleep(0.02)


@pytest.mark.parametrize("late", [_late_event, _late_alert, _late_command])
def test_a_purge_takes_the_row_a_writer_commits_while_it_runs(
    engine: Engine,
    make_user: Callable[[Role], User],
    late: Callable[[Mission], MissionEvent | Alert | Command],
) -> None:
    namespace = _sandbox_namespace()
    drone_id = f"{namespace}-d001"
    user_id = make_user(Role.VISITOR).id

    def purge() -> int:
        with Session(engine) as session, session.begin():
            return tenancy.purge_namespace(session, namespace)

    with Session(engine, expire_on_commit=False) as writer, ThreadPoolExecutor(1) as pool:
        writer.add(Drone(id=drone_id, name="Old run", home_lat=32.0, home_lon=34.8))
        writer.flush()
        mission = Mission(
            drone_id=drone_id,
            state=MissionState.ACTIVE,
            waypoints=[],
            correlation_id=uuid.uuid4(),
            created_by=user_id,
        )
        writer.add(mission)
        writer.commit()
        writer.add(late(mission))
        writer.flush()
        pid = writer.scalar(select(func.pg_backend_pid()))
        assert pid is not None

        purged = pool.submit(purge)
        _wait_until_blocked_by(engine, pid)
        writer.commit()

        assert purged.result(WAIT_S) == 1
        assert writer.get(Drone, drone_id, populate_existing=True) is None
        assert writer.get(Mission, mission.id, populate_existing=True) is None
