"""The last few chat turns per owner and sandbox, kept in Redis (ADR 0025).

Turns are untrusted data. They go to the model as earlier turns, never into the
instruction, and every action the model writes is still checked against the current
snapshot. Proposals are never stored here.
"""

import json
import logging
from dataclasses import dataclass
from typing import Any

import redis

from skyhaul_copilot.access import Owner, unavailable

MAX_TURNS = 6
TTL_S = 15 * 60
MAX_TEXT = 500
ACTION_KEYS = ("type", "drone_id", "place_id", "place_ids", "mission_id", "speed_mps")
log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Turn:
    """One whole turn: what the user wrote, what they saw, and the proposed actions."""

    user: str
    reply: str
    actions: tuple[dict[str, Any], ...] = ()

    def record(self) -> str:
        return json.dumps(
            {"user": self.user, "reply": self.reply[:MAX_TEXT], "actions": list(self.actions)}
        )


def summary(actions: list[dict[str, Any]]) -> tuple[dict[str, Any], ...]:
    """Types and IDs only, so a stored turn cannot carry free text in an action."""
    return tuple({key: action[key] for key in ACTION_KEYS if key in action} for action in actions)


def _turn(raw: object) -> Turn | None:
    if not isinstance(raw, (str, bytes)):
        return None
    try:
        data = json.loads(raw)
        user, reply, actions = data["user"], data["reply"], data["actions"]
    except (TypeError, ValueError, KeyError, RecursionError):
        return None
    if (
        not isinstance(user, str)
        or not isinstance(reply, str)
        or not isinstance(actions, list)
        or any(not isinstance(action, dict) for action in actions)
    ):
        return None
    return Turn(user[:MAX_TEXT], reply[:MAX_TEXT], summary(actions))


def _key(owner: Owner) -> str:
    # The owner and namespace come from the verified caller and the fleet API only.
    return f"copilot:conv:{owner.user_id}:{owner.namespace}"


class Conversations:
    def __init__(self, cache: redis.Redis) -> None:
        self._cache = cache

    def history(self, owner: Owner) -> tuple[Turn, ...]:
        """Oldest first. Memory is a convenience: a failed read means no history."""
        try:
            rows = self._cache.lrange(_key(owner), -MAX_TURNS, -1)
        except redis.RedisError:
            log.info("memory code=read_failed")
            return ()
        if not isinstance(rows, list):
            return ()
        turns = (_turn(row) for row in rows)
        return tuple(turn for turn in turns if turn is not None)

    def remember(self, owner: Owner, turn: Turn) -> None:
        """Append, trim and renew the TTL in one transaction, so two tabs cannot leave
        more than MAX_TURNS turns or a key without a TTL."""
        key = _key(owner)
        try:
            with self._cache.pipeline(transaction=True) as transaction:
                transaction.rpush(key, turn.record())
                transaction.ltrim(key, -MAX_TURNS, -1)
                transaction.expire(key, TTL_S)
                transaction.execute()
        except redis.RedisError:
            # The reply is ready and may hold a proposal: do not fail the message for it.
            log.info("memory code=write_failed")

    def clear(self, owner: Owner) -> None:
        try:
            self._cache.delete(_key(owner))
        except redis.RedisError:
            raise unavailable() from None
