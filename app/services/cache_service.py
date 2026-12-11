"""Redis cache-aside service with safe invalidation."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from typing import Any

import redis

from app.redis_client import RedisService

logger = logging.getLogger(__name__)


class CacheService:
    """Cache-aside helpers for account balances and monthly analytics."""

    def __init__(
        self,
        redis_svc: RedisService,
        balance_ttl_seconds: int = 30,
        analytics_ttl_seconds: int = 60,
    ) -> None:
        self._redis = redis_svc
        self._balance_ttl = balance_ttl_seconds
        self._analytics_ttl = analytics_ttl_seconds

    @staticmethod
    def account_key(account_id: str) -> str:
        return f"account:balance:{account_id}"

    @staticmethod
    def analytics_key(month: str) -> str:
        return f"analytics:monthly:{month}"

    def get_account(self, account_id: str) -> dict[str, Any] | None:
        try:
            raw = self._redis.get(self.account_key(account_id))
            return json.loads(raw) if raw else None
        except (redis.RedisError, json.JSONDecodeError) as exc:
            logger.warning("Cache read skipped for account %s: %s", account_id, exc)
            return None

    def set_account(self, account_id: str, payload: dict[str, Any]) -> None:
        try:
            self._redis.setex(
                self.account_key(account_id),
                self._balance_ttl,
                json.dumps(payload, default=str),
            )
        except redis.RedisError as exc:
            logger.warning("Cache write skipped for account %s: %s", account_id, exc)

    def invalidate_accounts(self, account_ids: Iterable[str]) -> None:
        keys = [self.account_key(str(acc_id)) for acc_id in account_ids]
        try:
            self._redis.delete(*keys)
        except redis.RedisError as exc:
            logger.warning("Cache invalidation failed for accounts %s: %s", keys, exc)

    def get_monthly_analytics(self, month: str) -> list[dict[str, Any]] | None:
        try:
            raw = self._redis.get(self.analytics_key(month))
            return json.loads(raw) if raw else None
        except (redis.RedisError, json.JSONDecodeError) as exc:
            logger.warning("Cache read skipped for analytics %s: %s", month, exc)
            return None

    def set_monthly_analytics(self, month: str, breakdown: list[dict[str, Any]]) -> None:
        try:
            self._redis.setex(
                self.analytics_key(month),
                self._analytics_ttl,
                json.dumps(breakdown, default=str),
            )
        except redis.RedisError as exc:
            logger.warning("Cache write skipped for analytics %s: %s", month, exc)

    def invalidate_monthly_analytics(self, month: str) -> None:
        try:
            self._redis.delete(self.analytics_key(month))
        except redis.RedisError as exc:
            logger.warning("Cache invalidation failed for analytics %s: %s", month, exc)
