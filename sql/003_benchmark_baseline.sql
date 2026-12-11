-- 003_benchmark_baseline.sql
-- Unoptimized mirror tables for reproducible Before vs After 1M-row benchmarks.
-- These tables intentionally omit partitioning and secondary indexes.

CREATE TABLE IF NOT EXISTS ledger_entries_unoptimized (
    id UUID PRIMARY KEY,
    transaction_id UUID NOT NULL,
    account_id UUID NOT NULL,
    entry_type TEXT NOT NULL,
    amount_cents BIGINT NOT NULL,
    currency CHAR(3) NOT NULL,
    category TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS transactions_unoptimized (
    id UUID PRIMARY KEY,
    idempotency_key TEXT,
    source_account_id UUID NOT NULL,
    destination_account_id UUID NOT NULL,
    amount_cents BIGINT NOT NULL,
    currency CHAR(3) NOT NULL,
    status TEXT NOT NULL,
    category TEXT NOT NULL,
    metadata JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL
);
