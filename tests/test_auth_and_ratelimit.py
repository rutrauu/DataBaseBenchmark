"""Integration tests for JWT authentication, RBAC, and Redis sliding-window rate limiting."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import get_test_settings, register_and_login

pytestmark = pytest.mark.integration


def test_register_login_refresh_and_me(client: TestClient) -> None:
    email = f"auth-{uuid.uuid4().hex[:8]}@ledgerscale.test"
    auth = register_and_login(client, email=email, full_name="Auth Tester")

    # Duplicate email rejected with 409
    dup = client.post(
        "/api/v1/auth/register",
        json={"email": email, "full_name": "Dup", "password": "StrongPass123!"},
    )
    assert dup.status_code == 409

    # /me returns profile
    me = client.get("/api/v1/auth/me", headers=auth["headers"])
    assert me.status_code == 200
    assert me.json()["email"] == email

    # Refresh token issues new pair
    ref = client.post("/api/v1/auth/refresh", json={"refresh_token": auth["refresh_token"]})
    assert ref.status_code == 200
    assert "access_token" in ref.json()

    # Invalid token rejected with 401
    bad = client.get("/api/v1/auth/me", headers={"Authorization": "Bearer invalid.jwt.token"})
    assert bad.status_code == 401


def test_sliding_window_rate_limiter_enforces_429(migrated_db: str) -> None:
    settings = get_test_settings(rate_limit_enabled=True, max_requests=5)
    app = create_app(settings)
    with TestClient(app) as rl_client:
        # Clear any leftover key for testclient IP
        rl_client.app.state.redis.client.delete("ratelimit:ip:testclient")

        for expected_remaining in (4, 3, 2, 1, 0):
            resp = rl_client.get("/api/v1/analytics/monthly-summary?month=2026-06")
            assert resp.status_code == 200
            assert resp.headers["X-RateLimit-Limit"] == "5"
            assert resp.headers["X-RateLimit-Remaining"] == str(expected_remaining)

        blocked = rl_client.get("/api/v1/analytics/monthly-summary?month=2026-06")
        assert blocked.status_code == 429
        assert "Retry-After" in blocked.headers
        assert blocked.headers["X-RateLimit-Remaining"] == "0"
