"""Hands-on PostgreSQL concurrency & isolation anomaly lab.

Demonstrates:
1. Lost Update anomaly (naive read-modify-write) vs SELECT ... FOR UPDATE.
2. Write Skew anomaly under READ COMMITTED vs SQLSTATE 40001 detection under SERIALIZABLE.
"""

from __future__ import annotations

import logging
import os
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import psycopg
from psycopg.errors import SerializationFailure

from app.security import hash_password

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def get_database_url() -> str:
    return os.environ.get(
        "DATABASE_URL",
        "postgresql://ledgerscale:ledgerscale@localhost:5432/ledgerscale",
    )


def _create_temp_user_and_accounts(
    dsn: str, balances: list[int]
) -> tuple[uuid.UUID, list[uuid.UUID]]:
    pw = hash_password("LabPass123!")
    uid = uuid.uuid4()
    acc_ids = [uuid.uuid4() for _ in balances]
    with psycopg.connect(dsn) as conn:
        conn.execute(
            "INSERT INTO users (id, email, full_name, password_hash) VALUES (%s, %s, %s, %s)",
            (uid, f"lab-{uid}@ledgerscale.local", "Isolation Lab", pw),
        )
        for aid, bal in zip(acc_ids, balances, strict=True):
            conn.execute(
                """
                INSERT INTO accounts (id, user_id, currency, balance_cents, allow_negative)
                VALUES (%s, %s, 'USD', %s, TRUE)
                """,
                (aid, uid, bal),
            )
        conn.commit()
    return uid, acc_ids


def run_lost_update_experiment(dsn: str) -> dict[str, int]:
    """Compare naive read-modify-write vs SELECT ... FOR UPDATE under 8 concurrent workers."""
    _, [naive_acc, locked_acc] = _create_temp_user_and_accounts(dsn, [10_000, 10_000])
    workers = 8
    debit_cents = 500
    barrier_naive = threading.Barrier(workers)
    barrier_locked = threading.Barrier(workers)

    def naive_worker() -> None:
        with psycopg.connect(dsn) as conn:
            row = conn.execute(
                "SELECT balance_cents FROM accounts WHERE id = %s",
                (naive_acc,),
            ).fetchone()
            assert row is not None
            barrier_naive.wait()
            new_bal = row[0] - debit_cents
            conn.execute(
                "UPDATE accounts SET balance_cents = %s WHERE id = %s",
                (new_bal, naive_acc),
            )
            conn.commit()

    def locked_worker() -> None:
        barrier_locked.wait()
        with psycopg.connect(dsn) as conn:
            with conn.transaction():
                row = conn.execute(
                    "SELECT balance_cents FROM accounts WHERE id = %s FOR UPDATE",
                    (locked_acc,),
                ).fetchone()
                assert row is not None
                new_bal = row[0] - debit_cents
                conn.execute(
                    "UPDATE accounts SET balance_cents = %s WHERE id = %s",
                    (new_bal, locked_acc),
                )

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(naive_worker) for _ in range(workers)]
        for f in futures:
            f.result()

        futures = [pool.submit(locked_worker) for _ in range(workers)]
        for f in futures:
            f.result()

    with psycopg.connect(dsn) as conn:
        naive_final = conn.execute(
            "SELECT balance_cents FROM accounts WHERE id = %s", (naive_acc,)
        ).fetchone()[0]
        locked_final = conn.execute(
            "SELECT balance_cents FROM accounts WHERE id = %s", (locked_acc,)
        ).fetchone()[0]

    expected = 10_000 - (workers * debit_cents)
    assert locked_final == expected, f"Expected locked balance {expected}, got {locked_final}"
    logger.info(
        "Experiment 1 (Lost Update): expected=%d | naive_final=%d | for_update_final=%d",
        expected,
        naive_final,
        locked_final,
    )
    return {"expected": expected, "naive_final": naive_final, "locked_final": locked_final}


