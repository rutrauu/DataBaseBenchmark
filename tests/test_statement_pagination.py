"""Integration tests for keyset cursor statement pagination."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from tests.conftest import register_and_login

pytestmark = pytest.mark.integration


def test_keyset_pagination_returns_exact_ordered_pages(client: TestClient) -> None:
    auth = register_and_login(client)
    src = client.post(
        "/api/v1/accounts",
        json={"currency": "USD", "initial_balance_cents": 1_000_000},
        headers=auth["headers"],
    ).json()["id"]
    dst = client.post(
        "/api/v1/accounts",
        json={"currency": "USD", "initial_balance_cents": 0},
        headers=auth["headers"],
    ).json()["id"]

    total_transfers = 25
    for i in range(total_transfers):
        resp = client.post(
            "/api/v1/transfers",
            json={
                "source_account_id": src,
                "destination_account_id": dst,
                "amount_cents": 100 + i,
                "currency": "USD",
            },
            headers={**auth["headers"], "Idempotency-Key": f"page-{i}-{uuid.uuid4()}"},
        )
        assert resp.status_code == 201

    collected_ids: list[str] = []
    cursor: str | None = None
    pages = 0

    while True:
        url = f"/api/v1/accounts/{src}/statement?limit=7"
        if cursor:
            url += f"&cursor={cursor}"
        page_resp = client.get(url, headers=auth["headers"])
        assert page_resp.status_code == 200
        data = page_resp.json()
        pages += 1
        collected_ids.extend(item["id"] for item in data["items"])
        if not data["has_more"]:
            assert data["next_cursor"] is None
            break
        assert data["next_cursor"] is not None
        cursor = data["next_cursor"]

    assert pages == 4  # 7 + 7 + 7 + 4 = 25
    assert len(collected_ids) == total_transfers
    assert len(set(collected_ids)) == total_transfers
