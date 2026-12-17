"""Waiting for each new drone's first heartbeat (the seed script's rule: a mission launch sends
ARM only to a drone the API sees LANDED, so patrols wait for the first state).

The ingestor writes ``last_heartbeat_at`` into ``drone:<id>`` and publishes ``drone.state`` on
the events channel. The waiter subscribes first, then reads the hashes once (for heartbeats
that came before the subscription), then blocks on the channel until every drone was heard or
the deadline passes. No polling loop.
"""

from __future__ import annotations

import json
from collections.abc import Collection
from typing import Any, Final

import redis
from skyhaul_fleet_core.clock import Clock, SystemClock
from skyhaul_fleet_core.keys import EVENTS_CHANNEL, drone_state_key

MAX_BLOCK_S: Final = 1.0


def heard_in_redis(client: redis.Redis, drone_ids: Collection[str]) -> set[str]:
    """The drones whose hash has a ``last_heartbeat_at``."""
    pipe = client.pipeline(transaction=False)
    for drone_id in drone_ids:
        pipe.hget(drone_state_key(drone_id), "last_heartbeat_at")
    return {d for d, raw in zip(drone_ids, pipe.execute(), strict=True) if raw is not None}


def heard_in_event(raw: bytes | str, wanted: Collection[str]) -> str | None:
    """The drone id of a ``drone.state`` event with a heartbeat, if it is one we wait for."""
    try:
        message: Any = json.loads(raw)
        data = message["data"]
        drone_id = data["drone_id"]
        heartbeat = (data.get("state") or {}).get("last_heartbeat_at")
    except (ValueError, TypeError, KeyError, AttributeError):
        return None
    if message.get("event") != "drone.state" or drone_id not in wanted or heartbeat is None:
        return None
    return str(drone_id)


def wait_for_heartbeats(
    client: redis.Redis,
    drone_ids: Collection[str],
    timeout_s: float,
    clock: Clock | None = None,
) -> set[str]:
    """Wait until every drone was heard; returns the ones that were not (empty: all heard)."""
    wanted = set(drone_ids)
    clock = clock or SystemClock()
    deadline = clock.monotonic() + timeout_s
    pubsub = client.pubsub()
    try:
        pubsub.subscribe(EVENTS_CHANNEL)
        # Read the hashes only once the server confirmed the subscription, so a heartbeat is
        # either in a hash already or still to come on the channel.
        confirmed = pubsub.get_message(timeout=min(timeout_s, MAX_BLOCK_S))
        if confirmed is None or confirmed.get("type") != "subscribe":
            return wanted
        missing = wanted - heard_in_redis(client, wanted)
        while missing and (left := deadline - clock.monotonic()) > 0:
            message = pubsub.get_message(timeout=min(left, MAX_BLOCK_S))
            if message is not None and message.get("type") == "message":
                drone_id = heard_in_event(message["data"], missing)
                missing.discard(drone_id or "")
        return missing
    finally:
        pubsub.close()
