"""Named, read-only Redis queries. Key names and decoding come from ``fleet_core``, their one
owner. Nothing here writes, deletes or flushes: other workers use the same Redis."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import redis
from skyhaul_fleet_core.keys import (
    drone_state_key,
    namespace_drone_state_pattern,
    sandbox_limit_pattern,
)
from skyhaul_fleet_core.live_state import read_live_state

from tests.infra.artifacts.framework_log import FrameworkLog
from tests.infra.artifacts.redaction import Secret


@dataclass(frozen=True)
class SandboxKeys:
    """The Redis keys of one simulation's namespace."""

    drone_state: tuple[str, ...]
    limiter: tuple[str, ...]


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

    def sandbox_keys(self, namespace: str) -> SandboxKeys:
        """The drone-state and rate-limiter keys of a sandbox namespace, by one SCAN each. The
        patterns come from ``fleet_core``, which refuses a name that is not a sandbox's."""
        found = SandboxKeys(
            drone_state=self._scan(namespace_drone_state_pattern(namespace)),
            limiter=self._scan(sandbox_limit_pattern(namespace)),
        )
        self._log.record(
            "redis",
            query="sandbox_keys",
            argument=namespace,
            drone_state=len(found.drone_state),
            limiter=len(found.limiter),
        )
        return found

    def _scan(self, pattern: str) -> tuple[str, ...]:
        return tuple(sorted(_text(key) for key in self._client.scan_iter(match=pattern)))

    def close(self) -> None:
        self._client.close()


def _text(key: object) -> str:
    return key.decode() if isinstance(key, bytes) else str(key)
