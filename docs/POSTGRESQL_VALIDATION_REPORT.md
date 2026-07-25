# PostgreSQL Local Validation Report

Validated 2026-07-26. No production server or production database was contacted.

## Environment

- Source: consistent backup of `data/job-radar-beta.sqlite3`, 321,843,200 bytes.
- PostgreSQL: native 18.4 bound to `127.0.0.1:55433` because Docker was not installed locally.
- Supported deployment target: PostgreSQL 16.4 via `deploy/docker-compose.postgres-dev.yml`; no PostgreSQL 18-only feature is used.
- Driver: Psycopg 3.2.9 with psycopg-pool 3.2.6.

## Business-count parity

| Metric | SQLite | PostgreSQL |
|---|---:|---:|
| Production jobs | 15,397 | 15,397 |
| Split jobs | 16,662 | 16,662 |
| Source records | 17,099 | 17,099 |
| Visible jobs | 16,901 | 16,901 |
| Active visible jobs | 16,891 | 16,891 |
| Employer entities | 9,771 | 9,771 |
| Canonical jobs | 1,861 | 1,861 |
| Canonical overlays | 265 | 265 |
| Legacy passthrough | 16,636 | 16,636 |
| Possible matches | 229 | 229 |
| Unknown eligibility | 1,366 | 1,366 |
| Core-field incomplete jobs | 520 | 520 |
| Source records pending enrichment | 15,669 | 15,669 |
| Active source coverage | 100% | 100% |

The first PostgreSQL run exposed a 752-row visible-count drift in the approximate SQL position classifier. Migration `0005` now implements the Python rules exactly; all 15,397 titles passed row-by-row parity and the application counts match.

## Median read performance

Three local warm/cold mixed iterations; milliseconds:

| Read path | SQLite | PostgreSQL | Observation |
|---|---:|---:|---|
| Job list first page | 1,327.2 | 1,925.6 | PostgreSQL 1.45x slower; classifier/CTE dominated |
| Filtered job list | 1,345.4 | 1,932.4 | PostgreSQL 1.44x slower |
| Job detail | 1.54 | 1.18 | PostgreSQL faster |
| Company list | 742.0 | 1,027.1 | PostgreSQL 1.38x slower |
| Company detail | 1,713.2 | 592.5 | PostgreSQL 2.89x faster |
| Recommendation read | 0.71 | 0.77 | Both sub-millisecond median |
| Source management | 54.6 | 53.6 | Comparable |
| 1,000-key source lookup | 2.28 | 4.75 | PostgreSQL 2.08x slower locally |
| Canonical association | 8.45 | 1.54 | PostgreSQL 5.49x faster |

Primary-key detail, source-record lookup and canonical association all used indexes. The simple last-change ordering probe used a full jobs scan and sort in both engines. No speculative index was added: the slower list paths are dominated by the full Hybrid opportunity CTE and exact classification functions, so a later materialized/indexed opportunity read model should be benchmarked separately rather than adding an unrelated single-column index.

## API and concurrency results

- Full migrated snapshot HTTP: PASS for registration, login/session, 16,901-job ordinary list, search, detail, companies, Hybrid Read, ordinary permission denial, superadmin sources, notification preferences and recommendations.
- Two-client PostgreSQL sync: PASS, 17 upload requests, 12 committed batches, 3 duplicates, 8 source inserts, 2 source updates, 2 skips, 7 canonical creates, 1 canonical link, 1 possible match and 1 conflict.
- Concurrent same-source claim: one winner.
- Concurrent nonce: one accepted.
- Failed batch: complete rollback.
- Manual verified field: retained.
- Ordinary-user visibility without restart: confirmed.
- PostgreSQL transaction mode: `read committed`, with unique constraints, atomic UPSERT, source-scoped advisory transaction locks and connection-pool rollback-on-return.

## Final regression results

- Python compilation: PASS (`PYTHONPYCACHEPREFIX=/private/tmp/jobradar-compile-pycache python3 -m compileall -q app tests scripts`).
- SQLite full acceptance: PASS (`python3 tests/test_accept.py`).
- SQLite local-sync visibility and two-client sync: PASS.
- PostgreSQL schema/integration, full-snapshot HTTP and two-client sync: PASS.
- Data fusion, graduate eligibility, source migration/orchestration, security, authorization, opportunity read, recommendations, notifications, resumes and permissions: PASS.
- Frontend TypeScript: PASS; Vitest: 56/56; production build: PASS.
- Docker Compose was statically reviewed but not executed because Docker is not installed on this Mac. Native PostgreSQL 18.4 supplied the executable database validation; migrations use only PostgreSQL 16-compatible features.

## Blocking regression

`python3 tests/test_reconcile_real.py` does not pass against the current
multi-client ingestion implementation. Its first live-baseline pass succeeds,
but direct reprocessing of the same local snapshot reports 2 new jobs, 14
changed jobs, and 11 additional active occurrences; the following synthetic
new job is therefore still behind the stable-snapshot push gate. The formal
upload idempotency path, `test_accept.py`, SQLite/PostgreSQL two-client tests,
and full-snapshot API tests all pass. This narrower mismatch is at the boundary
between the legacy reconcile fixture and current three-layer canonical/source
deduplication semantics. It must be resolved before declaring that every
backend regression passes; the migration work does not guess or change those
business rules.

Full commands and machine-readable results are in `POSTGRESQL_LOCAL_DEVELOPMENT.md`, `POSTGRESQL_DATA_MIGRATION.md`, `reports/sqlite_snapshot_validation.json`, `reports/postgresql_snapshot_validation.json` and `reports/postgresql_migration_full.json`.
