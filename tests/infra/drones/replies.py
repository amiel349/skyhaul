"""How a fake drone answers a command, and what it received."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from skyhaul_contracts.types import NackReason

DEFAULT_NACK_DETAIL = "refused by the fake drone"


@dataclass(frozen=True)
class Ack:
    """Accept the command. ``delay_s`` answers later, without anybody waiting for it."""

    delay_s: float = 0.0


@dataclass(frozen=True)
class Nack:
    """Refuse the command. ``reason`` is one of the contract's ``NackReason`` values."""

    reason: NackReason | str
    detail: str = DEFAULT_NACK_DETAIL
    delay_s: float = 0.0

    def __post_init__(self) -> None:
        object.__setattr__(self, "reason", NackReason(self.reason))  # a typo fails here


@dataclass(frozen=True)
class NoReply:
    """Stay silent, like a drone out of reach: the command ends ``TIMED_OUT``. The test may
    still answer it later with ``FakeDrone.reply``."""


type Reply = Ack | Nack | NoReply


@dataclass(frozen=True)
class ReceivedCommand:
    """A command as it reached the drone, already validated against the contract."""

    type: str
    msg_id: str
    correlation_id: str | None
    payload: Mapping[str, Any]

    def summary(self) -> str:
        return f"{self.type} msg_id={self.msg_id} correlation_id={self.correlation_id}"
