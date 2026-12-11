"""Integration tests for Redis cache-aside invalidation, double-entry invariant, and Outbox+DLQ."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from app.workers.outbox_relay import relay_pending_events
from app.workers.stream_consumer import process_batch
from tests.conftest import register_and_login

pytestmark = pytest.mark.integration


def test_cache_aside_and_double_entry_zero_sum(client: TestClient) -> None:
    auth = register_and_login(client)
    src = client.post(
        "/api/v1/accounts",
        json={"currency": "USD", "initial_balance_cents": 20_000},
        headers=auth["headers"],
    ).json()["id"]
    dst = client.post(
        "/api/v1/accounts",
        json={"currency": "USD", "initial_balance_cents": 5_000},
        headers=auth["headers"],
    ).json()["id"]

    # First read -> MISS, second read -> HIT
    r1 = client.get(f"/api/v1/accounts/{src}", headers=auth["headers"])
    assert r1.status_code == 200
    assert r1.headers["X-Cache"] == "MISS"

    r2 = client.get(f"/api/v1/accounts/{src}", headers=auth["headers"])
    assert r2.status_code == 200
    assert r2.headers["X-Cache"] == "HIT"

    # Transfer invalidates cache
    tx = client.post(
        "/api/v1/transfers",
        json={
            "source_account_id": src,
            "destination_account_id": dst,
            "amount_cents": 4_500,
            "currency": "USD",
        },
        headers={**auth["headers"], "Idempotency-Key": f"cache-inv-{uuid.uuid4()}"},
    )
    assert tx.status_code == 201
    tx_id = tx.json()["transaction_id"]

    r3 = client.get(f"/api/v1/accounts/{src}", headers=auth["headers"])
    assert r3.status_code == 200
    assert r3.headers["X-Cache"] == "MISS"
    assert r3.json()["balance_cents"] == 15_500

    # Verify double-entry zero-sum invariant in Postgres
    with client.app.state.db.connection() as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) AS cnt, SUM(amount_cents) AS net_sum
            FROM ledger_entries
            WHERE transaction_id = %s
            """,
            (tx_id,),
        ).fetchone()
    assert row is not None
    assert row["cnt"] == 2
    assert row["net_sum"] == 0


def test_outbox_relay_consumer_and_dlq(client: TestClient) -> None:
    db = client.app.state.db
    redis_svc = client.app.state.redis

    # Use isolated test streams so unrelated events don't interfere
    stream_name = f"test:events:{uuid.uuid4().hex[:8]}"
    dlq_stream = f"{stream_name}:dlq"
    group_name = f"group-{uuid.uuid4().hex[:8]}"

    auth = register_and_login(client)
    src = client.post(
        "/api/v1/accounts",
        json={"currency": "USD", "initial_balance_cents": 50_000},
        headers=auth["headers"],
    ).json()["id"]
    dst = client.post(
        "/api/v1/accounts",
        json={"currency": "USD", "initial_balance_cents": 0},
        headers=auth["headers"],
    ).json()["id"]

    # Normal transfer + poison transfer (simulate_failure=True)
    ok_tx = client.post(
        "/api/v1/transfers",
        json={
            "source_account_id": src,
            "destination_account_id": dst,
            "amount_cents": 1_000,
            "currency": "USD",
            "metadata": {"channel": "api"},
        },
        headers={**auth["headers"], "Idempotency-Key": f"ok-{uuid.uuid4()}"},
    ).json()

    poison_tx = client.post(
        "/api/v1/transfers",
        json={
            "source_account_id": src,
            "destination_account_id": dst,
            "amount_cents": 1_000,
            "currency": "USD",
            "metadata": {"simulate_failure": True},
        },
        headers={**auth["headers"], "Idempotency-Key": f"poison-{uuid.uuid4()}"},
    ).json()

    relayed = relay_pending_events(db, redis_svc, batch_size=100, stream_name=stream_name)
    assert relayed >= 2

    # First batch processes normal event(s) and fails attempt 1 on poison event
    stats1 = process_batch(
        db=db,
        redis_svc=redis_svc,
        consumer_name="worker-1",
        stream_name=stream_name,
        dlq_stream=dlq_stream,
        group_name=group_name,
        block_ms=100,
        max_retries=3,
    )
    assert stats1["processed"] >= 1
    assert stats1["retried"] == 1

    # Attempt 2
    stats2 = process_batch(
        db=db,
        redis_svc=redis_svc,
        consumer_name="worker-1",
        stream_name=stream_name,
        dlq_stream=dlq_stream,
        group_name=group_name,
        block_ms=100,
        max_retries=3,
    )
    assert stats2["retried"] == 1

    # Attempt 3 -> routed to DLQ
    stats3 = process_batch(
        db=db,
        redis_svc=redis_svc,
        consumer_name="worker-1",
        stream_name=stream_name,
        dlq_stream=dlq_stream,
        group_name=group_name,
        block_ms=100,
        max_retries=3,
    )
    assert stats3["dlq"] == 1

    dlq_entries = redis_svc.client.xrange(dlq_stream)
    assert len(dlq_entries) == 1
    assert poison_tx["transaction_id"] in dlq_entries[0][1]["payload"]

    # Confirm normal transaction was recorded in processed_events
    with db.connection() as conn:
        processed = conn.execute(
            "SELECT COUNT(*) AS cnt FROM processed_events"
        ).fetchone()
    assert processed is not None and processed["cnt"] >= 1
    assert ok_tx["transaction_id"] != poison_tx["transaction_id"]
