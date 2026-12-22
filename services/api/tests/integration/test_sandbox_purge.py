"""The purge of a stopped sandbox against a writer that has not committed yet (#319), on real
Postgres: the ingestor may still be storing what the old run's drones sent. A request cannot
place the two transactions, so the test calls the purge itself."""

from __future__ import annotations

import secrets
import time
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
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
from skyhaul_fleet_core.namespaces import namespace_of
from sqlalchemy import Engine, create_engine, func, select, text, update
from sqlalchemy.orm import Session, sessionmaker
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


@pytest.fixture
def purge(stack: Stack) -> Iterator[Callable[[str], Future[int]]]:
    """Starts a purge of a namespace on another thread, as the API's own database role."""
    engine = create_engine(stack.api_database_url)
    with ThreadPoolExecutor(1) as pool:
        yield lambda namespace: pool.submit(tenancy.purge_sandbox, sessionmaker(engine), namespace)
    engine.dispose()


@pytest.fixture
def writer(engine: Engine) -> Iterator[Session]:
    """The other transaction, in the ingestor's place."""
    with Session(engine, expire_on_commit=False) as session:
        yield session


@pytest.fixture
def mission(writer: Session, make_user: Callable[[Role], User]) -> Mission:
    """The ACTIVE mission of the one drone of an old run."""
    drone_id = f"{_sandbox_namespace()}-d001"
    writer.add(Drone(id=drone_id, name="Old run", home_lat=32.0, home_lon=34.8))
    writer.flush()
    mission = Mission(
        drone_id=drone_id,
        state=MissionState.ACTIVE,
        waypoints=[],
        correlation_id=uuid.uuid4(),
        created_by=make_user(Role.VISITOR).id,
    )
    writer.add(mission)
    writer.commit()
    return mission


def _pid(session: Session) -> int:
    pid = session.scalar(select(func.pg_backend_pid()))
    assert pid is not None
    return pid


def _nothing_left(session: Session, mission: Mission) -> bool:
    return not any(
        session.scalar(
            select(func.count()).where(model.namespace == namespace_of(mission.drone_id))
        )
        for model in (Drone, Mission, Command, Alert)
    )


@pytest.mark.parametrize("late", [_late_event, _late_alert, _late_command])
def test_a_purge_takes_the_row_a_writer_commits_while_it_runs(
    engine: Engine,
    writer: Session,
    mission: Mission,
    purge: Callable[[str], Future[int]],
    late: Callable[[Mission], MissionEvent | Alert | Command],
) -> None:
    writer.add(late(mission))
    writer.flush()

    purged = purge(namespace_of(mission.drone_id))
    _wait_until_blocked_by(engine, _pid(writer))
    writer.commit()

    assert purged.result(WAIT_S) == 1
    assert _nothing_left(writer, mission)


def test_a_purge_that_postgres_ends_to_break_a_deadlock_is_tried_again(
    engine: Engine, writer: Session, mission: Mission, purge: Callable[[str], Future[int]]
) -> None:
    """One flush of the ingestor: a drone's MISSION_STATUS, then its ACK of a command. The
    purge locks the command first and then waits for the mission. Postgres looks for a deadlock
    after a wait of one second and ends the side that looks: the purge, which waits first."""
    command = _late_command(mission)
    writer.add(command)
    writer.commit()
    writer.execute(update(Mission).where(Mission.id == mission.id).values(progress_pct=50))

    purged = purge(namespace_of(mission.drone_id))
    _wait_until_blocked_by(engine, _pid(writer))
    acked = update(Command).where(Command.id == command.id).values(status=CommandStatus.ACKED)
    writer.execute(acked)
    writer.commit()

    assert purged.result(WAIT_S) == 1
    assert _nothing_left(writer, mission)
