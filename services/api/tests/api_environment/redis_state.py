from __future__ import annotations

import json
from collections.abc import Mapping

import redis
from skyhaul_fleet_core.keys import drone_state_key, sandbox_limit_pattern


class RedisState:
    """What the services keep in Redis: the drones' latest state and the rate limits."""

    def __init__(self, url: str) -> None:
        self._redis_url = url

    def set_live_state(self, drone_id: str, state: Mapping[str, object]) -> None:
        """Write a drone's latest state where the ingestor keeps it (the Redis hash
        ``drone:<id>``, each field JSON-encoded): no ingestor runs in this layer, and the drone
        endpoints merge that state into their answers."""
        client = redis.Redis.from_url(self._redis_url)
        try:
            client.hset(
                drone_state_key(drone_id),
                mapping={name: json.dumps(value) for name, value in state.items()},
            )
        finally:
            client.close()

    def live_states(self, namespace: str) -> list[str]:
        """The keys of the latest state of the namespace's drones in Redis (``drone:<id>``)."""
        return self._redis_keys(f"drone:{namespace}-*")  # drone_state_key's "drone:<id>"

    def sandbox_limits(self, namespace: str) -> list[str]:
        """The keys of the sandbox's own rate-limit buckets in Redis (``rl:sbx:<ns>:<bucket>``
        under the limiter's prefix), which a stop deletes."""
        return self._redis_keys(sandbox_limit_pattern(namespace))

    def _redis_keys(self, pattern: str) -> list[str]:
        client = redis.Redis.from_url(self._redis_url)
        try:
            return sorted(key.decode() for key in client.scan_iter(match=pattern))
        finally:
            client.close()
