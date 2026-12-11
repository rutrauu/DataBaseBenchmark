# PostgreSQL 1M-Row Benchmark Report

Generated at: `2026-12-11T01:29:41.591736+00:00`

## Dataset & Storage Footprint
- **Ledger Entries**: `1,000,000` rows (partitioned + baseline)
- **Transactions**: `500,000` rows
- **Accounts**: `5,000` rows
- **Partial High-Value Index (`>= $10,000`)**: `None` vs Composite B-Tree Size: `None`

## Before vs. After Summary

| Query | Scenario | Before (ms) | After (ms) | Speedup | Before Scan | After Scan |
| :--- | :--- | ---: | ---: | ---: | :--- | :--- |
| **Q1** | Deep Account Statement Pagination | 35.373 | 0.556 | **63.6x** | `Limit, Gather Merge, Sort, Seq Scan` | `Limit, Merge Append, Index Scan` |
| **Q2** | Monthly Category Volume Rollup | 45.574 | 20.769 | **2.2x** | `Aggregate, Gather Merge, Sort, Seq Scan` | `Aggregate, Seq Scan` |
| **Q3** | High-Value Fraud Detection (>= $10,000) | 35.620 | 0.521 | **68.4x** | `Limit, Gather Merge, Sort, Seq Scan` | `Limit, Merge Append, Index Scan` |
| **Q4** | JSONB Risk Metadata Search | 5.062 | 3.303 | **1.5x** | `Limit, Seq Scan` | `Limit, Bitmap Heap Scan, Bitmap Index Scan` |
| **Q5** | Monthly Analytics (Raw vs MatView vs Redis) (Redis: 0.139 ms) | 48.034 | 0.017 | **2825.5x** | `Aggregate, Gather Merge, Sort, Seq Scan` | `Seq Scan` |

## EXPLAIN (ANALYZE, BUFFERS) Details

### Q1: Deep Account Statement Pagination
**Technique**: OFFSET on heap vs Keyset Cursor + Composite B-Tree (account_id, created_at DESC, id DESC)

**Before (Unoptimized):**
```text
Limit  (cost=21595.80..21598.13 rows=20 width=70) (actual time=30.887..33.440 rows=20 loops=1)
  Buffers: shared hit=514 read=14088 written=96
  ->  Gather Merge  (cost=21012.43..22263.41 rows=10722 width=70) (actual time=30.084..33.299 rows=5020 loops=1)
        Workers Planned: 2
        Workers Launched: 2
        Buffers: shared hit=514 read=14088 written=96
        ->  Sort  (cost=20012.40..20025.80 rows=5361 width=70) (actual time=27.466..27.598 rows=2055 loops=3)
              Sort Key: created_at DESC, id DESC
              Sort Method: quicksort  Memory: 1004kB
              Buffers: shared hit=514 read=14088 written=96
              Worker 0:  Sort Method: quicksort  Memory: 560kB
              Worker 1:  Sort Method: quicksort  Memory: 543kB
              ->  Parallel Seq Scan on ledger_entries_unoptimized  (cost=0.00..19680.33 rows=5361 width=70) (actual time=0.041..25.498 rows=4322 loops=3)
                    Filter: (account_id = '9d162582-9f01-420e-94e7-9d58b1b65ac8'::uuid)
                    Rows Removed by Filter: 329011
                    Buffers: shared hit=384 read=14088 written=96
Planning Time: 0.049 ms
Execution Time: 33.563 ms
```

