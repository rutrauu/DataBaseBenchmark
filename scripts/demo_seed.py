"""Lightweight idempotent demo seeder for cloud deployments & quick local testing."""

from __future__ import annotations

import logging
import os

from app.db import Database
from app.redis_client import RedisService
from app.schemas import TransferCreateRequest
from app.security import hash_password
from app.services.cache_service import CacheService
from app.services.ledger_service import LedgerService

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def seed_demo() -> None:
    db_url = os.environ.get(
        "DATABASE_URL",
        "postgresql://ledgerscale:ledgerscale@localhost:5432/ledgerscale",
    )
    redis_url = os.environ.get("REDIS_URL", "redis://localhost:6379/0")

    db = Database(db_url, min_size=1, max_size=4)
    redis_svc = RedisService(redis_url)
    cache = CacheService(redis_svc)
    ledger = LedgerService(db, cache)

    try:
        with db.transaction() as conn:
            existing = conn.execute(
                "SELECT id FROM users WHERE email = 'demo@ledgerscale.dev'"
            ).fetchone()
            if existing is not None:
                logger.info("Demo user already exists (id=%s). Skipping demo seed.", existing["id"])
                return

            user_row = conn.execute(
                """
                INSERT INTO users (email, full_name, password_hash, role)
                VALUES ('demo@ledgerscale.dev', 'Recruiter Demo User', %s, 'user')
                RETURNING id
                """,
                (hash_password("DemoPass123!"),),
            ).fetchone()
            assert user_row is not None
            user_id = str(user_row["id"])

        acc_primary = ledger.create_account(
            user_id=user_id, currency="USD", initial_balance_cents=1_000_000
        )
        acc_savings = ledger.create_account(
            user_id=user_id, currency="USD", initial_balance_cents=250_000
        )

        for i in range(25):
            payload = TransferCreateRequest(
                source_account_id=acc_primary["id"],
                destination_account_id=acc_savings["id"],
                amount_cents=1_000 + (i * 100),
                currency="USD",
                category="transfer" if i % 2 == 0 else "savings",
                metadata={"channel": "web", "region": "us", "demo_seq": i + 1},
            )
            ledger.execute_transfer(
                user_id=user_id,
                role="user",
                idempotency_key=f"demo-transfer-{i + 1:03d}",
                payload=payload,
            )

        logger.info(
            "Seeded demo account (demo@ledgerscale.dev / DemoPass123!) with 25 sample transfers."
        )
    finally:
        db.close()
        redis_svc.close()


if __name__ == "__main__":
    seed_demo()
