# LedgerScale — High-Throughput Financial Ledger & PostgreSQL Optimization Suite

[![CI](https://github.com/rutrauu/DataBaseBenchmark/actions/workflows/ci.yml/badge.svg)](https://github.com/rutrauu/DataBaseBenchmark/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?logo=fastapi&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-336791?logo=postgresql&logoColor=white)
![Redis](https://img.shields.io/badge/Redis-7-DC382D?logo=redis&logoColor=white)

**LedgerScale** is a production-grade double-entry financial ledger, idempotent payment API, and PostgreSQL performance benchmark suite engineered to demonstrate backend & data engineering maturity beyond basic CRUD.

It combines **1M+ row PostgreSQL query optimization** (`EXPLAIN (ANALYZE, BUFFERS)`), **strict ACID concurrency control** (deterministic lock ordering, double-spend prevention, `SERIALIZABLE` write-skew detection), **atomic idempotency**, **Redis sliding-window rate limiting & cache-aside**, and a **Transactional Outbox + Redis Streams + Dead Letter Queue** pipeline.

---

## Architecture

```mermaid
flowchart LR
    Client["Client / Swagger UI"] -->|"Bearer JWT + Idempotency-Key"| RL["Sliding-Window Rate Limiter (Redis Lua)"]
    RL --> API["FastAPI Service (Python 3.11)"]
    API -->|"Cache-Aside (Read / Invalidate)"| RedisCache[("Redis 7 Cache")]
    API -->|"Single ACID Tx: Lock Order + Double-Entry + Outbox"| PG[("PostgreSQL 16 (Partitioned Ledger)")]
    Relay["Outbox Relay Worker (SKIP LOCKED)"] -->|"Poll PENDING"| PG
    Relay -->|"XADD ledger:events"| Stream["Redis Streams"]
    Stream -->|"XREADGROUP / XACK"| Consumer["Idempotent Event Consumer"]
    Consumer -->|"processed_events"| PG
    Consumer -->|"Max Retries Exceeded"| DLQ["Dead Letter Stream (ledger:events:dlq)"]
```

---

## Core Engineering Pillars

### 1. Database Modeling & 1M-Row Optimization (`sql/`)
- **Double-Entry Invariant**: Every transfer inserts a balanced pair of `DEBIT` (`-amount_cents`) and `CREDIT` (`+amount_cents`) rows in `ledger_entries` using integer `BIGINT` minor units (zero floating-point drift).
- **Declarative Monthly Partitioning**: `ledger_entries` is partitioned via `PARTITION BY RANGE (created_at)` across monthly child tables (`2026_01`..`2027_12` + `default`), enabling partition pruning on time-bounded analytics.
- **Purpose-Built Indexes**:
  - **Composite B-Tree** `(account_id, created_at DESC, id DESC)`: powers O(1) keyset cursor pagination without `OFFSET` scanning.
  - **Covering Index** `(created_at, category, entry_type) INCLUDE (amount_cents)`: enables `Index Only Scan` on monthly rollups without heap fetches.
  - **Partial Index** `(created_at DESC, amount_cents) WHERE ABS(amount_cents) >= 1000000`: indexes only high-value (`>= $10,000`) entries with a fraction of the disk footprint.
  - **GIN Index** `USING GIN (metadata jsonb_path_ops)`: accelerates JSONB containment queries (`@>`) for fraud/risk filtering.
  - **Materialized View** (`mv_monthly_category_summary`) with unique index supporting `REFRESH MATERIALIZED VIEW CONCURRENTLY`.

### 2. Concurrency, Locks & Isolation Levels (`app/services/ledger_service.py` & `benchmarks/isolation_lab.py`)
- **Deadlock Prevention**: Accounts involved in a transfer are always locked in deterministic UUID sort order (`ORDER BY id FOR UPDATE`), eliminating circular wait deadlocks under simultaneous bidirectional (`A -> B` and `B -> A`) load.
- **Double-Spend Protection**: Row-level `FOR UPDATE` locks combined with database `CHECK (balance_cents >= 0 OR allow_negative)` guarantee at most one concurrent withdrawal can succeed when funds are scarce.
- **Isolation Lab**: Includes reproducible experiments contrasting naive read-modify-write vs `FOR UPDATE` (Lost Update) and `READ COMMITTED` vs `SERIALIZABLE` (`SQLSTATE 40001` `SerializationFailure` on Write Skew).

### 3. Production Resilience & Security
- **Atomic Idempotency**: `Idempotency-Key` claims are coordinated via `INSERT ... ON CONFLICT DO NOTHING` inside PostgreSQL; payload mismatches return `409 Conflict`, and concurrent identical requests serialize cleanly and replay the exact response (`X-Idempotent-Replayed: true`).
- **Sliding-Window Rate Limiting**: Atomic Redis Lua script (`ZREMRANGEBYSCORE` / `ZCARD` / `ZADD` / `PEXPIRE`) emitting standard `X-RateLimit-*` and `Retry-After` headers.
- **Transactional Outbox + DLQ**: Events are persisted to `outbox_events` in the same ACID commit as ledger entries, polled via `FOR UPDATE SKIP LOCKED`, published to Redis Streams (`ledger:events`), deduplicated via `processed_events`, and routed to `ledger:events:dlq` after retry exhaustion.
- **Auth & RBAC**: Argon2 password hashing (`argon2-cffi`) and HS256 JWT access/refresh tokens (`PyJWT`).

See [docs/ADR-001-relational-vs-nosql.md](docs/ADR-001-relational-vs-nosql.md) for the architectural trade-off analysis comparing PostgreSQL, NoSQL, and Redis.

---

## 1M-Row Benchmark Results (`EXPLAIN (ANALYZE, BUFFERS)`)

<!-- BENCHMARKS_START -->
Measured on `1,000,000` ledger entries (`500,000` transactions, `5,000` accounts) using PostgreSQL 16 `EXPLAIN (ANALYZE, BUFFERS)`:

| Query | Scenario | Before (ms) | After (ms) | Speedup | Before Scan | After Scan |
| :--- | :--- | ---: | ---: | ---: | :--- | :--- |
| **Q1** | Deep Account Statement Pagination | 35.373 | 0.556 | **63.6x** | `Limit, Gather Merge, Sort, Seq Scan` | `Limit, Merge Append, Index Scan` |
| **Q2** | Monthly Category Volume Rollup | 45.574 | 20.769 | **2.2x** | `Aggregate, Gather Merge, Sort, Seq Scan` | `Aggregate, Seq Scan` |
| **Q3** | High-Value Fraud Detection (>= $10,000) | 35.620 | 0.521 | **68.4x** | `Limit, Gather Merge, Sort, Seq Scan` | `Limit, Merge Append, Index Scan` |
| **Q4** | JSONB Risk Metadata Search | 5.062 | 3.303 | **1.5x** | `Limit, Seq Scan` | `Limit, Bitmap Heap Scan, Bitmap Index Scan` |
| **Q5** | Monthly Analytics (Raw vs MatView vs Redis) (Redis: 0.139 ms) | 48.034 | 0.017 | **2825.5x** | `Aggregate, Gather Merge, Sort, Seq Scan` | `Seq Scan` |

- **Partial High-Value Index (`>= $10,000`)**: `None` vs Composite B-Tree: `None`
- **Unoptimized Heap vs Partitioned Total**: `150 MB` vs `305 MB`
- Full plans & buffer telemetry: [docs/BENCHMARKS.md](docs/BENCHMARKS.md)
<!-- BENCHMARKS_END -->

---

## Quick Start (Docker)

```bash
# 1. Start PostgreSQL 16, Redis 7, FastAPI API, and Outbox/Stream Worker
docker compose up -d --build

# 2. Verify health (PostgreSQL + Redis latency)
curl http://localhost:8000/health

# 3. Seed demo user (demo@ledgerscale.dev / DemoPass123!)
docker compose exec api python -m scripts.demo_seed

# 4. Open interactive Swagger UI
# http://localhost:8000/docs
```

---

## Running the 1M-Row Benchmarks & Isolation Lab

```bash
# Stream 1,000,000 ledger entries (500,000 transfers) via PostgreSQL COPY + VACUUM ANALYZE
python -m scripts.seed_1m --entries 1000000 --reset

# Run Before-vs-After EXPLAIN (ANALYZE, BUFFERS) benchmarks
python -m scripts.run_benchmarks

# Run the Lost Update & SERIALIZABLE Write Skew experiments
python -m benchmarks.isolation_lab
```

---

## Automated Tests & Linting

```bash
# Lint check
ruff check .

# Offline unit tests (Argon2, JWT, keyset cursor codec, canonical hashing, schemas)
pytest tests/test_unit_core.py -v

# Full suite (unit + live PostgreSQL/Redis concurrency, idempotency, isolation, DLQ tests)
pytest -v
```

---

## Cloud Deployment (Free Tier)

Follow [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) to deploy LedgerScale in ~5 minutes using **Neon** (PostgreSQL 16), **Upstash** (Redis 7), and **Render** (`render.yaml`).
