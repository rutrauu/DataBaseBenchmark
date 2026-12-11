"""Redis client wrapper providing sliding-window rate limiting, caching, and Streams."""

from __future__ import annotations

import math
import time
import uuid
from typing import Any

import redis

# Atomic sliding-window rate limiter using a Redis Sorted Set.
# KEYS[1] = rate limit key
# ARGV[1] = now_ms
# ARGV[2] = window_ms
# ARGV[3] = max_requests
# ARGV[4] = unique member id
SLIDING_WINDOW_LUA = """
local key = KEYS[1]
local now_ms = tonumber(ARGV[1])
local window_ms = tonumber(ARGV[2])
local max_requests = tonumber(ARGV[3])
local member = ARGV[4]

local window_start = now_ms - window_ms
redis.call('ZREMRANGEBYSCORE', key, '-inf', window_start)

local current_count = redis.call('ZCARD', key)
if current_count >= max_requests then
    local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
    local reset_ms = now_ms + window_ms
    if #oldest >= 2 then
        reset_ms = tonumber(oldest[2]) + window_ms
    end
    return {0, 0, math.ceil(reset_ms / 1000)}
end

redis.call('ZADD', key, now_ms, member)
redis.call('PEXPIRE', key, window_ms)

local remaining = max_requests - (current_count + 1)
local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
local reset_ms = now_ms + window_ms
if #oldest >= 2 then
    reset_ms = tonumber(oldest[2]) + window_ms
end
return {1, remaining, math.ceil(reset_ms / 1000)}
"""


class RedisService:
    """Wrapper around redis-py for caching, rate limiting, and Redis Streams."""

    def __init__(self, url: str) -> None:
        self.client: redis.Redis = redis.Redis.from_url(url, decode_responses=True)
        self._rate_limit_script = self.client.register_script(SLIDING_WINDOW_LUA)

    def close(self) -> None:
        self.client.close()

    def ping(self) -> float:
        start = time.perf_counter()
        self.client.ping()
        return round((time.perf_counter() - start) * 1000.0, 2)

    def check_rate_limit(
        self,
        key: str,
        max_requests: int,
        window_seconds: int,
    ) -> tuple[bool, int, int]:
        """Run atomic Lua sliding-window check. Returns (allowed, remaining, reset_epoch_sec)."""
        now_ms = int(time.time() * 1000)
        window_ms = window_seconds * 1000
        member = f"{now_ms}:{uuid.uuid4().hex}"
        allowed, remaining, reset_sec = self._rate_limit_script(
            keys=[key],
            args=[now_ms, window_ms, max_requests, member],
        )
        return bool(int(allowed)), int(remaining), int(reset_sec)

    def get(self, key: str) -> str | None:
        return self.client.get(key)

    def setex(self, key: str, ttl_seconds: int, value: str) -> None:
        self.client.setex(key, ttl_seconds, value)

    def delete(self, *keys: str) -> None:
        if keys:
            self.client.delete(*keys)

    def xadd(self, stream: str, fields: dict[str, Any]) -> str:
        return str(self.client.xadd(stream, fields))

    def ensure_consumer_group(self, stream: str, group: str) -> None:
        try:
            self.client.xgroup_create(stream, group, id="0", mkstream=True)
        except redis.exceptions.ResponseError as exc:
            if "BUSYGROUP" not in str(exc):
                raise

    def xreadgroup(
        self,
        group: str,
        consumer: str,
        stream: str,
        count: int = 20,
        block_ms: int = 1000,
        stream_id: str = ">",
    ) -> list[Any]:
        return list(
            self.client.xreadgroup(
                groupname=group,
                consumername=consumer,
                streams={stream: stream_id},
                count=count,
                block=block_ms if stream_id == ">" else None,
            )
        )

    def xack(self, stream: str, group: str, message_id: str) -> int:
        return int(self.client.xack(stream, group, message_id))

    @staticmethod
    def seconds_until(reset_epoch_sec: int) -> int:
        return max(1, math.ceil(reset_epoch_sec - time.time()))
