"""Atomic Redis sliding-window rate limiting middleware."""

from __future__ import annotations

import logging

import jwt
import redis
from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from app.config import get_settings
from app.redis_client import RedisService

logger = logging.getLogger(__name__)

EXEMPT_PATHS = frozenset({"/health", "/docs", "/openapi.json", "/redoc"})


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Enforces per-user or per-IP sliding-window rate limits via Redis Lua."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if request.url.path in EXEMPT_PATHS:
            return await call_next(request)

        settings = getattr(request.app.state, "settings", None) or get_settings()
        if not settings.rate_limit_enabled:
            return await call_next(request)

        redis_svc: RedisService | None = getattr(request.app.state, "redis", None)
        if redis_svc is None:
            return await call_next(request)

        identity = self._resolve_identity(request, settings)
        rl_key = f"ratelimit:{identity}"

        try:
            allowed, remaining, reset_epoch = redis_svc.check_rate_limit(
                key=rl_key,
                max_requests=settings.rate_limit_max_requests,
                window_seconds=settings.rate_limit_window_seconds,
            )
        except redis.RedisError as exc:
            logger.warning("Rate limiter failed open due to Redis error: %s", exc)
            return await call_next(request)

        headers = {
            "X-RateLimit-Limit": str(settings.rate_limit_max_requests),
            "X-RateLimit-Remaining": str(remaining),
            "X-RateLimit-Reset": str(reset_epoch),
        }

        if not allowed:
            retry_after = RedisService.seconds_until(reset_epoch)
            headers["Retry-After"] = str(retry_after)
            return JSONResponse(
                status_code=429,
                content={
                    "detail": "Rate limit exceeded. Please retry later.",
                    "retry_after_seconds": retry_after,
                },
                headers=headers,
            )

        response = await call_next(request)
        for header_name, header_value in headers.items():
            response.headers[header_name] = header_value
        return response

    @staticmethod
    def _resolve_identity(request: Request, settings) -> str:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.lower().startswith("bearer "):
            token = auth_header[7:].strip()
            try:
                payload = jwt.decode(
                    token,
                    settings.jwt_secret_key,
                    algorithms=[settings.jwt_algorithm],
                )
                if payload.get("sub"):
                    return f"user:{payload['sub']}"
            except jwt.PyJWTError:
                pass

        client_host = request.client.host if request.client else "unknown"
        return f"ip:{client_host}"
