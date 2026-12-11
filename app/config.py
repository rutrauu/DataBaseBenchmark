"""Application configuration loaded from environment variables."""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "LedgerScale"
    app_env: str = "development"
    log_level: str = "INFO"
    port: int = 8000

    database_url: str = "postgresql://ledgerscale:ledgerscale@localhost:5432/ledgerscale"
    redis_url: str = "redis://localhost:6379/0"

    jwt_secret_key: str = "dev-only-super-secret-change-me-in-production-32chars"
    jwt_algorithm: str = "HS256"
    jwt_access_expire_minutes: int = 30
    jwt_refresh_expire_days: int = 7

    rate_limit_enabled: bool = True
    rate_limit_max_requests: int = 60
    rate_limit_window_seconds: int = 60

    balance_cache_ttl_seconds: int = 30
    analytics_cache_ttl_seconds: int = 60


@lru_cache
def get_settings() -> Settings:
    return Settings()
