"""Clock handoff between the Pacific calendar and Redis's atomic admission check."""

from datetime import datetime, timedelta
from unittest.mock import Mock
from uuid import uuid4

from skyhaul_copilot.budgets import PACIFIC, ChatBudgets


def test_reservation_reselects_the_day_if_redis_crosses_midnight() -> None:
    midnight = datetime(2026, 12, 3, tzinfo=PACIFIC)
    before = int((midnight - timedelta(seconds=1)).timestamp())
    after = int(midnight.timestamp())
    cache = Mock()
    cache.time.side_effect = [(before, 0), (after, 0)]
    cache.eval.side_effect = [-1, 0]
    owner = uuid4()

    assert ChatBudgets(cache).visitor(owner) == 0
    days = [call.args[3].rsplit(":", 1)[1] for call in cache.eval.call_args_list]
    assert days == ["2026-12-02", "2026-12-03"]
