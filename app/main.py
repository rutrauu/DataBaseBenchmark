"""FastAPI application factory for LedgerScale."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.config import Settings, get_settings
from app.db import Database
from app.middleware.rate_limit import RateLimitMiddleware
from app.redis_client import RedisService
from app.routers import accounts, analytics, auth, health, transfers
from app.services.cache_service import CacheService
from app.services.ledger_service import LedgerService

APP_DESCRIPTION = """
**LedgerScale** is a production-grade double-entry financial ledger & payment API
engineered to demonstrate PostgreSQL optimization at 1M+ rows, strict ACID concurrency
control, idempotent transfers, Redis caching & sliding-window rate limiting, and
Transactional Outbox event streaming.
"""


def create_app(custom_settings: Settings | None = None) -> FastAPI:
    settings = custom_settings or get_settings()

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        db = Database(settings.database_url)
        redis_svc = RedisService(settings.redis_url)
        cache = CacheService(
            redis_svc=redis_svc,
            balance_ttl_seconds=settings.balance_cache_ttl_seconds,
            analytics_ttl_seconds=settings.analytics_cache_ttl_seconds,
        )
        ledger = LedgerService(db=db, cache=cache)

        application.state.settings = settings
        application.state.db = db
        application.state.redis = redis_svc
        application.state.cache = cache
        application.state.ledger = ledger
        try:
            yield
        finally:
            db.close()
            redis_svc.close()

    application = FastAPI(
        title="LedgerScale API",
        version="1.0.0",
        description=APP_DESCRIPTION,
        lifespan=lifespan,
    )
    application.state.settings = settings
    application.add_middleware(RateLimitMiddleware)

    application.include_router(health.router)
    application.include_router(auth.router)
    application.include_router(accounts.router)
    application.include_router(transfers.router)
    application.include_router(analytics.router)

    return application


app = create_app()
