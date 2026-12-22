"""How a stored command is shown: the API answer and the ``command.updated`` push both use it."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from skyhaul_fleet_core.commands import command_json
from skyhaul_fleet_core.models import Command, CommandStatus

NOW = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)


@pytest.mark.parametrize("late", [True, False])
def test_a_command_shows_whether_its_reply_came_after_the_timeout(late: bool) -> None:
    command = Command(
        id=uuid.uuid4(),
        drone_id="d-001",
        type="ARM",
        payload={},
        correlation_id=uuid.uuid4(),
        status=CommandStatus.ACKED,
        late=late,
        requested_by=uuid.uuid4(),
        created_at=NOW,
        replied_at=NOW,
    )

    shown = command_json(command)

    assert (shown["status"], shown["late"]) == ("ACKED", late)
