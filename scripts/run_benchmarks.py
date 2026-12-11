"""Reproducible EXPLAIN (ANALYZE, BUFFERS) benchmark suite for 1M+ rows."""

from __future__ import annotations

import json
import logging
import os
import statistics
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg
import redis

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

ROOT_DIR = Path(__file__).resolve().parent.parent
RESULTS_JSON = ROOT_DIR / "benchmarks" / "results.json"
BENCHMARKS_MD = ROOT_DIR / "docs" / "BENCHMARKS.md"
README_MD = ROOT_DIR / "README.md"


def get_database_url() -> str:
    return os.environ.get(
        "DATABASE_URL",
        "postgresql://ledgerscale:ledgerscale@localhost:5432/ledgerscale",
    )


def get_redis_url() -> str:
    return os.environ.get("REDIS_URL", "redis://localhost:6379/0")


def _extract_node_types(plan_node: dict[str, Any], collected: list[str] | None = None) -> list[str]:
    if collected is None:
        collected = []
    node_type = plan_node.get("Node Type")
    if node_type and node_type not in collected:
        collected.append(node_type)
    for child in plan_node.get("Plans", []):
        _extract_node_types(child, collected)
    return collected


def explain_query(
    conn: psycopg.Connection,
    sql: str,
    params: tuple[Any, ...] = (),
    runs: int = 3,
) -> dict[str, Any]:
    """Run EXPLAIN (ANALYZE, BUFFERS) multiple times and return median metrics + text plan."""
    exec_times: list[float] = []
    plan_times: list[float] = []
    last_json: dict[str, Any] = {}

    # 1 warmup run + N measured runs
    conn.execute(f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {sql}", params).fetchone()

    for _ in range(runs):
        row = conn.execute(f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {sql}", params).fetchone()
        assert row is not None
        last_json = row[0][0]
        exec_times.append(float(last_json["Execution Time"]))
        plan_times.append(float(last_json["Planning Time"]))

    text_rows = conn.execute(f"EXPLAIN (ANALYZE, BUFFERS) {sql}", params).fetchall()
    text_plan = "\n".join(r[0] for r in text_rows)

    root_plan = last_json["Plan"]
    return {
        "execution_time_ms": round(statistics.median(exec_times), 3),
        "planning_time_ms": round(statistics.median(plan_times), 3),
        "shared_hit_blocks": int(root_plan.get("Shared Hit Blocks", 0)),
        "shared_read_blocks": int(root_plan.get("Shared Read Blocks", 0)),
        "node_types": _extract_node_types(root_plan),
        "actual_rows": int(root_plan.get("Actual Rows", 0)),
        "explain_text": text_plan,
    }


def run_all_benchmarks(
    database_url: str | None = None, redis_url: str | None = None
) -> dict[str, Any]:
    dsn = database_url or get_database_url()
    r_url = redis_url or get_redis_url()

    with psycopg.connect(dsn) as conn:
        counts = conn.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM ledger_entries) AS ledger_entries_count,
                (SELECT COUNT(*) FROM transactions) AS transactions_count,
                (SELECT COUNT(*) FROM accounts) AS accounts_count
            """
        ).fetchone()
        assert counts is not None
        ledger_count, tx_count, accounts_count = int(counts[0]), int(counts[1]), int(counts[2])

        # Find a hot account and compute a keyset anchor at offset 5000
        hot_acc_row = conn.execute(
            """
            SELECT account_id, COUNT(*) AS cnt
            FROM ledger_entries
            GROUP BY account_id
            ORDER BY cnt DESC
            LIMIT 1
            """
        ).fetchone()
        if hot_acc_row is None:
            raise RuntimeError("No data in ledger_entries. Run scripts/seed_1m.py first.")
        hot_account_id = hot_acc_row[0]
        hot_account_entries = int(hot_acc_row[1])
        deep_offset = min(5000, max(100, hot_account_entries // 2))

        anchor_row = conn.execute(
            """
            SELECT created_at, id
            FROM ledger_entries
            WHERE account_id = %s
            ORDER BY created_at DESC, id DESC
            LIMIT 1 OFFSET %s
            """,
            (hot_account_id, deep_offset - 1),
        ).fetchone()
        assert anchor_row is not None
        anchor_ts, anchor_id = anchor_row[0], anchor_row[1]

        logger.info("Running Q1: Deep Account Statement Pagination (offset=%d)...", deep_offset)
        q1_before = explain_query(
            conn,
            """
            SELECT id, transaction_id, account_id, entry_type, amount_cents, created_at
            FROM ledger_entries_unoptimized
            WHERE account_id = %s
            ORDER BY created_at DESC, id DESC
            LIMIT 20 OFFSET %s
            """,
            (hot_account_id, deep_offset),
        )
        q1_after = explain_query(
            conn,
            """
            SELECT id, transaction_id, account_id, entry_type, amount_cents, created_at
            FROM ledger_entries
            WHERE account_id = %s AND (created_at, id) < (%s, %s)
            ORDER BY created_at DESC, id DESC
            LIMIT 20
            """,
            (hot_account_id, anchor_ts, anchor_id),
        )

        logger.info("Running Q2: Monthly Analytics (Partition Pruning + Covering Index)...")
        q2_before = explain_query(
            conn,
            """
            SELECT
                category, entry_type,
                COUNT(*) AS entry_count,
                SUM(ABS(amount_cents)) AS total_volume
            FROM ledger_entries_unoptimized
            WHERE created_at >= '2026-06-01 00:00:00+00' AND created_at < '2026-07-01 00:00:00+00'
            GROUP BY category, entry_type
            """,
        )
        q2_after = explain_query(
            conn,
            """
            SELECT
                category, entry_type,
                COUNT(*) AS entry_count,
                SUM(ABS(amount_cents)) AS total_volume
            FROM ledger_entries
            WHERE created_at >= '2026-06-01 00:00:00+00' AND created_at < '2026-07-01 00:00:00+00'
            GROUP BY category, entry_type
            """,
        )

        logger.info("Running Q3: High-Value Fraud Scan (>= $10,000 Partial Index)...")
        q3_before = explain_query(
            conn,
            """
            SELECT id, transaction_id, account_id, amount_cents, created_at
            FROM ledger_entries_unoptimized
            WHERE ABS(amount_cents) >= 1000000
            ORDER BY created_at DESC
            LIMIT 50
            """,
        )
        q3_after = explain_query(
            conn,
            """
            SELECT id, transaction_id, account_id, amount_cents, created_at
            FROM ledger_entries
            WHERE ABS(amount_cents) >= 1000000
            ORDER BY created_at DESC
            LIMIT 50
            """,
        )

        logger.info("Running Q4: JSONB Metadata Containment Search (Seq Scan vs GIN)...")
        q4_before = explain_query(
            conn,
            """
            SELECT id, amount_cents, category, created_at
            FROM transactions_unoptimized
            WHERE metadata @> '{"risk_flag": "high", "region": "latam"}'::jsonb
            LIMIT 100
            """,
        )
        q4_after = explain_query(
            conn,
            """
            SELECT id, amount_cents, category, created_at
            FROM transactions
            WHERE metadata @> '{"risk_flag": "high", "region": "latam"}'::jsonb
            LIMIT 100
            """,
        )

        logger.info("Running Q5: Monthly Summary (Raw vs Materialized View vs Redis Cache)...")
        q5_raw = explain_query(
            conn,
            """
            SELECT category, entry_type, COUNT(*), SUM(ABS(amount_cents))
            FROM ledger_entries_unoptimized
            WHERE created_at >= '2026-06-01 00:00:00+00' AND created_at < '2026-07-01 00:00:00+00'
            GROUP BY category, entry_type
            """,
        )
        q5_matview = explain_query(
            conn,
            """
            SELECT month_utc, category, entry_type, entry_count, total_volume_cents
            FROM mv_monthly_category_summary
            WHERE month_utc = '2026-06-01 00:00:00+00'
            """,
        )

        # Measure index & relation sizes
        size_rows = conn.execute(
            """
            SELECT
                (
                    SELECT pg_size_pretty(pg_total_relation_size('ledger_entries_unoptimized'))
                ) AS unopt_total,
                (SELECT pg_size_pretty(SUM(pg_total_relation_size(c.oid)))
                 FROM pg_inherits i
                 JOIN pg_class c ON c.oid = i.inhrelid
                 WHERE i.inhparent = 'ledger_entries'::regclass) AS part_total,
                (SELECT pg_size_pretty(SUM(pg_relation_size(idx.oid)))
                 FROM pg_inherits i
                 JOIN pg_index ix ON ix.indrelid = i.inhrelid
                 JOIN pg_class idx ON idx.oid = ix.indexrelid
                 WHERE i.inhparent = 'ledger_entries'::regclass
                   AND idx.relname LIKE '%idx_ledger_high_value_partial%') AS partial_idx_size,
                (SELECT pg_size_pretty(SUM(pg_relation_size(idx.oid)))
                 FROM pg_inherits i
                 JOIN pg_index ix ON ix.indrelid = i.inhrelid
                 JOIN pg_class idx ON idx.oid = ix.indexrelid
                 WHERE i.inhparent = 'ledger_entries'::regclass
                   AND idx.relname LIKE '%idx_ledger_account_created_id%') AS composite_idx_size
            """
        ).fetchone()
        assert size_rows is not None
        storage_stats = {
            "ledger_entries_unoptimized_total": size_rows[0],
            "ledger_entries_partitioned_total": size_rows[1],
            "partial_high_value_index_total": size_rows[2],
            "composite_btree_index_total": size_rows[3],
        }

    # Measure Redis cache-aside latency for Q5
    r_client = redis.Redis.from_url(r_url, decode_responses=True)
    try:
        cache_payload = json.dumps([{"category": "transfer", "entry_type": "CREDIT", "count": 100}])
        r_client.setex("bench:analytics:2026-06", 60, cache_payload)
        redis_times: list[float] = []
        for _ in range(10):
            t0 = time.perf_counter()
            json.loads(r_client.get("bench:analytics:2026-06") or "[]")
            redis_times.append((time.perf_counter() - t0) * 1000.0)
        redis_median_ms = round(statistics.median(redis_times), 3)
    finally:
        r_client.close()

    def _speedup(before_ms: float, after_ms: float) -> float:
        return round(before_ms / max(after_ms, 0.001), 1)

    results = {
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "dataset": {
            "ledger_entries": ledger_count,
            "transactions": tx_count,
            "accounts": accounts_count,
            "hot_account_entries": hot_account_entries,
            "deep_offset": deep_offset,
        },
        "storage_stats": storage_stats,
        "benchmarks": [
            {
                "id": "Q1",
                "name": "Deep Account Statement Pagination",
                "technique": (
                    "OFFSET on heap vs Keyset Cursor + Composite B-Tree "
                    "(account_id, created_at DESC, id DESC)"
                ),
                "before": q1_before,
                "after": q1_after,
                "speedup_x": _speedup(
                    q1_before["execution_time_ms"], q1_after["execution_time_ms"]
                ),
            },
            {
                "id": "Q2",
                "name": "Monthly Category Volume Rollup",
                "technique": (
                    "Full Seq Scan vs Monthly RANGE Partition Pruning + "
                    "Covering Index (Index Only Scan)"
                ),
                "before": q2_before,
                "after": q2_after,
                "speedup_x": _speedup(
                    q2_before["execution_time_ms"], q2_after["execution_time_ms"]
                ),
            },
            {
                "id": "Q3",
                "name": "High-Value Fraud Detection (>= $10,000)",
                "technique": "Full Seq Scan vs Partial Index (WHERE ABS(amount_cents) >= 1000000)",
                "before": q3_before,
                "after": q3_after,
                "speedup_x": _speedup(
                    q3_before["execution_time_ms"], q3_after["execution_time_ms"]
                ),
            },
            {
                "id": "Q4",
                "name": "JSONB Risk Metadata Search",
                "technique": "Full Seq Scan vs GIN Index (jsonb_path_ops)",
                "before": q4_before,
                "after": q4_after,
                "speedup_x": _speedup(
                    q4_before["execution_time_ms"], q4_after["execution_time_ms"]
                ),
            },
            {
                "id": "Q5",
                "name": "Monthly Analytics (Raw vs MatView vs Redis)",
                "technique": "Raw 1M Scan vs Materialized View vs Redis Cache-Aside",
                "before": q5_raw,
                "after": q5_matview,
                "redis_cache_ms": redis_median_ms,
                "speedup_x": _speedup(q5_raw["execution_time_ms"], q5_matview["execution_time_ms"]),
                "redis_speedup_x": _speedup(q5_raw["execution_time_ms"], redis_median_ms),
            },
        ],
    }

    RESULTS_JSON.parent.mkdir(parents=True, exist_ok=True)
    RESULTS_JSON.write_text(json.dumps(results, indent=2), encoding="utf-8")
    _write_benchmarks_markdown(results)
    _update_readme_benchmarks(results)
    logger.info("Saved benchmark results to %s and %s", RESULTS_JSON, BENCHMARKS_MD)
    return results


def _write_benchmarks_markdown(results: dict[str, Any]) -> None:
    ds = results["dataset"]
    st = results["storage_stats"]
    lines = [
        "# PostgreSQL 1M-Row Benchmark Report",
        "",
        f"Generated at: `{results['generated_at_utc']}`",
        "",
        "## Dataset & Storage Footprint",
        f"- **Ledger Entries**: `{ds['ledger_entries']:,}` rows (partitioned + baseline)",
        f"- **Transactions**: `{ds['transactions']:,}` rows",
        f"- **Accounts**: `{ds['accounts']:,}` rows",
        f"- **Partial High-Value Index (`>= $10,000`)**: `{st['partial_high_value_index_total']}` "
        f"vs Composite B-Tree Size: `{st['composite_btree_index_total']}`",
        "",
        "## Before vs. After Summary",
        "",
        "| Query | Scenario | Before (ms) | After (ms) | Speedup | Before Scan | After Scan |",
        "| :--- | :--- | ---: | ---: | ---: | :--- | :--- |",
    ]
    for b in results["benchmarks"]:
        b_nodes = ", ".join(b["before"]["node_types"])
        a_nodes = ", ".join(b["after"]["node_types"])
        extra = f" (Redis: {b['redis_cache_ms']} ms)" if "redis_cache_ms" in b else ""
        lines.append(
            f"| **{b['id']}** | {b['name']}{extra} | "
            f"{b['before']['execution_time_ms']:.3f} | "
            f"{b['after']['execution_time_ms']:.3f} | "
            f"**{b['speedup_x']}x** | `{b_nodes}` | `{a_nodes}` |"
        )

    lines.extend(["", "## EXPLAIN (ANALYZE, BUFFERS) Details", ""])
    for b in results["benchmarks"]:
        lines.extend(
            [
                f"### {b['id']}: {b['name']}",
                f"**Technique**: {b['technique']}",
                "",
                "**Before (Unoptimized):**",
                "```text",
                b["before"]["explain_text"],
                "```",
                "",
                "**After (Optimized):**",
                "```text",
                b["after"]["explain_text"],
                "```",
                "",
            ]
        )

    BENCHMARKS_MD.parent.mkdir(parents=True, exist_ok=True)
    BENCHMARKS_MD.write_text("\n".join(lines), encoding="utf-8")


def _update_readme_benchmarks(results: dict[str, Any]) -> None:
    if not README_MD.exists():
        return
    content = README_MD.read_text(encoding="utf-8")
    start_marker = "<!-- BENCHMARKS_START -->"
    end_marker = "<!-- BENCHMARKS_END -->"
    if start_marker not in content or end_marker not in content:
        return

    ds = results["dataset"]
    st = results["storage_stats"]
    block = [
        start_marker,
        (
            f"Measured on `{ds['ledger_entries']:,}` ledger entries "
            f"(`{ds['transactions']:,}` transactions, `{ds['accounts']:,}` accounts) "
            f"using PostgreSQL 16 `EXPLAIN (ANALYZE, BUFFERS)`:"
        ),
        "",
        "| Query | Scenario | Before (ms) | After (ms) | Speedup | Before Scan | After Scan |",
        "| :--- | :--- | ---: | ---: | ---: | :--- | :--- |",
    ]
    for b in results["benchmarks"]:
        b_nodes = ", ".join(b["before"]["node_types"])
        a_nodes = ", ".join(b["after"]["node_types"])
        extra = f" (Redis: {b['redis_cache_ms']} ms)" if "redis_cache_ms" in b else ""
        block.append(
            f"| **{b['id']}** | {b['name']}{extra} | "
            f"{b['before']['execution_time_ms']:.3f} | "
            f"{b['after']['execution_time_ms']:.3f} | "
            f"**{b['speedup_x']}x** | `{b_nodes}` | `{a_nodes}` |"
        )

    block.extend(
        [
            "",
            (
                f"- **Partial High-Value Index (`>= $10,000`)**: "
                f"`{st['partial_high_value_index_total']}` vs Composite B-Tree: "
                f"`{st['composite_btree_index_total']}`"
            ),
            (
                f"- **Unoptimized Heap vs Partitioned Total**: "
                f"`{st['ledger_entries_unoptimized_total']}` vs "
                f"`{st['ledger_entries_partitioned_total']}`"
            ),
            "- Full plans & buffer telemetry: [docs/BENCHMARKS.md](docs/BENCHMARKS.md)",
            end_marker,
        ]
    )

    before_part, rest = content.split(start_marker, 1)
    _, after_part = rest.split(end_marker, 1)
    updated = before_part + "\n".join(block) + after_part
    README_MD.write_text(updated, encoding="utf-8")


if __name__ == "__main__":
    run_all_benchmarks()
