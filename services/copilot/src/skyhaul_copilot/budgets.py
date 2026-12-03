"""Atomic rolling-minute and Pacific calendar-day limits for chat and Gemini."""

from collections.abc import Callable
from datetime import UTC, datetime, time, timedelta
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import redis

from skyhaul_copilot.access import unavailable

PACIFIC = ZoneInfo("America/Los_Angeles")
VISITOR_LIMITS = (5, 30)
GEMINI_LIMITS = (9, 300)  # 60% of the verified 15 RPM and 500 RPD.

# Check both limits before charging either. Only admitted requests enter the rolling window.
RESERVE = """
local current = tonumber(ARGV[1])
local cutoff = current - 60000
if tonumber(ARGV[2]) == 0 or tonumber(ARGV[3]) == 0 then return 1 end
local retry = 0
local recent = redis.call('ZRANGEBYSCORE', KEYS[1], '(' .. cutoff, '+inf', 'WITHSCORES')
if #recent / 2 >= tonumber(ARGV[2]) then
    local oldest_relevant_index = #recent - tonumber(ARGV[2]) * 2 + 2
    retry = math.max(1, math.ceil((tonumber(recent[oldest_relevant_index]) - cutoff) / 1000))
end
local used = tonumber(redis.call('GET', KEYS[2]) or '0')
if used >= tonumber(ARGV[3]) then
    retry = math.max(retry, math.ceil(tonumber(ARGV[4]) - current / 1000))
end
if retry > 0 then return retry end
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', cutoff)
redis.call('ZADD', KEYS[1], current, ARGV[5])
redis.call('EXPIRE', KEYS[1], 61)
redis.call('SET', KEYS[2], used + 1, 'EXAT', ARGV[4])
return 0
"""


class ChatBudgets:
    def __init__(
        self,
        cache: redis.Redis,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        gemini_limits: tuple[int, int] = GEMINI_LIMITS,
    ) -> None:
        self._cache = cache
        self._clock = clock
        self._gemini_limits = gemini_limits

    def visitor(self, user_id: UUID) -> int:
        return self._reserve(f"visitor:{user_id}", VISITOR_LIMITS)

    def gemini(self) -> bool:
        return not self._reserve("gemini", self._gemini_limits)

    def _reserve(self, scope: str, limits: tuple[int, int]) -> int:
        now = self._clock().astimezone(PACIFIC)
        tomorrow = datetime.combine(now.date() + timedelta(days=1), time.min, PACIFIC)
        prefix = f"copilot:budget:{scope}"
        try:
            result = self._cache.eval(
                RESERVE,
                2,
                f"{prefix}:minute",
                f"{prefix}:day:{now.date()}",
                int(now.timestamp() * 1000),
                *limits,
                int(tomorrow.timestamp()),
                uuid4().hex,
            )
        except redis.RedisError:
            raise unavailable() from None
        if not isinstance(result, int):
            raise unavailable()
        return result