**After (Optimized):**
```text
Limit  (cost=7.22..65.36 rows=20 width=70) (actual time=0.256..0.268 rows=20 loops=1)
  Buffers: shared hit=89
  ->  Merge Append  (cost=7.22..23240.16 rows=7991 width=70) (actual time=0.256..0.266 rows=20 loops=1)
        Sort Key: ledger_entries.created_at DESC, ledger_entries.id DESC
        Buffers: shared hit=89
        ->  Index Scan using ledger_entries_2026_01_account_id_created_at_id_idx on ledger_entries_2026_01 ledger_entries_1  (cost=0.42..3158.78 rows=1118 width=70) (actual time=0.015..0.015 rows=1 loops=1)
              Index Cond: ((account_id = '9d162582-9f01-420e-94e7-9d58b1b65ac8'::uuid) AND (ROW(created_at, id) < ROW('2026-08-14 03:12:16+00'::timestamp with time zone, 'f2ceb65c-55a5-47ab-a31c-f7d10176fedf'::uuid)))
              Buffers: shared hit=4
        ->  Index Scan using ledger_entries_2026_02_account_id_created_at_id_idx on ledger_entries_2026_02 ledger_entries_2  (cost=0.42..2832.46 rows=1004 width=70) (actual time=0.014..0.014 rows=1 loops=1)
              Index Cond: ((account_id = '9d162582-9f01-420e-94e7-9d58b1b65ac8'::uuid) AND (ROW(created_at, id) < ROW('2026-08-14 03:12:16+00'::timestamp with time zone, 'f2ceb65c-55a5-47ab-a31c-f7d10176fedf'::uuid)))
              Buffers: shared hit=4
        ->  Index Scan using ledger_entries_2026_03_account_id_created_at_id_idx on ledger_entries_2026_03 ledger_entries_3  (cost=0.42..3130.64 rows=1111 width=70) (actual time=0.012..0.012 rows=1 loops=1)
              Index Cond: ((account_id = '9d162582-9f01-420e-94e7-9d58b1b65ac8'::uuid) AND (ROW(created_at, id) < ROW('2026-08-14 03:12:16+00'::timestamp with time zone, 'f2ceb65c-55a5-47ab-a31c-f7d10176fedf'::uuid)))
              Buffers: shared hit=4
        ->  Index Scan using ledger_entries_2026_04_account_id_created_at_id_idx on ledger_entries_2026_04 ledger_entries_4  (cost=0.42..3041.91 rows=1080 width=70) (actual time=0.013..0.013 rows=1 loops=1)
              Index Cond: ((account_id = '9d162582-9f01-420e-94e7-9d58b1b65ac8'::uuid) AND (ROW(created_at, id) < ROW('2026-08-14 03:12:16+00'::timestamp with time zone, 'f2ceb65c-55a5-47ab-a31c-f7d10176fedf'::uuid)))
              Buffers: shared hit=4
        ->  Index Scan using ledger_entries_2026_05_account_id_created_at_id_idx on ledger_entries_2026_05 ledger_entries_5  (cost=0.42..2920.50 rows=1006 width=70) (actual time=0.012..0.012 rows=1 loops=1)
              Index Cond: ((account_id = '9d162582-9f01-420e-94e7-9d58b1b65ac8'::uuid) AND (ROW(created_at, id) < ROW('2026-08-14 03:12:16+00'::timestamp with time zone, 'f2ceb65c-55a5-47ab-a31c-f7d10176fedf'::uuid)))
              Buffers: shared hit=4
        ->  Index Scan using ledger_entries_2026_06_account_id_created_at_id_idx on ledger_entries_2026_06 ledger_entries_6  (cost=0.42..3037.79 rows=1075 width=70) (actual time=0.010..0.010 rows=1 loops=1)
              Index Cond: ((account_id = '9d162582-9f01-420e-94e7-9d58b1b65ac8'::uuid) AND (ROW(created_at, id) < ROW('2026-08-14 03:12:16+00'::timestamp with time zone, 'f2ceb65c-55a5-47ab-a31c-f7d10176fedf'::uuid)))
              Buffers: shared hit=4
        ->  Index Scan using ledger_entries_2026_07_account_id_created_at_id_idx on ledger_entries_2026_07 ledger_entries_7  (cost=0.42..3146.64 rows=1113 width=70) (actual time=0.012..0.012 rows=1 loops=1)
              Index Cond: ((account_id = '9d162582-9f01-420e-94e7-9d58b1b65ac8'::uuid) AND (ROW(created_at, id) < ROW('2026-08-14 03:12:16+00'::timestamp with time zone, 'f2ceb65c-55a5-47ab-a31c-f7d10176fedf'::uuid)))
              Buffers: shared hit=4
        ->  Index Scan using ledger_entries_2026_08_account_id_created_at_id_idx on ledger_entries_2026_08 ledger_entries_8  (cost=0.42..1605.73 rows=467 width=70) (actual time=0.010..0.016 rows=20 loops=1)
              Index Cond: ((account_id = '9d162582-9f01-420e-94e7-9d58b1b65ac8'::uuid) AND (ROW(created_at, id) < ROW('2026-08-14 03:12:16+00'::timestamp with time zone, 'f2ceb65c-55a5-47ab-a31c-f7d10176fedf'::uuid)))
              Buffers: shared hit=23
        ->  Index Scan using ledger_entries_2026_09_account_id_created_at_id_idx on ledger_entries_2026_09 ledger_entries_9  (cost=0.42..8.44 rows=1 width=70) (actual time=0.009..0.009 rows=0 loops=1)
              Index Cond: ((account_id = '9d162582-9f01-420e-94e7-9d58b1b65ac8'::uuid) AND (ROW(created_at, id) < ROW('2026-08-14 03:12:16+00'::timestamp with time zone, 'f2ceb65c-55a5-47ab-a31c-f7d10176fedf'::uuid)))
              Buffers: shared hit=3
        ->  Index Scan using ledger_entries_2026_10_account_id_created_at_id_idx on ledger_entries_2026_10 ledger_entries_10  (cost=0.42..8.44 rows=1 width=70) (actual time=0.008..0.008 rows=0 loops=1)
              Index Cond: ((account_id = '9d162582-9f01-420e-94e7-9d58b1b65ac8'::uuid) AND (ROW(created_at, id) < ROW('2026-08-14 03:12:16+00'::timestamp with time zone, 'f2ceb65c-55a5-47ab-a31c-f7d10176fedf'::uuid)))
              Buffers: shared hit=3
        ->  Index Scan using ledger_entries_2026_11_account_id_created_at_id_idx on ledger_entries_2026_11 ledger_entries_11  (cost=0.42..8.44 rows=1 width=70) (actual time=0.008..0.008 rows=0 loops=1)
              Index Cond: ((account_id = '9d162582-9f01-420e-94e7-9d58b1b65ac8'::uuid) AND (ROW(created_at, id) < ROW('2026-08-14 03:12:16+00'::timestamp with time zone, 'f2ceb65c-55a5-47ab-a31c-f7d10176fedf'::uuid)))
              Buffers: shared hit=3
        ->  Index Scan using ledger_entries_2026_12_account_id_created_at_id_idx on ledger_entries_2026_12 ledger_entries_12  (cost=0.42..8.44 rows=1 width=70) (actual time=0.010..0.010 rows=0 loops=1)
              Index Cond: ((account_id = '9d162582-9f01-420e-94e7-9d58b1b65ac8'::uuid) AND (ROW(created_at, id) < ROW('2026-08-14 03:12:16+00'::timestamp with time zone, 'f2ceb65c-55a5-47ab-a31c-f7d10176fedf'::uuid)))
              Buffers: shared hit=3
        ->  Index Scan using ledger_entries_2027_01_account_id_created_at_id_idx on ledger_entries_2027_01 ledger_entries_13  (cost=0.12..8.14 rows=1 width=96) (actual time=0.010..0.010 rows=0 loops=1)
              Index Cond: ((account_id = '9d162582-9f01-420e-94e7-9d58b1b65ac8'::uuid) AND (ROW(created_at, id) < ROW('2026-08-14 03:12:16+00'::timestamp with time zone, 'f2ceb65c-55a5-47ab-a31c-f7d10176fedf'::uuid)))
              Buffers: shared hit=2
        ->  Index Scan using ledger_entries_2027_02_account_id_created_at_id_idx on ledger_entries_2027_02 ledger_entries_14  (cost=0.12..8.14 rows=1 width=96) (actual time=0.007..0.007 rows=0 loops=1)
              Index Cond: ((account_id = '9d162582-9f01-420e-94e7-9d58b1b65ac8'::uuid) AND (ROW(created_at, id) < ROW('2026-08-14 03:12:16+00'::timestamp with time zone, 'f2ceb65c-55a5-47ab-a31c-f7d10176fedf'::uuid)))
              Buffers: shared hit=2
        ->  Index Scan using ledger_entries_2027_03_account_id_created_at_id_idx on ledger_entries_2027_03 ledger_entries_15  (cost=0.12..8.14 rows=1 width=96) (actual time=0.008..0.008 rows=0 loops=1)
              Index Cond: ((account_id = '9d162582-9f01-420e-94e7-9d58b1b65ac8'::uuid) AND (ROW(created_at, id) < ROW('2026-08-14 03:12:16+00'::timestamp with time zone, 'f2ceb65c-55a5-47ab-a31c-f7d10176fedf'::uuid)))
              Buffers: shared hit=2
        ->  Index Scan using ledger_entries_2027_04_account_id_created_at_id_idx on ledger_entries_2027_04 ledger_entries_16  (cost=0.12..8.14 rows=1 width=96) (actual time=0.007..0.008 rows=0 loops=1)
              Index Cond: ((account_id = '9d162582-9f01-420e-94e7-9d58b1b65ac8'::uuid) AND (ROW(created_at, id) < ROW('2026-08-14 03:12:16+00'::timestamp with time zone, 'f2ceb65c-55a5-47ab-a31c-f7d10176fedf'::uuid)))
              Buffers: shared hit=2
        ->  Index Scan using ledger_entries_2027_05_account_id_created_at_id_idx on ledger_entries_2027_05 ledger_entries_17  (cost=0.12..8.14 rows=1 width=96) (actual time=0.009..0.009 rows=0 loops=1)
              Index Cond: ((account_id = '9d162582-9f01-420e-94e7-9d58b1b65ac8'::uuid) AND (ROW(created_at, id) < ROW('2026-08-14 03:12:16+00'::timestamp with time zone, 'f2ceb65c-55a5-47ab-a31c-f7d10176fedf'::uuid)))
              Buffers: shared hit=2
        ->  Index Scan using ledger_entries_2027_06_account_id_created_at_id_idx on ledger_entries_2027_06 ledger_entries_18  (cost=0.12..8.14 rows=1 width=96) (actual time=0.007..0.007 rows=0 loops=1)
              Index Cond: ((account_id = '9d162582-9f01-420e-94e7-9d58b1b65ac8'::uuid) AND (ROW(created_at, id) < ROW('2026-08-14 03:12:16+00'::timestamp with time zone, 'f2ceb65c-55a5-47ab-a31c-f7d10176fedf'::uuid)))
              Buffers: shared hit=2
        ->  Index Scan using ledger_entries_2027_07_account_id_created_at_id_idx on ledger_entries_2027_07 ledger_entries_19  (cost=0.12..8.14 rows=1 width=96) (actual time=0.007..0.007 rows=0 loops=1)
              Index Cond: ((account_id = '9d162582-9f01-420e-94e7-9d58b1b65ac8'::uuid) AND (ROW(created_at, id) < ROW('2026-08-14 03:12:16+00'::timestamp with time zone, 'f2ceb65c-55a5-47ab-a31c-f7d10176fedf'::uuid)))
              Buffers: shared hit=2
        ->  Index Scan using ledger_entries_2027_08_account_id_created_at_id_idx on ledger_entries_2027_08 ledger_entries_20  (cost=0.12..8.14 rows=1 width=96) (actual time=0.007..0.008 rows=0 loops=1)
              Index Cond: ((account_id = '9d162582-9f01-420e-94e7-9d58b1b65ac8'::uuid) AND (ROW(created_at, id) < ROW('2026-08-14 03:12:16+00'::timestamp with time zone, 'f2ceb65c-55a5-47ab-a31c-f7d10176fedf'::uuid)))
              Buffers: shared hit=2
        ->  Index Scan using ledger_entries_2027_09_account_id_created_at_id_idx on ledger_entries_2027_09 ledger_entries_21  (cost=0.12..8.14 rows=1 width=96) (actual time=0.008..0.008 rows=0 loops=1)
              Index Cond: ((account_id = '9d162582-9f01-420e-94e7-9d58b1b65ac8'::uuid) AND (ROW(created_at, id) < ROW('2026-08-14 03:12:16+00'::timestamp with time zone, 'f2ceb65c-55a5-47ab-a31c-f7d10176fedf'::uuid)))
              Buffers: shared hit=2
        ->  Index Scan using ledger_entries_2027_10_account_id_created_at_id_idx on ledger_entries_2027_10 ledger_entries_22  (cost=0.12..8.14 rows=1 width=96) (actual time=0.009..0.009 rows=0 loops=1)
              Index Cond: ((account_id = '9d162582-9f01-420e-94e7-9d58b1b65ac8'::uuid) AND (ROW(created_at, id) < ROW('2026-08-14 03:12:16+00'::timestamp with time zone, 'f2ceb65c-55a5-47ab-a31c-f7d10176fedf'::uuid)))
              Buffers: shared hit=2
        ->  Index Scan using ledger_entries_2027_11_account_id_created_at_id_idx on ledger_entries_2027_11 ledger_entries_23  (cost=0.12..8.14 rows=1 width=96) (actual time=0.010..0.010 rows=0 loops=1)
              Index Cond: ((account_id = '9d162582-9f01-420e-94e7-9d58b1b65ac8'::uuid) AND (ROW(created_at, id) < ROW('2026-08-14 03:12:16+00'::timestamp with time zone, 'f2ceb65c-55a5-47ab-a31c-f7d10176fedf'::uuid)))
              Buffers: shared hit=2
        ->  Index Scan using ledger_entries_2027_12_account_id_created_at_id_idx on ledger_entries_2027_12 ledger_entries_24  (cost=0.12..8.14 rows=1 width=96) (actual time=0.024..0.024 rows=0 loops=1)
              Index Cond: ((account_id = '9d162582-9f01-420e-94e7-9d58b1b65ac8'::uuid) AND (ROW(created_at, id) < ROW('2026-08-14 03:12:16+00'::timestamp with time zone, 'f2ceb65c-55a5-47ab-a31c-f7d10176fedf'::uuid)))
              Buffers: shared hit=2
        ->  Index Scan using ledger_entries_default_account_id_created_at_id_idx on ledger_entries_default ledger_entries_25  (cost=0.12..8.14 rows=1 width=96) (actual time=0.007..0.007 rows=0 loops=1)
              Index Cond: ((account_id = '9d162582-9f01-420e-94e7-9d58b1b65ac8'::uuid) AND (ROW(created_at, id) < ROW('2026-08-14 03:12:16+00'::timestamp with time zone, 'f2ceb65c-55a5-47ab-a31c-f7d10176fedf'::uuid)))
              Buffers: shared hit=2
Planning:
  Buffers: shared hit=140
Planning Time: 1.264 ms
Execution Time: 0.560 ms
```

