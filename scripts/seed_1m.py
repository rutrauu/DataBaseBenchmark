"""High-speed 1M+ row synthetic dataset seeder using PostgreSQL COPY protocol."""

from __future__ import annotations

import argparse
import json
import logging
import os
import random
import time
import uuid
from datetime import UTC, datetime, timedelta

import psycopg

from app.security import hash_password

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

CATEGORIES = ("transfer", "checkout", "subscription", "payout", "refund", "settlement")
CHANNELS = ("mobile", "web", "api")
REGIONS = ("us", "eu", "latam", "apac")


def get_database_url() -> str:
    return os.environ.get(
        "DATABASE_URL",
        "postgresql://ledgerscale:ledgerscale@localhost:5432/ledgerscale",
    )


def seed_dataset(
    database_url: str,
    target_entries: int = 1_000_000,
    num_users: int = 1_000,
    num_accounts: int = 5_000,
    batch_tx_size: int = 12_500,
    reset: bool = False,
) -> dict[str, float | int]:
    """Stream synthetic double-entry ledger data into optimized & baseline tables via COPY."""
    if target_entries % 2 != 0:
        target_entries += 1
    total_tx = target_entries // 2

    rng = random.Random(42)
    start_time = time.perf_counter()

    with psycopg.connect(database_url, autocommit=False) as conn:
        if reset:
            logger.info("Truncating existing tables (--reset)...")
            conn.execute(
                """
                TRUNCATE TABLE
                    outbox_events,
                    processed_events,
                    idempotency_keys,
                    ledger_entries,
                    transactions,
                    accounts,
                    users,
                    ledger_entries_unoptimized,
                    transactions_unoptimized
                RESTART IDENTITY CASCADE;
                """
            )
            conn.commit()

        existing_count = conn.execute("SELECT COUNT(*) FROM ledger_entries;").fetchone()[0]
        if existing_count >= target_entries and not reset:
            logger.info(
                "ledger_entries already has %d rows (>= %d). Use --reset to reseed.",
                existing_count,
                target_entries,
            )
            return {"ledger_entries": existing_count, "elapsed_seconds": 0.0}

        # 1. Seed Users
        logger.info("Seeding %d synthetic users via COPY...", num_users)
        shared_pw_hash = hash_password("BenchmarkPass123!")
        user_ids: list[uuid.UUID] = [uuid.uuid4() for _ in range(num_users)]
        base_created = datetime(2026, 1, 1, 0, 0, 0, tzinfo=UTC)

        with conn.cursor() as cur:
            with cur.copy(
                "COPY users (id, email, full_name, password_hash, role, created_at) FROM STDIN"
            ) as copy:
                for i, uid in enumerate(user_ids):
                    role = "merchant" if i < 50 else "user"
                    copy.write_row(
                        (
                            uid,
                            f"bench_user_{i}@ledgerscale.local",
                            f"Benchmark User {i}",
                            shared_pw_hash,
                            role,
                            base_created,
                        )
                    )

        # 2. Seed Accounts (first 10 accounts act as high-volume merchant/settlement hubs)
        logger.info("Seeding %d accounts via COPY...", num_accounts)
        account_ids: list[uuid.UUID] = [uuid.uuid4() for _ in range(num_accounts)]
        with conn.cursor() as cur:
            with cur.copy(
                """
                COPY accounts (
                    id, user_id, currency, balance_cents, allow_negative,
                    version, status, created_at, updated_at
                ) FROM STDIN
                """
            ) as copy:
                for i, aid in enumerate(account_ids):
                    owner_id = user_ids[i % num_users]
                    copy.write_row(
                        (
                            aid,
                            owner_id,
                            "USD",
                            100_000_000,
                            i < 10,
                            1,
                            "ACTIVE",
                            base_created,
                            base_created,
                        )
                    )
        conn.commit()

        # 3. Stream Transactions + Ledger Entries in batches into both optimized and baseline tables
        logger.info(
            "Streaming %d transactions (%d ledger entries) across 2026-01..2026-12...",
            total_tx,
            target_entries,
        )
        year_seconds = 365 * 24 * 3600
        hot_accounts = account_ids[:10]
        regular_accounts = account_ids[10:]

        inserted_tx = 0
        while inserted_tx < total_tx:
            current_batch = min(batch_tx_size, total_tx - inserted_tx)
            tx_rows: list[tuple] = []
            entry_rows: list[tuple] = []

            for _ in range(current_batch):
                tx_id = uuid.uuid4()
                # 25% of traffic hits hot merchant accounts for realistic deep pagination
                if rng.random() < 0.25:
                    src = rng.choice(regular_accounts)
                    dst = rng.choice(hot_accounts)
                else:
                    src, dst = rng.sample(account_ids, 2)

                # ~1% high-value transactions (>= $10,000.00 = 1,000,000 cents)
                if rng.random() < 0.01:
                    amount = rng.randint(1_000_000, 10_000_000)
                else:
                    amount = rng.randint(100, 250_000)

                category = rng.choice(CATEGORIES)
                created_at = base_created + timedelta(seconds=rng.randint(0, year_seconds - 1))

                risk_roll = rng.random()
                risk_flag = (
                    "high"
                    if risk_roll < 0.015
                    else ("medium" if risk_roll < 0.12 else "low")
                )
                metadata_json = json.dumps(
                    {
                        "channel": rng.choice(CHANNELS),
                        "region": rng.choice(REGIONS),
                        "risk_flag": risk_flag,
                    },
                    separators=(",", ":"),
                )

                tx_rows.append(
                    (
                        tx_id,
                        None,
                        src,
                        dst,
                        amount,
                        "USD",
                        "COMPLETED",
                        category,
                        metadata_json,
                        created_at,
                    )
                )

                entry_rows.append(
                    (
                        uuid.uuid4(),
                        tx_id,
                        src,
                        "DEBIT",
                        -amount,
                        "USD",
                        category,
                        created_at,
                    )
                )
                entry_rows.append(
                    (
                        uuid.uuid4(),
                        tx_id,
                        dst,
                        "CREDIT",
                        amount,
                        "USD",
                        category,
                        created_at,
                    )
                )

            with conn.cursor() as cur:
                with cur.copy(
                    """
                    COPY transactions (
                        id, idempotency_key, source_account_id, destination_account_id,
                        amount_cents, currency, status, category, metadata, created_at
                    ) FROM STDIN
                    """
                ) as copy_tx:
                    for row in tx_rows:
                        copy_tx.write_row(row)

                with cur.copy(
                    """
                    COPY transactions_unoptimized (
                        id, idempotency_key, source_account_id, destination_account_id,
                        amount_cents, currency, status, category, metadata, created_at
                    ) FROM STDIN
                    """
                ) as copy_tx_unopt:
                    for row in tx_rows:
                        copy_tx_unopt.write_row(row)

                with cur.copy(
                    """
                    COPY ledger_entries (
                        id, transaction_id, account_id, entry_type,
                        amount_cents, currency, category, created_at
                    ) FROM STDIN
                    """
                ) as copy_le:
                    for row in entry_rows:
                        copy_le.write_row(row)

                with cur.copy(
                    """
                    COPY ledger_entries_unoptimized (
                        id, transaction_id, account_id, entry_type,
                        amount_cents, currency, category, created_at
                    ) FROM STDIN
                    """
                ) as copy_le_unopt:
                    for row in entry_rows:
                        copy_le_unopt.write_row(row)

            conn.commit()
            inserted_tx += current_batch
            logger.info(
                "Inserted %d / %d ledger entries (%.1f%%)",
                inserted_tx * 2,
                target_entries,
                (inserted_tx / total_tx) * 100.0,
            )

        logger.info("Refreshing materialized view mv_monthly_category_summary...")
        conn.execute("REFRESH MATERIALIZED VIEW mv_monthly_category_summary;")
        conn.commit()

    # 4. Run VACUUM ANALYZE outside transaction blocks for clean visibility maps & planner stats
    logger.info("Running VACUUM ANALYZE on all ledger & benchmark tables...")
    with psycopg.connect(database_url, autocommit=True) as vac_conn:
        for table in (
            "users",
            "accounts",
            "transactions",
            "transactions_unoptimized",
            "ledger_entries",
            "ledger_entries_unoptimized",
            "mv_monthly_category_summary",
        ):
            vac_conn.execute(f"VACUUM ANALYZE {table};")

    elapsed = round(time.perf_counter() - start_time, 2)
    logger.info("Seeding complete: %d ledger entries in %.2fs", target_entries, elapsed)
    return {"ledger_entries": target_entries, "transactions": total_tx, "elapsed_seconds": elapsed}


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed 1M+ synthetic LedgerScale rows via COPY.")
    parser.add_argument(
        "--entries",
        type=int,
        default=1_000_000,
        help="Total ledger_entries to generate (default: 1,000,000)",
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Truncate existing tables before seeding",
    )
    args = parser.parse_args()
    seed_dataset(
        database_url=get_database_url(),
        target_entries=args.entries,
        reset=args.reset,
    )


if __name__ == "__main__":
    main()
