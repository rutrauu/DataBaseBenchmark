"""Pytest configuration and shared integration fixtures."""

from __future__ import annotations

import os
import uuid

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from scripts.migrate import run_migrations


def get_test_settings(rate_limit_enabled: bool = False, max_requests: int = 60) -> Settings:
    return Settings(
        app_env="test",
        database_url=os.environ.get(
            "DATABASE_URL",
            "postgresql://ledgerscale:ledgerscale@localhost:5432/ledgerscale",
        ),
        redis_url=os.environ.get("REDIS_URL", "redis://localhost:6379/0"),
        jwt_secret_key="test-secret-key-for-integration-suite-32bytes",
        rate_limit_enabled=rate_limit_enabled,
        rate_limit_max_requests=max_requests,
        rate_limit_window_seconds=60,
    )


@pytest.fixture(scope="session")
def migrated_db() -> str:
    dsn = os.environ.get(
        "DATABASE_URL",
        "postgresql://ledgerscale:ledgerscale@localhost:5432/ledgerscale",
    )
    run_migrations(dsn)
    return dsn


@pytest.fixture()
def client(migrated_db: str):
    settings = get_test_settings(rate_limit_enabled=False)
    app = create_app(settings)
    with TestClient(app) as test_client:
        yield test_client


def register_and_login(
    client: TestClient,
    email: str | None = None,
    password: str = "StrongPass123!",
    full_name: str = "Test User",
) -> dict[str, str]:
    user_email = email or f"user-{uuid.uuid4().hex[:10]}@ledgerscale.test"
    reg = client.post(
        "/api/v1/auth/register",
        json={"email": user_email, "full_name": full_name, "password": password},
    )
    assert reg.status_code == 201, reg.text
    login = client.post(
        "/api/v1/auth/login",
        json={"email": user_email, "password": password},
    )
    assert login.status_code == 200, login.text
    tokens = login.json()
    return {
        "user_id": reg.json()["id"],
        "email": user_email,
        "access_token": tokens["access_token"],
        "refresh_token": tokens["refresh_token"],
        "headers": {"Authorization": f"Bearer {tokens['access_token']}"},
    }