### Q2: Monthly Category Volume Rollup
**Technique**: Full Seq Scan vs Monthly RANGE Partition Pruning + Covering Index (Index Only Scan)

**Before (Unoptimized):**
```text
Finalize GroupAggregate  (cost=22151.19..22154.44 rows=12 width=55) (actual time=43.429..45.699 rows=12 loops=1)
  Group Key: category, entry_type
  Buffers: shared hit=880 read=13608 written=96
  ->  Gather Merge  (cost=22151.19..22153.99 rows=24 width=55) (actual time=43.419..45.672 rows=36 loops=1)
        Workers Planned: 2
        Workers Launched: 2
        Buffers: shared hit=880 read=13608 written=96
        ->  Sort  (cost=21151.17..21151.20 rows=12 width=55) (actual time=40.405..40.406 rows=12 loops=3)
              Sort Key: category, entry_type
              Sort Method: quicksort  Memory: 25kB
              Buffers: shared hit=880 read=13608 written=96
              Worker 0:  Sort Method: quicksort  Memory: 25kB
              Worker 1:  Sort Method: quicksort  Memory: 25kB
              ->  Partial HashAggregate  (cost=21150.80..21150.95 rows=12 width=55) (actual time=40.358..40.361 rows=12 loops=3)
                    Group Key: category, entry_type
                    Batches: 1  Memory Usage: 24kB
                    Buffers: shared hit=864 read=13608 written=96
                    Worker 0:  Batches: 1  Memory Usage: 24kB
                    Worker 1:  Batches: 1  Memory Usage: 24kB
                    ->  Parallel Seq Scan on ledger_entries_unoptimized  (cost=0.00..20722.00 rows=34304 width=23) (actual time=0.035..33.739 rows=27566 loops=3)
                          Filter: ((created_at >= '2026-06-01 00:00:00+00'::timestamp with time zone) AND (created_at < '2026-07-01 00:00:00+00'::timestamp with time zone))
                          Rows Removed by Filter: 305767
                          Buffers: shared hit=864 read=13608 written=96
Planning:
  Buffers: shared hit=3
Planning Time: 0.088 ms
Execution Time: 45.761 ms
```

