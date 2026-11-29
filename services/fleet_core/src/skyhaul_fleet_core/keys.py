"""Redis key and channel names. Every service builds them here, nowhere else."""

from __future__ import annotations

from typing import Final

from skyhaul_contracts.topology import DRONE_ID_RE

from skyhaul_fleet_core.namespaces import SANDBOX_NAMESPACE_RE

EVENTS_CHANNEL: Final = "events"
"""Pub/sub channel carrying ``{"event": ..., "data": ...}`` to the Socket.IO fan-out."""


DRONE_STATE_PREFIX: Final = "drone:"
DRONE_STATE_PATTERN: Final = f"{DRONE_STATE_PREFIX}*"
"""SCAN pattern of every ``drone:<id>`` hash (the link watchdog seeds from it)."""


def drone_state_key(drone_id: str) -> str:
    """Hash with the latest known state of one drone: ``drone:<id>``."""
    if not DRONE_ID_RE.fullmatch(drone_id):
        raise ValueError("drone_id is not a valid DroneId")
    return f"{DRONE_STATE_PREFIX}{drone_id}"


SANDBOX_LIMIT_PREFIX: Final = "rl:sbx:"
"""Rate-limit buckets of one sandbox (ADR 0019): ``rl:sbx:<namespace>:<bucket>``. The limiter
stores them under its own fixed prefix, so the SCAN pattern starts with ``*``."""


def _checked_namespace(namespace: str) -> str:
    if not SANDBOX_NAMESPACE_RE.fullmatch(namespace):
        raise ValueError("not a sandbox namespace")
    return namespace


def sandbox_limit_key(namespace: str, bucket: str) -> str:
    return f"{SANDBOX_LIMIT_PREFIX}{_checked_namespace(namespace)}:{bucket}"


def sandbox_limit_pattern(namespace: str) -> str:
    """SCAN pattern of every limiter key of one sandbox."""
    return f"*{SANDBOX_LIMIT_PREFIX}{_checked_namespace(namespace)}:*"


def namespace_drone_state_pattern(namespace: str) -> str:
    """SCAN pattern of the ``drone:<id>`` hashes of one sandbox namespace."""
    return f"{DRONE_STATE_PREFIX}{_checked_namespace(namespace)}-*"
