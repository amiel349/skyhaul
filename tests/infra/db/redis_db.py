"""Named, read-only Redis queries. Key names and decoding come from ``fleet_core``, their one
owner. Nothing here writes, deletes or flushes: other workers use the same Redis."""

from __future__ import annotations

from typing import Any

import redis
from skyhaul_fleet_core.keys import drone_state_key
from skyhaul_fleet_core.live_state import read_live_state

from tests.infra.artifacts.framework_log import FrameworkLog
from tests.infra.artifacts.redaction import Secret


class RedisDb:
    def __init__(self, client: redis.Redis, log: FrameworkLog) -> None:
        self._client = client
        self._log = log

    @classmethod
    def from_url(cls, url: Secret, log: FrameworkLog, timeout: float) -> RedisDb:
        client = redis.Redis.from_url(
            url.reveal(), socket_timeout=timeout, socket_connect_timeout=timeout
        )
        return cls(client, log)

    def live_state(self, drone_id: str) -> dict[str, Any] | None:
        """The drone's latest state as the ingestor stored it (``DroneLiveState``)."""
        raw = self._client.hgetall(drone_state_key(drone_id))
        assert isinstance(raw, dict)
        self._log.record("redis", query="live_state", argument=drone_id, found=bool(raw))
        return read_live_state(raw)

    def close(self) -> None:
        self._client.close()