def run_write_skew_experiment(dsn: str) -> dict[str, int]:
    """Demonstrate Write Skew allowed in READ COMMITTED vs blocked in SERIALIZABLE (40001)."""
    # Linked pair rule: combined balance of acc_a + acc_b must stay >= 10,000 ($100)
    _, [rc_a, rc_b] = _create_temp_user_and_accounts(dsn, [10_000, 10_000])
    _, [ser_a, ser_b] = _create_temp_user_and_accounts(dsn, [10_000, 10_000])
    # Both workers see 20,000 and check (sum - 12,000 >= 5,000), but 20,000 - 24,000 = -4,000!
    debit = 12_000

    def attempt_linked_debit(
        acc_to_debit: uuid.UUID,
        pair: tuple[uuid.UUID, uuid.UUID],
        iso: str,
        barrier: threading.Barrier,
    ) -> str:
        with psycopg.connect(dsn) as conn:
            with conn.transaction():
                conn.execute(f"SET TRANSACTION ISOLATION LEVEL {iso}")
                total = conn.execute(
                    "SELECT SUM(balance_cents) FROM accounts WHERE id IN (%s, %s)",
                    pair,
                ).fetchone()[0]
                barrier.wait()
                if total - debit >= 5_000:
                    conn.execute(
                        "UPDATE accounts SET balance_cents = balance_cents - %s WHERE id = %s",
                        (debit, acc_to_debit),
                    )
                    return "COMMITTED"
                return "REJECTED_RULE"

    # Under READ COMMITTED, both see 20,000 and both commit -> invariant violated!
    rc_barrier = threading.Barrier(2)
    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(attempt_linked_debit, rc_a, (rc_a, rc_b), "READ COMMITTED", rc_barrier)
        f2 = pool.submit(attempt_linked_debit, rc_b, (rc_a, rc_b), "READ COMMITTED", rc_barrier)
        rc_outcomes = [f1.result(), f2.result()]

    # Under SERIALIZABLE, second transaction raises SerializationFailure (SQLSTATE 40001)
    ser_barrier = threading.Barrier(2)

    def ser_worker(target: uuid.UUID) -> str:
        try:
            return attempt_linked_debit(target, (ser_a, ser_b), "SERIALIZABLE", ser_barrier)
        except SerializationFailure:
            return "SERIALIZATION_FAILURE_40001"

    with ThreadPoolExecutor(max_workers=2) as pool:
        s1 = pool.submit(ser_worker, ser_a)
        s2 = pool.submit(ser_worker, ser_b)
        ser_outcomes = [s1.result(), s2.result()]
    serialization_failures = ser_outcomes.count("SERIALIZATION_FAILURE_40001")

    with psycopg.connect(dsn) as conn:
        rc_sum = conn.execute(
            "SELECT SUM(balance_cents) FROM accounts WHERE id IN (%s, %s)", (rc_a, rc_b)
        ).fetchone()[0]
        ser_sum = conn.execute(
            "SELECT SUM(balance_cents) FROM accounts WHERE id IN (%s, %s)", (ser_a, ser_b)
        ).fetchone()[0]

    assert serialization_failures == 1, (
        f"Expected 1 SerializationFailure, got {serialization_failures}"
    )
    assert ser_sum >= 5_000, f"SERIALIZABLE invariant violated: sum={ser_sum}"

    logger.info(
        "Experiment 2 (Write Skew): READ COMMITTED outcomes=%s sum=%d (violated!) | "
        "SERIALIZABLE outcomes=%s sum=%d (invariant preserved!)",
        rc_outcomes,
        rc_sum,
        ser_outcomes,
        ser_sum,
    )
    return {
        "read_committed_sum": int(rc_sum),
        "serializable_sum": int(ser_sum),
        "serialization_failures": serialization_failures,
    }


def main() -> None:
    dsn = get_database_url()
    run_lost_update_experiment(dsn)
    run_write_skew_experiment(dsn)
    logger.info("All isolation lab experiments passed.")


if __name__ == "__main__":
    main()
