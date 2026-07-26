# Follow-up: precompute the opportunity-CTE position classifiers

Status: OPEN (raised while dropping migration v0008 from the PG cutover branch)
Owner: TBD
Priority: performance (not correctness) — the public job list is slow, not wrong.

## Why v0008 was dropped

`fix/pg-decimal-and-openings-index` originally shipped PG migration
`v0008_opportunity_cte_indexes` plus a mirrored `schema.sql` index:

```sql
CREATE INDEX idx_openings_parent_review ON job_openings (parent_job_id, review_status);
```

The migration file itself flagged this as a CANDIDATE requiring
`EXPLAIN (ANALYZE, BUFFERS)` confirmation on staging PostgreSQL before being
relied on. That confirmation was run and it **failed to justify the index**.

### Staging evidence (jobradar_staging, 307M baseline + prod user/audit overlay)

Query under test: non-hybrid opportunity `COUNT(*)` over `_opportunity_cte`
(the `store.get_job_catalog_stats` / job-list hot path).

| Scenario | Access on job_openings | Execution Time |
|---|---|---|
| Indexes enabled | `Index Scan using idx_openings_parent` (the pre-existing single-column index) | **1908 ms** |
| Index scans disabled | `Seq Scan` / `Parallel Seq Scan` | **2895 ms** |

Key findings:

1. The planner chose the **pre-existing** `idx_openings_parent (parent_job_id)`
   index for the correlated `NOT EXISTS` branch. The new composite
   `idx_openings_parent_review (parent_job_id, review_status)` was **never
   selected** — zero adoption.
2. The ~987 ms delta between the two runs is entirely attributable to the
   *existing* single-column index, not to v0008.
3. Even with indexes on, the query still costs ~1.9 s. The dominant cost is the
   per-row PL/pgSQL classifier evaluation inside the CTE, exactly as the v0008
   migration file predicted.

Conclusion: v0008 added a redundant, unused index. It was harmless
(`CREATE INDEX IF NOT EXISTS`) but **name/intent did not match reality**, so it
was removed from the branch rather than shipped as a "performance fix".

## Real bottleneck

`_opportunity_cte` (`app/store.py`) evaluates these row functions per candidate
row, in both the `base_opportunities` branches and downstream `CASE` columns:

- `is_single_position(jobs.position)`
- `is_explicit_multi_position_scope(jobs.position)`

On PostgreSQL these are PL/pgSQL functions (installed by migration v0005). They
run once per row and cannot be satisfied by any index on `job_openings`.

## Proposed fix (separate change)

Precompute the classifier results instead of computing them at query time:

1. Add persisted columns on `jobs`, e.g. `is_single_position_cached SMALLINT`
   and `is_multi_scope_cached SMALLINT` (or a single `position_class` enum).
2. Populate them on write (in the ingest/reconcile path where `position` is
   set) and backfill existing rows once via a numbered migration.
3. Rewrite `_opportunity_cte` to read the cached columns; add a plain index on
   the cached column(s) if the planner then benefits.
4. Re-run `scripts/validate_database_backend.py` on staging and compare
   `EXPLAIN (ANALYZE, BUFFERS)` before/after to prove the win.
5. Keep SQLite/PG parity: the cache must be produced identically on both
   backends (the Python `opening_normalization` helpers already back both the
   SQLite UDFs and the PG PL/pgSQL functions, so derive from those).

## Acceptance for the follow-up

- Opportunity `COUNT(*)` hot path execution time materially reduced on staging.
- `validate_database_backend.py` counts remain byte-identical across SQLite and
  PostgreSQL (currently: 35/35 count fields match, visibleRows=16901).
- No behavioural change to the public job list contents.
