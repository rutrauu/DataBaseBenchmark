# ADR-001: Relational (PostgreSQL) vs. NoSQL & Redis for a Financial Ledger

## Status
Accepted

## Context
Financial ledgers require strict mathematical invariants:
1. Every transfer is a **double-entry** operation (a debit `-amount` and a credit `+amount` whose sum is strictly `0`).
2. Account balances must never silently suffer from **lost updates**, **double spending**, or **write skew** under high concurrency.
3. Payment APIs must guarantee **idempotent retries** without creating duplicate financial movements.
4. Read-heavy endpoints (account balance checks, monthly rollups) and operational controls (sliding-window rate limiting, async event queues) require sub-millisecond latency.

## Decision
We adopt a **polyglot persistence architecture** with clear boundaries:
- **PostgreSQL 16 (System of Record)**: Owns all money movement, user credentials, double-entry `ledger_entries`, `idempotency_keys`, and `outbox_events`.
- **Redis 7 (Speed & Coordination Layer)**: Owns volatile cache-aside reads, atomic Lua sliding-window rate limiting, and Redis Streams (`ledger:events` + `ledger:events:dlq`) relayed from the PostgreSQL outbox.

## Why Not Document/Key-Value NoSQL (MongoDB / DynamoDB) as Primary Ledger?
| Criterion | PostgreSQL 16 | Document / KV NoSQL |
| :--- | :--- | :--- |
| **Multi-row ACID & Locks** | Native row-level `SELECT ... FOR UPDATE` with deterministic UUID ordering prevents deadlocks and double-spends in a single round-trip. | Multi-document transactions add coordinator overhead, lack flexible lock ordering, or hit 100-item / 4MB limits. |
| **Schema & Check Constraints** | Enforces `CHECK (balance_cents >= 0 OR allow_negative)`, `CHECK (amount_cents > 0)`, foreign keys, and `BIGINT` exact integer cents at the storage engine level. | Application-level validation only; schema drift or partial writes risk corrupting ledger invariants. |
| **Isolation Levels** | Supports `READ COMMITTED`, `REPEATABLE READ`, and true SSI (`SERIALIZABLE`, SQLSTATE `40001`) to catch write skew automatically. | Typically limited to single-item CAS or snapshot isolation without SSI predicate locking. |
| **Analytical Queries at 1M+ Rows** | Declarative `RANGE` partitioning, covering `INCLUDE` indexes (Index-Only Scans), partial indexes, GIN indexes for JSONB metadata, and Materialized Views. | Requires separate ETL pipelines or expensive scatter-gather aggregations for ad-hoc SQL reporting. |

## Why Add Redis Instead of Using PostgreSQL for Everything?
- **Rate Limiting**: High-frequency sliding-window counters (`ZREMRANGEBYSCORE` + `ZCARD` + `ZADD`) in PostgreSQL would create heavy MVCC tuple churn and vacuum pressure. An atomic Redis Lua script executes in ~0.2 ms in memory.
- **Cache-Aside**: Offloads repetitive `GET /accounts/{id}` and monthly analytics reads while keeping PostgreSQL authoritative via post-commit invalidation.
- **Event Streaming**: Redis Streams (`XADD` / `XREADGROUP` / `XACK`) decouple webhook/fraud side effects from the synchronous payment path while guaranteeing at-least-once delivery from the PostgreSQL `outbox_events` table.

## Consequences
- All monetary values are stored in integer minor units (`BIGINT` cents) to eliminate IEEE-754 floating-point rounding bugs.
- Every transfer atomically writes to `accounts`, `transactions`, `ledger_entries`, `outbox_events`, and `idempotency_keys` in one ACID transaction.
- Cache and stream state are treated as disposable/rebuildable from PostgreSQL at any time.
