# PostgreSQL Local Validation Report

Validated 2026-07-26. No production server or production database was contacted.

> **口径声明（2026-07-27 修订）**：本报告为**本地校验**，全程未连接生产库。文中以 `data/job-radar-beta.sqlite3` 备份为源的口径已**过时**——生产现已正式运行 **PostgreSQL 黄金库 + 代码 3b0a54b**。本报告的 **SQLite 数字仅作「本地量级复现和代码路径证据」**，不得引用为当前生产 PostgreSQL 的最终 P50/P95 或索引（index）结论；PostgreSQL 列同样来自本地 18.4 实例而非生产黄金库实测。生产 PG 的真实延迟 / 索引结论须以生产黄金库实测为准。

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
| Legacy visible jobs | 16,901 | 16,901 |
| Hybrid visible jobs | 16,656 | 16,656 |
| Active Hybrid visible jobs | 16,646 | 16,646 |
| Employer entities | 9,771 | 9,771 |
| Canonical jobs | 1,861 | 1,861 |
| Hybrid canonical display rows | 467 | 467 |
| Hybrid legacy passthrough rows | 16,189 | 16,189 |
| Confirmed duplicate reduction | 245 | 245 |
| Possible matches | 229 | 229 |
| Unknown eligibility in Hybrid rows | 1,203 | 1,203 |
| Information pending in Hybrid rows | 15,093 | 15,093 |
| Status unknown in Hybrid rows | 2,943 | 2,943 |
| Source records pending enrichment | 15,669 | 15,669 |
| Active source coverage | 100% | 100% |

The first PostgreSQL run exposed a 752-row visible-count drift in the approximate SQL position classifier. Migration `0005` now implements the Python rules exactly; all 15,397 titles passed row-by-row parity and the application counts match.

## Median read performance

Three local warm/cold mixed iterations; milliseconds:

> 注：下表 **SQLite 列仅作本地量级复现 / 代码路径证据**，非生产实测；不可据以得出生产 PostgreSQL 的最终 P50/P95 或索引结论。PostgreSQL 列来自本地 18.4 实例，亦非生产黄金库实测。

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

- Full migrated snapshot HTTP: PASS for registration, login/session, 16,656-job Hybrid ordinary list, search, detail, 9,771-company default list, page 30 jobs, page 76 companies, zero-job company detail, ordinary permission denial, superadmin sources, notification preferences and recommendations.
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

## Reconcile regression resolved

`python3 tests/test_reconcile_real.py` now passes against the multi-client
ingestion implementation. The initial real snapshot reports 2,589 alignment
inserts and no changes. Reprocessing the identical snapshot a second and third
time reports zero inserts, zero business changes and zero new occurrences.
After the stable runs, one explicit new job reports `new=1` and `push_new=1`.

The fix preserves every source-local identity in
`source_record_current_identities`, resolves the final canonical identity
before writing occurrences, protects confirmed exact/high match evidence, and
prevents one source's similar sibling rows from being force-merged through a
same-batch signal. PostgreSQL migrations `0006` and `0007` are additive and applied; the
published `0001` checksum remains
`77200a63834c9dfa9316655c34ae4568c29ad4df48e0ee6d10835ddae00b4015`.

Migration `0007` changes only the PostgreSQL `company_key()` implementation so
Unicode lowercase and punctuation normalization match the persisted
Python/SQLite identifier rule. Before this migration the PostgreSQL snapshot
mapped five fewer companies even though table counts were identical. The
migration uses an ICU collation; PostgreSQL 16 deployment validation must
confirm ICU support before cutover.

Normalized row-level evidence is recorded in
`reports/reconcile_idempotency_evidence.*` (before) and
`reports/reconcile_idempotency_after_fix.*` (after). SQLite and PostgreSQL
focused reconcile suites each pass 29 assertions, including concurrent clients,
explicit reopening, transaction rollback, `POSSIBLE_MATCH` separation and
`VERIFIED_MANUAL` protection.

Full commands and machine-readable results are in `POSTGRESQL_LOCAL_DEVELOPMENT.md`, `POSTGRESQL_DATA_MIGRATION.md`, `reports/sqlite_snapshot_validation.json`, `reports/postgresql_snapshot_validation.json` and `reports/postgresql_migration_full.json`.
