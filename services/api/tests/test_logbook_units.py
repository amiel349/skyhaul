"""Unit tests of the Logs reads (ADR 0024): the command log entry against the contract, the
duration, the filter choices against the contract's enums and the mission event scoping. The
routes themselves run on real Postgres in ``integration/test_logbook.py``."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from jsonschema import Draft202012Validator
from skyhaul_api.logbook.routes import (
    COMMAND_STATUSES,
    COMMAND_TYPES,
    EVENT_KINDS,
    command_log_json,
    command_log_query,
    duration_ms,
)
from skyhaul_api.tenancy import Principal, scoped_live_mission_events
from skyhaul_fleet_core.models import Command, CommandStatus, Role, User
from sqlalchemy import Select
from sqlalchemy.dialects import postgresql

CREATED = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)


def _validator(contract: dict[str, Any], name: str) -> Draft202012Validator:
    schema = contract["components"]["schemas"][name]
    return Draft202012Validator({**schema, "components": contract["components"]})


def _command(**changes: Any) -> Command:
    values: dict[str, Any] = {
        "id": uuid.uuid4(),
        "drone_id": "gw0-d001",
        "namespace": "gw0",
        "type": "GOTO",
        "payload": {"lat": 32.0, "lon": 34.8, "altitude_m": 30.0},
        "correlation_id": uuid.uuid4(),
        "status": CommandStatus.ACKED,
        "late": False,
        "requested_by": uuid.uuid4(),
        "created_at": CREATED,
        "sent_at": CREATED + timedelta(milliseconds=20),
        "replied_at": CREATED + timedelta(milliseconds=250),
    }
    return Command(**(values | changes))


def _sql(statement: Select[Any]) -> str:
    compiled = statement.compile(
        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
    )
    return str(compiled)


def test_a_command_log_entry_is_a_contract_entry_without_the_payload(
    contract: dict[str, Any],
) -> None:
    entry = command_log_json(_command())
    assert not list(_validator(contract, "CommandLogEntry").iter_errors(entry))
    assert "payload" not in entry


def test_the_command_log_query_never_reads_the_payload_column() -> None:
    sql = _sql(command_log_query(Principal(User(role=Role.ADMIN))))
    assert "commands.nack_detail" in sql  # the logged columns are selected
    assert "payload" not in sql


def test_duration_runs_from_the_request_to_the_reply_and_is_null_without_one() -> None:
    assert duration_ms(CREATED, CREATED + timedelta(milliseconds=250)) == 250
    assert duration_ms(CREATED, None) is None


def test_a_reply_stamped_before_the_request_is_a_zero_duration() -> None:
    # The reply time is the ingestor's clock, the request time the database's.
    assert duration_ms(CREATED, CREATED - timedelta(milliseconds=3)) == 0


def test_the_filter_choices_are_the_contract_enums(contract: dict[str, Any]) -> None:
    schemas = contract["components"]["schemas"]
    assert schemas["CommandType"]["enum"] == COMMAND_TYPES
    assert schemas["CommandStatus"]["enum"] == COMMAND_STATUSES
    assert schemas["MissionEventKind"]["enum"] == EVENT_KINDS


def test_mission_events_are_scoped_on_their_live_mission() -> None:
    staff = _sql(scoped_live_mission_events(Principal(User(role=Role.ADMIN))))
    assert "missions.deleted_at IS NULL" in staff
    assert "mission_events.mission_id = missions.id" in staff
    assert staff.endswith("AND (missions.namespace NOT LIKE 'sb' || '%%')")
    visitor = _sql(scoped_live_mission_events(Principal(User(role=Role.VISITOR), "sbaaaa")))
    assert visitor.endswith("AND missions.namespace = 'sbaaaa'")


def test_a_visitor_without_a_sandbox_gets_no_mission_events() -> None:
    statement = scoped_live_mission_events(Principal(User(role=Role.VISITOR)))
    assert _sql(statement).endswith("WHERE false")
