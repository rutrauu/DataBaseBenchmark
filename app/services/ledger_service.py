"""Core ACID financial ledger service: double-entry transfers, locks, idempotency, pagination."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from psycopg.types.json import Jsonb

from app.db import Database
from app.schemas import (
    TransferCreateRequest,
    compute_request_hash,
    decode_cursor,
    encode_cursor,
)
from app.services.cache_service import CacheService


class LedgerService:
    """Handles accounts, idempotent double-entry transfers, statements, and analytics."""

    def __init__(self, db: Database, cache: CacheService) -> None:
        self._db = db
        self._cache = cache

    def create_account(
        self,
        user_id: str,
        currency: str,
        initial_balance_cents: int = 0,
    ) -> dict[str, Any]:
        with self._db.transaction() as conn:
            row = conn.execute(
                """
                INSERT INTO accounts (user_id, currency, balance_cents)
                VALUES (%s, %s, %s)
                RETURNING
                    id, user_id, currency, balance_cents, status, version, created_at, updated_at
                """,
                (user_id, currency, initial_balance_cents),
            ).fetchone()
        assert row is not None
        return dict(row)

    def list_accounts(self, user_id: str) -> list[dict[str, Any]]:
        with self._db.connection() as conn:
            rows = conn.execute(
                """
                SELECT id, user_id, currency, balance_cents, status, version, created_at, updated_at
                FROM accounts
                WHERE user_id = %s
                ORDER BY created_at DESC
                """,
                (user_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_account(
        self,
        account_id: UUID,
        user_id: str,
        role: str,
    ) -> tuple[dict[str, Any], str]:
        """Fetch account details via cache-aside. Returns (account_dict, 'HIT'|'MISS')."""
        account_id_str = str(account_id)
        cached = self._cache.get_account(account_id_str)
        if cached is not None:
            if str(cached["user_id"]) != user_id and role != "admin":
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You do not have access to this account",
                )
            return cached, "HIT"

        with self._db.connection() as conn:
            row = conn.execute(
                """
                SELECT id, user_id, currency, balance_cents, status, version, created_at, updated_at
                FROM accounts
                WHERE id = %s
                """,
                (account_id_str,),
            ).fetchone()

        if row is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found")

        account = dict(row)
        if str(account["user_id"]) != user_id and role != "admin":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have access to this account",
            )

        self._cache.set_account(account_id_str, account)
        return account, "MISS"

    def execute_transfer(
        self,
        user_id: str,
        role: str,
        idempotency_key: str,
        payload: TransferCreateRequest,
    ) -> tuple[dict[str, Any], int, bool]:
        """Execute an atomic, idempotent, deadlock-free double-entry transfer.

        Returns (response_payload, status_code, is_replayed).
        """
        clean_key = idempotency_key.strip()
        if not clean_key or len(clean_key) > 128:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Idempotency-Key header must be 1..128 non-whitespace characters",
            )

        request_hash = compute_request_hash(payload.model_dump(mode="json"))
        src_id = str(payload.source_account_id)
        dst_id = str(payload.destination_account_id)

        if src_id == dst_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Source and destination accounts must be different",
            )

        with self._db.transaction() as conn:
            # 1. Atomic idempotency claim (concurrent duplicates block on PK until first commits)
            inserted = conn.execute(
                """
                INSERT INTO idempotency_keys (user_id, key, request_hash, status)
                VALUES (%s, %s, %s, 'IN_PROGRESS')
                ON CONFLICT (user_id, key) DO NOTHING
                RETURNING status
                """,
                (user_id, clean_key, request_hash),
            ).fetchone()

            if inserted is None:
                existing = conn.execute(
                    """
                    SELECT request_hash, status, response_code, response_body
                    FROM idempotency_keys
                    WHERE user_id = %s AND key = %s
                    """,
                    (user_id, clean_key),
                ).fetchone()
                if existing is None:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Idempotency state conflict; please retry",
                    )
                if existing["request_hash"] != request_hash:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Idempotency-Key was already used with a different payload",
                    )
                if existing["status"] == "COMPLETED":
                    return (
                        dict(existing["response_body"]),
                        int(existing["response_code"] or 201),
                        True,
                    )
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="A transfer with this Idempotency-Key is currently in progress",
                )

            # 2. Deterministic lock ordering prevents A->B / B->A circular deadlocks
            first_id, second_id = sorted((src_id, dst_id))
            locked_rows = conn.execute(
                """
                SELECT id, user_id, currency, balance_cents, allow_negative, status
                FROM accounts
                WHERE id IN (%s, %s)
                ORDER BY id
                FOR UPDATE
                """,
                (first_id, second_id),
            ).fetchall()

            accounts_by_id = {str(r["id"]): dict(r) for r in locked_rows}
            src = accounts_by_id.get(src_id)
            dst = accounts_by_id.get(dst_id)

            if src is None or dst is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Source or destination account not found",
                )

            if str(src["user_id"]) != user_id and role != "admin":
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You can only transfer from accounts you own",
                )

            if src["status"] != "ACTIVE" or dst["status"] != "ACTIVE":
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Both accounts must be ACTIVE",
                )

            if src["currency"] != payload.currency or dst["currency"] != payload.currency:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Account currencies must match transfer currency",
                )

            if src["balance_cents"] < payload.amount_cents and not src["allow_negative"]:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="Insufficient funds in source account",
                )

            # 3. Apply atomic balance updates
            conn.execute(
                """
                UPDATE accounts
                SET balance_cents = balance_cents - %s, version = version + 1, updated_at = NOW()
                WHERE id = %s
                """,
                (payload.amount_cents, src_id),
            )
            conn.execute(
                """
                UPDATE accounts
                SET balance_cents = balance_cents + %s, version = version + 1, updated_at = NOW()
                WHERE id = %s
                """,
                (payload.amount_cents, dst_id),
            )

            # 4. Record transaction
            tx_row = conn.execute(
                """
                INSERT INTO transactions (
                    idempotency_key,
                    source_account_id,
                    destination_account_id,
                    amount_cents,
                    currency,
                    status,
                    category,
                    metadata
                )
                VALUES (%s, %s, %s, %s, %s, 'COMPLETED', %s, %s)
                RETURNING id, created_at
                """,
                (
                    clean_key,
                    src_id,
                    dst_id,
                    payload.amount_cents,
                    payload.currency,
                    payload.category,
                    Jsonb(payload.metadata),
                ),
            ).fetchone()
            assert tx_row is not None
            tx_id = tx_row["id"]
            tx_created_at: datetime = tx_row["created_at"]

            # 5. Double-entry ledger records (zero-sum invariant: -amount + +amount == 0)
            conn.execute(
                """
                INSERT INTO ledger_entries (
                    transaction_id, account_id, entry_type,
                    amount_cents, currency, category, created_at
                )
                VALUES
                    (%s, %s, 'DEBIT', %s, %s, %s, %s),
                    (%s, %s, 'CREDIT', %s, %s, %s, %s)
                """,
                (
                    tx_id,
                    src_id,
                    -payload.amount_cents,
                    payload.currency,
                    payload.category,
                    tx_created_at,
                    tx_id,
                    dst_id,
                    payload.amount_cents,
                    payload.currency,
                    payload.category,
                    tx_created_at,
                ),
            )

            response_body: dict[str, Any] = {
                "transaction_id": str(tx_id),
                "source_account_id": src_id,
                "destination_account_id": dst_id,
                "amount_cents": payload.amount_cents,
                "currency": payload.currency,
                "status": "COMPLETED",
                "category": payload.category,
                "created_at": tx_created_at.isoformat(),
            }

            # 6. Transactional Outbox event in the same ACID commit
            outbox_payload = {
                **response_body,
                "metadata": payload.metadata,
            }
            conn.execute(
                """
                INSERT INTO outbox_events (aggregate_type, aggregate_id, event_type, payload)
                VALUES ('transaction', %s, 'TRANSFER_COMPLETED', %s)
                """,
                (tx_id, Jsonb(outbox_payload)),
            )

            # 7. Persist idempotent response
            conn.execute(
                """
                UPDATE idempotency_keys
                SET status = 'COMPLETED', response_code = 201, response_body = %s
                WHERE user_id = %s AND key = %s
                """,
                (Jsonb(response_body), user_id, clean_key),
            )

        # 8. Post-commit cache invalidation
        self._cache.invalidate_accounts((src_id, dst_id))
        self._cache.invalidate_monthly_analytics(tx_created_at.astimezone(UTC).strftime("%Y-%m"))
        return response_body, 201, False

    def get_account_statement(
        self,
        account_id: UUID,
        user_id: str,
        role: str,
        limit: int = 20,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        """Keyset-paginated account statement powered by composite B-Tree index."""
        account_id_str = str(account_id)
        with self._db.connection() as conn:
            acc = conn.execute(
                "SELECT id, user_id FROM accounts WHERE id = %s",
                (account_id_str,),
            ).fetchone()
            if acc is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Account not found",
                )
            if str(acc["user_id"]) != user_id and role != "admin":
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You do not have access to this account statement",
                )

            if cursor is not None:
                try:
                    cursor_ts, cursor_id = decode_cursor(cursor)
                except ValueError as exc:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=str(exc),
                    ) from exc

                rows = conn.execute(
                    """
                    SELECT
                        id, transaction_id, account_id, entry_type,
                        amount_cents, currency, category, created_at
                    FROM ledger_entries
                    WHERE account_id = %s AND (created_at, id) < (%s, %s)
                    ORDER BY created_at DESC, id DESC
                    LIMIT %s
                    """,
                    (account_id_str, cursor_ts, str(cursor_id), limit + 1),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT
                        id, transaction_id, account_id, entry_type,
                        amount_cents, currency, category, created_at
                    FROM ledger_entries
                    WHERE account_id = %s
                    ORDER BY created_at DESC, id DESC
                    LIMIT %s
                    """,
                    (account_id_str, limit + 1),
                ).fetchall()

        has_more = len(rows) > limit
        items = [dict(r) for r in rows[:limit]]
        next_cursor = (
            encode_cursor(items[-1]["created_at"], items[-1]["id"])
            if has_more and items
            else None
        )
        return {
            "account_id": account_id_str,
            "items": items,
            "next_cursor": next_cursor,
            "has_more": has_more,
        }

    def get_monthly_summary(self, month: str) -> tuple[dict[str, Any], str]:
        """Partition-pruned + covering-index monthly rollup with Redis cache-aside."""
        try:
            year_str, month_str = month.split("-")
            year = int(year_str)
            month_num = int(month_str)
            month_start = datetime(year, month_num, 1, tzinfo=UTC)
        except (ValueError, TypeError) as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="month parameter must follow YYYY-MM format (e.g. 2026-06)",
            ) from exc

        if month_num == 12:
            month_end = datetime(year + 1, 1, 1, tzinfo=UTC)
        else:
            month_end = datetime(year, month_num + 1, 1, tzinfo=UTC)

        cached = self._cache.get_monthly_analytics(month)
        if cached is not None:
            return {"month": month, "breakdown": cached}, "HIT"

        with self._db.connection() as conn:
            rows = conn.execute(
                """
                SELECT
                    category,
                    entry_type,
                    COUNT(*)::bigint AS entry_count,
                    COALESCE(SUM(ABS(amount_cents)), 0)::bigint AS total_volume_cents
                FROM ledger_entries
                WHERE created_at >= %s AND created_at < %s
                GROUP BY category, entry_type
                ORDER BY total_volume_cents DESC
                """,
                (month_start, month_end),
            ).fetchall()

        breakdown = [dict(r) for r in rows]
        self._cache.set_monthly_analytics(month, breakdown)
        return {"month": month, "breakdown": breakdown}, "MISS"
