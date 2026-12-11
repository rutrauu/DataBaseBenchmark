"""Integration tests for idempotency, deadlock prevention, and double-spend protection."""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from tests.conftest import register_and_login

pytestmark = pytest.mark.integration


def _create_account(client: TestClient, headers: dict[str, str], balance_cents: int) -> str:
    resp = client.post(
        "/api/v1/accounts",
        json={"currency": "USD", "initial_balance_cents": balance_cents},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def test_idempotency_replay_and_conflict(client: TestClient) -> None:
    auth = register_and_login(client)
    src = _create_account(client, auth["headers"], 50_000)
    dst = _create_account(client, auth["headers"], 10_000)
    idem_key = f"idem-{uuid.uuid4()}"

    payload = {
        "source_account_id": src,
        "destination_account_id": dst,
        "amount_cents": 5_000,
        "currency": "USD",
    }

    r1 = client.post(
        "/api/v1/transfers",
        json=payload,
        headers={**auth["headers"], "Idempotency-Key": idem_key},
    )
    assert r1.status_code == 201
    assert r1.headers["X-Idempotent-Replayed"] == "false"

    # Exact replay returns identical body & sets X-Idempotent-Replayed: true
    r2 = client.post(
        "/api/v1/transfers",
        json=payload,
        headers={**auth["headers"], "Idempotency-Key": idem_key},
    )
    assert r2.status_code == 201
    assert r2.headers["X-Idempotent-Replayed"] == "true"
    assert r2.json()["transaction_id"] == r1.json()["transaction_id"]

    # Same key with different payload returns 409 Conflict
    r3 = client.post(
        "/api/v1/transfers",
        json={**payload, "amount_cents": 7_500},
        headers={**auth["headers"], "Idempotency-Key": idem_key},
    )
    assert r3.status_code == 409

    # Balance debited exactly once
    acc_src = client.get(f"/api/v1/accounts/{src}", headers=auth["headers"]).json()
    assert acc_src["balance_cents"] == 45_000


def test_concurrent_same_idempotency_key_executes_once(client: TestClient) -> None:
    auth = register_and_login(client)
    src = _create_account(client, auth["headers"], 100_000)
    dst = _create_account(client, auth["headers"], 0)
    idem_key = f"concurrent-idem-{uuid.uuid4()}"
    payload = {
        "source_account_id": src,
        "destination_account_id": dst,
        "amount_cents": 12_345,
        "currency": "USD",
    }

    def send_transfer() -> tuple[int, str]:
        resp = client.post(
            "/api/v1/transfers",
            json=payload,
            headers={**auth["headers"], "Idempotency-Key": idem_key},
        )
        return resp.status_code, resp.json()["transaction_id"]

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = [f.result() for f in [pool.submit(send_transfer) for _ in range(10)]]

    assert all(code == 201 for code, _ in results)
    tx_ids = {tx_id for _, tx_id in results}
    assert len(tx_ids) == 1

    src_bal = client.get(f"/api/v1/accounts/{src}", headers=auth["headers"]).json()["balance_cents"]
    dst_bal = client.get(f"/api/v1/accounts/{dst}", headers=auth["headers"]).json()["balance_cents"]
    assert src_bal == 100_000 - 12_345
    assert dst_bal == 12_345


def test_concurrent_bidirectional_transfers_no_deadlocks(client: TestClient) -> None:
    auth = register_and_login(client)
    acc_a = _create_account(client, auth["headers"], 100_000)
    acc_b = _create_account(client, auth["headers"], 100_000)

    def transfer(src: str, dst: str, idx: int) -> int:
        resp = client.post(
            "/api/v1/transfers",
            json={
                "source_account_id": src,
                "destination_account_id": dst,
                "amount_cents": 1_000,
                "currency": "USD",
            },
            headers={**auth["headers"], "Idempotency-Key": f"bidir-{src[:4]}-{idx}-{uuid.uuid4()}"},
        )
        return resp.status_code

    with ThreadPoolExecutor(max_workers=20) as pool:
        futures = []
        for i in range(10):
            futures.append(pool.submit(transfer, acc_a, acc_b, i))
            futures.append(pool.submit(transfer, acc_b, acc_a, i))
        codes = [f.result() for f in futures]

    assert all(code == 201 for code in codes)
    bal_a = client.get(f"/api/v1/accounts/{acc_a}", headers=auth["headers"]).json()["balance_cents"]
    bal_b = client.get(f"/api/v1/accounts/{acc_b}", headers=auth["headers"]).json()["balance_cents"]
    assert bal_a + bal_b == 200_000


def test_concurrent_double_spend_prevention(client: TestClient) -> None:
    auth = register_and_login(client)
    src = _create_account(client, auth["headers"], 10_000)  # $100.00
    dst = _create_account(client, auth["headers"], 0)

    def attempt_spend(idx: int) -> int:
        resp = client.post(
            "/api/v1/transfers",
            json={
                "source_account_id": src,
                "destination_account_id": dst,
                "amount_cents": 8_000,  # $80.00
                "currency": "USD",
            },
            headers={**auth["headers"], "Idempotency-Key": f"spend-{idx}-{uuid.uuid4()}"},
        )
        return resp.status_code

    with ThreadPoolExecutor(max_workers=10) as pool:
        codes = [f.result() for f in [pool.submit(attempt_spend, i) for i in range(10)]]

    assert codes.count(201) == 1
    assert codes.count(422) == 9

    src_bal = client.get(f"/api/v1/accounts/{src}", headers=auth["headers"]).json()["balance_cents"]
    dst_bal = client.get(f"/api/v1/accounts/{dst}", headers=auth["headers"]).json()["balance_cents"]
    assert src_bal == 2_000
    assert dst_bal == 8_000
