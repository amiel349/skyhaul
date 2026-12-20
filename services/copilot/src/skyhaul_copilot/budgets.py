"""Atomic rolling-minute and Pacific calendar-day limits for chat and Gemini."""

from datetime import datetime, time, timedelta
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import redis

from skyhaul_copilot.access import unavailable

PACIFIC = ZoneInfo("America/Los_Angeles")
VISITOR_LIMITS = (5, 30)
GEMINI_LIMITS = (9, 300)  # 60% of the verified 15 RPM and 500 RPD.

# Check both limits before charging either. Only admitted requests enter the rolling window.
RESERVE = """
local now = redis.call('TIME')
local seconds = tonumber(now[1])
if seconds < tonumber(ARGV[3]) or seconds >= tonumber(ARGV[4]) then return -1 end
local current = seconds * 1000 + math.floor(tonumber(now[2]) / 1000)
local cutoff = current - 60000
if tonumber(ARGV[1]) == 0 or tonumber(ARGV[2]) == 0 then return 1 end
local retry = 0
local recent = redis.call('ZRANGEBYSCORE', KEYS[1], '(' .. cutoff, '+inf', 'WITHSCORES')
if #recent / 2 >= tonumber(ARGV[1]) then
    local oldest_relevant_index = #recent - tonumber(ARGV[1]) * 2 + 2
    retry = math.max(1, math.ceil((tonumber(recent[oldest_relevant_index]) - cutoff) / 1000))
end
local used = tonumber(redis.call('GET', KEYS[2]) or '0')
if used >= tonumber(ARGV[2]) then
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
        gemini_limits: tuple[int, int] = GEMINI_LIMITS,
        visitor_limits: tuple[int, int] = VISITOR_LIMITS,
    ) -> None:
        self._cache = cache
        self._gemini_limits = gemini_limits
        self._visitor_limits = visitor_limits

    def visitor(self, user_id: UUID) -> int:
        return self._reserve(f"visitor:{user_id}", self._visitor_limits)

    def gemini(self) -> bool:
        return not self._reserve("gemini", self._gemini_limits)

    def _reserve(self, scope: str, limits: tuple[int, int]) -> int:
        prefix = f"copilot:budget:{scope}"
        try:
            for _ in range(2):
                clock = self._cache.time()
                if not isinstance(clock, tuple) or len(clock) != 2:
                    raise unavailable()
                day = datetime.fromtimestamp(clock[0], PACIFIC).date()
                midnight = datetime.combine(day, time.min, PACIFIC)
                tomorrow = datetime.combine(day + timedelta(days=1), time.min, PACIFIC)
                result = self._cache.eval(
                    RESERVE,
                    2,
                    f"{prefix}:minute",
                    f"{prefix}:day:{day}",
                    *limits,
                    int(midnight.timestamp()),
                    int(tomorrow.timestamp()),
                    uuid4().hex,
                )
                # If midnight passed after TIME, recalculate the bucket. Lua charged nothing.
                if isinstance(result, int) and result >= 0:
                    return result
                if result != -1:
                    break
        except redis.RedisError:
            raise unavailable() from None
        raise unavailable()