**After (Optimized):**
```text
HashAggregate  (cost=3474.20..3474.35 rows=12 width=55) (actual time=20.450..20.453 rows=12 loops=1)
  Group Key: ledger_entries.category, ledger_entries.entry_type
  Batches: 1  Memory Usage: 24kB
  Buffers: shared hit=1200
  ->  Seq Scan on ledger_entries_2026_06 ledger_entries  (cost=0.00..2440.47 rows=82698 width=23) (actual time=0.003..6.644 rows=82698 loops=1)
        Filter: ((created_at >= '2026-06-01 00:00:00+00'::timestamp with time zone) AND (created_at < '2026-07-01 00:00:00+00'::timestamp with time zone))
        Buffers: shared hit=1200
Planning:
  Buffers: shared hit=11
Planning Time: 0.186 ms
Execution Time: 20.471 ms
```

### Q3: High-Value Fraud Detection (>= $10,000)
**Technique**: Full Seq Scan vs Partial Index (WHERE ABS(amount_cents) >= 1000000)

**Before (Unoptimized):**
```text
Limit  (cost=26335.82..26341.65 rows=50 width=64) (actual time=33.832..36.972 rows=50 loops=1)
  Buffers: shared hit=1458 read=13128
  ->  Gather Merge  (cost=26335.82..58745.51 rows=277778 width=64) (actual time=33.830..36.967 rows=50 loops=1)
        Workers Planned: 2
        Workers Launched: 2
        Buffers: shared hit=1458 read=13128
        ->  Sort  (cost=25335.79..25683.02 rows=138889 width=64) (actual time=31.394..31.396 rows=38 loops=3)
              Sort Key: created_at DESC
              Sort Method: top-N heapsort  Memory: 36kB
              Buffers: shared hit=1458 read=13128
              Worker 0:  Sort Method: top-N heapsort  Memory: 37kB
              Worker 1:  Sort Method: top-N heapsort  Memory: 35kB
              ->  Parallel Seq Scan on ledger_entries_unoptimized  (cost=0.00..20722.00 rows=138889 width=64) (actual time=0.040..30.570 rows=3273 loops=3)
                    Filter: (abs(amount_cents) >= 1000000)
                    Rows Removed by Filter: 330060
                    Buffers: shared hit=1344 read=13128
Planning Time: 0.047 ms
Execution Time: 37.008 ms
```

