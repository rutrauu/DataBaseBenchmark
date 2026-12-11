-- 002_indexes_and_views.sql
-- Production indexes (Composite, Covering, Partial, GIN) & Materialized View.

-- Fast account lookup per user
CREATE INDEX IF NOT EXISTS idx_accounts_user_id
    ON accounts (user_id);

-- Composite B-Tree powering O(1) keyset cursor pagination for account statements
CREATE INDEX IF NOT EXISTS idx_ledger_account_created_id
    ON ledger_entries (account_id, created_at DESC, id DESC);

-- Covering index enabling Index-Only Scans on monthly category/type aggregations
CREATE INDEX IF NOT EXISTS idx_ledger_created_category_covering
    ON ledger_entries (created_at, category, entry_type) INCLUDE (amount_cents);

-- Partial index targeting only high-value entries (>= $10,000.00) with minimal disk footprint
CREATE INDEX IF NOT EXISTS idx_ledger_high_value_partial
    ON ledger_entries (created_at DESC, amount_cents)
    WHERE ABS(amount_cents) >= 1000000;

-- GIN index (jsonb_path_ops) for rapid JSONB containment queries on transaction metadata
CREATE INDEX IF NOT EXISTS idx_transactions_metadata_gin
    ON transactions USING GIN (metadata jsonb_path_ops);

-- Partial index for Transactional Outbox SKIP LOCKED relay polling
CREATE INDEX IF NOT EXISTS idx_outbox_pending
    ON outbox_events (created_at)
    WHERE status = 'PENDING';

-- Materialized view for sub-millisecond monthly category analytics
CREATE MATERIALIZED VIEW IF NOT EXISTS mv_monthly_category_summary AS
SELECT
    date_trunc('month', created_at AT TIME ZONE 'UTC') AS month_utc,
    category,
    entry_type,
    COUNT(*) AS entry_count,
    SUM(ABS(amount_cents)) AS total_volume_cents
FROM ledger_entries
GROUP BY 1, 2, 3
WITH NO DATA;

CREATE UNIQUE INDEX IF NOT EXISTS idx_mv_monthly_category_unique
    ON mv_monthly_category_summary (month_utc, category, entry_type);