**After (Optimized):**
```text
Limit  (cost=5.51..16.24 rows=50 width=64) (actual time=0.233..0.251 rows=50 loops=1)
  Buffers: shared hit=73
  ->  Merge Append  (cost=5.51..71601.88 rows=333345 width=64) (actual time=0.233..0.248 rows=50 loops=1)
        Sort Key: ledger_entries.created_at DESC
        Buffers: shared hit=73
        ->  Index Scan using ledger_entries_2026_01_created_at_amount_cents_idx on ledger_entries_2026_01 ledger_entries_1  (cost=0.28..5309.15 rows=28458 width=64) (actual time=0.011..0.011 rows=1 loops=1)
              Buffers: shared hit=3
        ->  Index Scan using ledger_entries_2026_02_created_at_amount_cents_idx on ledger_entries_2026_02 ledger_entries_2  (cost=0.28..4767.44 rows=25539 width=64) (actual time=0.010..0.010 rows=1 loops=1)
              Buffers: shared hit=3
        ->  Index Scan using ledger_entries_2026_03_created_at_amount_cents_idx on ledger_entries_2026_03 ledger_entries_3  (cost=0.28..5243.05 rows=28269 width=64) (actual time=0.009..0.009 rows=1 loops=1)
              Buffers: shared hit=3
        ->  Index Scan using ledger_entries_2026_04_created_at_amount_cents_idx on ledger_entries_2026_04 ledger_entries_4  (cost=0.28..5105.27 rows=27274 width=64) (actual time=0.009..0.009 rows=1 loops=1)
              Buffers: shared hit=3
        ->  Index Scan using ledger_entries_2026_05_created_at_amount_cents_idx on ledger_entries_2026_05 ledger_entries_5  (cost=0.28..5243.60 rows=28335 width=64) (actual time=0.009..0.009 rows=1 loops=1)
              Buffers: shared hit=3
        ->  Index Scan using ledger_entries_2026_06_created_at_amount_cents_idx on ledger_entries_2026_06 ledger_entries_6  (cost=0.28..5107.84 rows=27566 width=64) (actual time=0.009..0.009 rows=1 loops=1)
              Buffers: shared hit=3
        ->  Index Scan using ledger_entries_2026_07_created_at_amount_cents_idx on ledger_entries_2026_07 ledger_entries_7  (cost=0.28..5308.04 rows=28390 width=64) (actual time=0.009..0.009 rows=1 loops=1)
              Buffers: shared hit=3
        ->  Index Scan using ledger_entries_2026_08_created_at_amount_cents_idx on ledger_entries_2026_08 ledger_entries_8  (cost=0.28..5308.81 rows=28429 width=64) (actual time=0.031..0.031 rows=1 loops=1)
              Buffers: shared hit=3
        ->  Index Scan using ledger_entries_2026_09_created_at_amount_cents_idx on ledger_entries_2026_09 ledger_entries_9  (cost=0.28..5104.70 rows=27293 width=64) (actual time=0.011..0.011 rows=1 loops=1)
              Buffers: shared hit=3
        ->  Index Scan using ledger_entries_2026_10_created_at_amount_cents_idx on ledger_entries_2026_10 ledger_entries_10  (cost=0.28..5242.99 rows=28256 width=64) (actual time=0.009..0.009 rows=1 loops=1)
              Buffers: shared hit=3
        ->  Index Scan using ledger_entries_2026_11_created_at_amount_cents_idx on ledger_entries_2026_11 ledger_entries_11  (cost=0.28..5106.01 rows=27381 width=64) (actual time=0.008..0.008 rows=1 loops=1)
              Buffers: shared hit=3
        ->  Index Scan using ledger_entries_2026_12_created_at_amount_cents_idx on ledger_entries_2026_12 ledger_entries_12  (cost=0.28..5241.83 rows=28142 width=64) (actual time=0.009..0.019 rows=50 loops=1)
              Buffers: shared hit=27
        ->  Index Scan using ledger_entries_2027_01_created_at_amount_cents_idx on ledger_entries_2027_01 ledger_entries_13  (cost=0.12..8.14 rows=1 width=64) (actual time=0.007..0.007 rows=0 loops=1)
              Buffers: shared hit=1
        ->  Index Scan using ledger_entries_2027_02_created_at_amount_cents_idx on ledger_entries_2027_02 ledger_entries_14  (cost=0.12..8.14 rows=1 width=64) (actual time=0.007..0.007 rows=0 loops=1)
              Buffers: shared hit=1
        ->  Index Scan using ledger_entries_2027_03_created_at_amount_cents_idx on ledger_entries_2027_03 ledger_entries_15  (cost=0.12..8.14 rows=1 width=64) (actual time=0.008..0.008 rows=0 loops=1)
              Buffers: shared hit=1
        ->  Index Scan using ledger_entries_2027_04_created_at_amount_cents_idx on ledger_entries_2027_04 ledger_entries_16  (cost=0.12..8.14 rows=1 width=64) (actual time=0.007..0.007 rows=0 loops=1)
              Buffers: shared hit=1
        ->  Index Scan using ledger_entries_2027_05_created_at_amount_cents_idx on ledger_entries_2027_05 ledger_entries_17  (cost=0.12..8.14 rows=1 width=64) (actual time=0.007..0.007 rows=0 loops=1)
              Buffers: shared hit=1
        ->  Index Scan using ledger_entries_2027_06_created_at_amount_cents_idx on ledger_entries_2027_06 ledger_entries_18  (cost=0.12..8.14 rows=1 width=64) (actual time=0.010..0.010 rows=0 loops=1)
              Buffers: shared hit=1
        ->  Index Scan using ledger_entries_2027_07_created_at_amount_cents_idx on ledger_entries_2027_07 ledger_entries_19  (cost=0.12..8.14 rows=1 width=64) (actual time=0.007..0.007 rows=0 loops=1)
              Buffers: shared hit=1
        ->  Index Scan using ledger_entries_2027_08_created_at_amount_cents_idx on ledger_entries_2027_08 ledger_entries_20  (cost=0.12..8.14 rows=1 width=64) (actual time=0.007..0.007 rows=0 loops=1)
              Buffers: shared hit=1
        ->  Index Scan using ledger_entries_2027_09_created_at_amount_cents_idx on ledger_entries_2027_09 ledger_entries_21  (cost=0.12..8.14 rows=1 width=64) (actual time=0.007..0.007 rows=0 loops=1)
              Buffers: shared hit=1
        ->  Index Scan using ledger_entries_2027_10_created_at_amount_cents_idx on ledger_entries_2027_10 ledger_entries_22  (cost=0.12..8.14 rows=1 width=64) (actual time=0.007..0.007 rows=0 loops=1)
              Buffers: shared hit=1
        ->  Index Scan using ledger_entries_2027_11_created_at_amount_cents_idx on ledger_entries_2027_11 ledger_entries_23  (cost=0.12..8.14 rows=1 width=64) (actual time=0.007..0.007 rows=0 loops=1)
              Buffers: shared hit=1
        ->  Index Scan using ledger_entries_2027_12_created_at_amount_cents_idx on ledger_entries_2027_12 ledger_entries_24  (cost=0.12..8.14 rows=1 width=64) (actual time=0.009..0.009 rows=0 loops=1)
              Buffers: shared hit=1
        ->  Index Scan using ledger_entries_default_created_at_amount_cents_idx on ledger_entries_default ledger_entries_25  (cost=0.12..8.14 rows=1 width=64) (actual time=0.007..0.007 rows=0 loops=1)
              Buffers: shared hit=1
Planning:
  Buffers: shared hit=52
Planning Time: 0.637 ms
Execution Time: 0.491 ms
```

### Q4: JSONB Risk Metadata Search
**Technique**: Full Seq Scan vs GIN Index (jsonb_path_ops)

**Before (Unoptimized):**
```text
Limit  (cost=0.00..874.63 rows=100 width=41) (actual time=0.009..6.808 rows=100 loops=1)
  Buffers: shared hit=3 read=575 written=25
  ->  Seq Scan on transactions_unoptimized  (cost=0.00..17930.00 rows=2050 width=41) (actual time=0.009..6.796 rows=100 loops=1)
        Filter: (metadata @> '{"region": "latam", "risk_flag": "high"}'::jsonb)
        Rows Removed by Filter: 24747
        Buffers: shared hit=3 read=575 written=25
Planning Time: 0.029 ms
Execution Time: 6.822 ms
```

**After (Optimized):**
```text
Limit  (cost=210.90..487.39 rows=100 width=41) (actual time=2.363..2.419 rows=100 loops=1)
  Buffers: shared hit=136
  ->  Bitmap Heap Scan on transactions  (cost=210.90..4543.58 rows=1567 width=41) (actual time=2.362..2.413 rows=100 loops=1)
        Recheck Cond: (metadata @> '{"region": "latam", "risk_flag": "high"}'::jsonb)
        Heap Blocks: exact=92
        Buffers: shared hit=136
        ->  Bitmap Index Scan on idx_transactions_metadata_gin  (cost=0.00..210.50 rows=1567 width=0) (actual time=2.217..2.217 rows=1869 loops=1)
              Index Cond: (metadata @> '{"region": "latam", "risk_flag": "high"}'::jsonb)
              Buffers: shared hit=44
Planning:
  Buffers: shared hit=1
Planning Time: 0.037 ms
Execution Time: 2.479 ms
```

### Q5: Monthly Analytics (Raw vs MatView vs Redis)
**Technique**: Raw 1M Scan vs Materialized View vs Redis Cache-Aside

**Before (Unoptimized):**
```text
Finalize GroupAggregate  (cost=22151.19..22154.44 rows=12 width=55) (actual time=43.139..46.171 rows=12 loops=1)
  Group Key: category, entry_type
  Buffers: shared hit=1840 read=12648 written=81
  ->  Gather Merge  (cost=22151.19..22153.99 rows=24 width=55) (actual time=43.116..46.137 rows=36 loops=1)
        Workers Planned: 2
        Workers Launched: 2
        Buffers: shared hit=1840 read=12648 written=81
        ->  Sort  (cost=21151.17..21151.20 rows=12 width=55) (actual time=39.886..39.887 rows=12 loops=3)
              Sort Key: category, entry_type
              Sort Method: quicksort  Memory: 25kB
              Buffers: shared hit=1840 read=12648 written=81
              Worker 0:  Sort Method: quicksort  Memory: 25kB
              Worker 1:  Sort Method: quicksort  Memory: 25kB
              ->  Partial HashAggregate  (cost=21150.80..21150.95 rows=12 width=55) (actual time=39.830..39.833 rows=12 loops=3)
                    Group Key: category, entry_type
                    Batches: 1  Memory Usage: 24kB
                    Buffers: shared hit=1824 read=12648 written=81
                    Worker 0:  Batches: 1  Memory Usage: 24kB
                    Worker 1:  Batches: 1  Memory Usage: 24kB
                    ->  Parallel Seq Scan on ledger_entries_unoptimized  (cost=0.00..20722.00 rows=34304 width=23) (actual time=0.029..33.354 rows=27566 loops=3)
                          Filter: ((created_at >= '2026-06-01 00:00:00+00'::timestamp with time zone) AND (created_at < '2026-07-01 00:00:00+00'::timestamp with time zone))
                          Rows Removed by Filter: 305767
                          Buffers: shared hit=1824 read=12648 written=81
Planning:
  Buffers: shared hit=3
Planning Time: 0.095 ms
Execution Time: 46.235 ms
```

**After (Optimized):**
```text
Seq Scan on mv_monthly_category_summary  (cost=0.00..3.80 rows=12 width=40) (actual time=0.005..0.008 rows=12 loops=1)
  Filter: (month_utc = '2026-06-01 00:00:00'::timestamp without time zone)
  Rows Removed by Filter: 132
  Buffers: shared hit=2
Planning Time: 0.026 ms
Execution Time: 0.012 ms
```
