# JobRadar SQLite to PostgreSQL Migration Audit

Audit date: 2026-07-26 (Asia/Shanghai)

Scope: local repository and the local `data/job-radar-beta.sqlite3` snapshot only. No production host, production database, or external service was accessed.

## Executive summary

JobRadar is not blocked by SQLite today, and the approximately 1,000-job production visibility incident must not be attributed to the database engine. The local snapshot reads cleanly and contains the expected core data: 15,397 legacy jobs, 16,662 split openings, 17,099 current source records, 9,771 employer entities, and 1,861 fusion canonical jobs. Visibility differences must continue to be investigated through the selected database file, container mount, feature flags, and Hybrid Read path.

The PostgreSQL change is feasible without an ORM rewrite, but it is not a connection-string-only change. The current persistence boundary is `store.conn()`, while SQL execution and transaction ownership are distributed across business modules. A compatibility connection/cursor boundary can contain driver, row, placeholder, and pooling differences. Schema creation, SQLite-specific upserts, custom SQL functions, aggregation, JSON extraction, and transaction locking require explicit PostgreSQL implementations.

The audited SQLite snapshot passed `PRAGMA integrity_check` and returned no rows from `PRAGMA foreign_key_check`.

## Current database inventory

| Item | Audited value | Source |
| --- | ---: | --- |
| Schema marker | 13 | `system_meta.schema_version` |
| Tables | 79 | `sqlite_master`, excluding views/indexes |
| Indexes | 167 | `sqlite_master` |
| Views | 2 | `canonical_jobs`, `employer_source_registry` |
| Legacy jobs | 15,397 | `jobs` |
| Split openings | 16,662 | `job_openings` |
| Current source records | 17,099 | `job_source_records` |
| Employer entities | 9,771 | `employer_entities` |
| Fusion canonical jobs | 1,861 | `fusion_canonical_jobs` |
| Possible-match rows in local snapshot | 343 | `job_match_confidence` |

The local snapshot was last modified on 2026-07-25. Its counts may differ from a later production snapshot. Migration tests must report the snapshot timestamp rather than changing data to match a stated baseline.

## Direct sqlite3 usage

Production modules importing `sqlite3` directly:

- `app/store.py`: primary application database connection and almost all persistence operations.
- `app/backup.py`: SQLite online backup and verification.
- `app/source_migration_cli.py`: SQLite-only rehearsal/backup utility.

Tests and acceptance/report tools with direct SQLite access include:

- `tests/test_accept.py`
- `tests/test_browser_e2e.py`
- `tests/test_local_sync_visibility_e2e.py`
- `tests/test_reconcile_real.py`
- `tests/test_security_regression.py`
- `tests/test_sources_merge.py`
- `tests/gen_p0_acceptance_report.py`

These direct test readers are valid for SQLite-specific regression tests. PostgreSQL tests must use the common database boundary or a PostgreSQL fixture instead of pretending a PostgreSQL database is a file.

## Connection creation and consumers

The main connection factory is `app/store.py:conn()`. It currently:

- opens `sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)`;
- configures `sqlite3.Row`;
- registers `is_single_position`, `is_explicit_multi_position_scope`, and `company_key` as Python-backed SQLite SQL functions;
- enables foreign keys;
- sets a 15-second busy timeout;
- uses `synchronous=NORMAL`.

`store.conn()` is consumed directly by `store.py` and by the following application modules:

- `hybrid_jobs.py`
- `tasks.py`
- `source_migration.py`
- `data_fusion.py`
- `graduate_data.py`
- `graduate_inventory.py`
- `graduate_eligibility.py`
- `scoring.py`
- `notifications.py`
- `source_registry.py`
- `source_authorization.py`
- `job_translation.py`
- `reputation.py`
- `curated_details.py`
- `job_enrichment.py`
- `server.py`
- `job_radar.py`
- migration and provisioning commands

Most callers expect DB-API-like `execute`, `executemany`, `fetchone`, `fetchall`, `commit`, `rollback`, and `close`. Many rows are accessed both by integer index and mapping key. The adapter must preserve both forms or those call sites must be changed deliberately.

## Transactions and locking

Transaction ownership is distributed. `store.py`, `tasks.py`, `source_migration.py`, notifications, data-fusion code, migrations, and enrichment helpers call `commit()` or `rollback()` directly.

Explicit `BEGIN IMMEDIATE` occurs in `store.py` and `tasks.py`, including:

- invitation redemption and other contention-sensitive user writes;
- sync nonce/idempotency reservation;
- upload receipt/source package reservation;
- source-record UPSERT and batch commit;
- task claiming/source-level sync serialization.

For SQLite, `BEGIN IMMEDIATE`, WAL, unique constraints, and the busy timeout implement the single-writer safety model. PostgreSQL must map these paths to normal transactions plus unique constraints, row locks, and source-scoped advisory locks where required. It must not serialize all writes or issue `BEGIN IMMEDIATE`.

## Schema and migration initialization

Schema sources:

- `app/schema.sql`: 79-table SQLite schema, indexes, and two compatibility views.
- `app/store.py:init_db()`: WAL setup, `executescript`, compatibility `ALTER TABLE ADD COLUMN` operations, index creation, data backfills, and schema metadata writes.
- `app/migrations/20260725_graduate_employment_phase1.py` and rollback.
- `app/migrations/20260725_data_fusion_phase1.py` and rollback.

There is no migration framework or ordered schema-version ledger beyond `system_meta.schema_version=13`. Startup currently executes additive schema SQL and catches broad exceptions for old SQLite databases. PostgreSQL needs a separate, numbered migration directory and a `schema_migrations` ledger. PostgreSQL startup must apply only known safe migrations and must never run SQLite compatibility `ALTER TABLE` loops or rebuild/drop schema objects.

## Configuration and database paths

Current configuration is SQLite-only:

- `JOBRADAR_DATA_DIR`, default `/app/data`.
- `app/config.py:DB_PATH`, always `<DATA_DIR>/job-radar-beta.sqlite3`.
- tests commonly replace `store.DB_PATH` with a temporary file and call `store.init_db()`.
- Docker bind-mounts `../data` to `/app/data`.
- backups and upload artifacts are under the same data root but separate subdirectories.

There is no `DATABASE_BACKEND`, `DATABASE_URL`, pool-size, connection-timeout, or statement-timeout setting. PostgreSQL configuration failure must fail closed and must not fall back to or create SQLite.

## SQLite-specific SQL and API dependencies

### PRAGMA and catalog

- `PRAGMA foreign_keys`, `busy_timeout`, `synchronous`, and `journal_mode=WAL` in `store.py`.
- `PRAGMA integrity_check` in `source_migration_cli.py`.
- `sqlite_master` table existence checks in `store.init_db()`.

These remain SQLite backend operations. PostgreSQL health and catalog checks require PostgreSQL-native implementations.

### Transactions

- `BEGIN IMMEDIATE` is used in `store.py` and `tasks.py`.
- PostgreSQL must use normal transaction begin and scoped locking; direct textual emulation is invalid.

### Conflict syntax

- `INSERT OR IGNORE` occurs in `store.py`, `data_fusion.py`, `graduate_data.py`, and `source_migration.py`.
- `INSERT OR REPLACE` occurs in `store.py`, `job_enrichment.py`, `job_translation.py`, `curated_details.py`, `source_migration.py`, and a rollback script.
- Standard `ON CONFLICT ... DO UPDATE` is already used extensively and is largely portable, subject to PostgreSQL constraint and type checks.

`OR REPLACE` cannot be emulated as delete-then-insert because that can break foreign keys and audit identity. Each statement requires an explicit conflict target and update list.

### Identity and inserted rows

Seven tables in `schema.sql` use `INTEGER PRIMARY KEY AUTOINCREMENT`: `opening_review_logs`, `job_diff_log`, `audit_logs`, `company_source_sync_runs`, `company_migration_events`, `sync_runs`, and `rate_limits`. PostgreSQL will use `BIGINT GENERATED BY DEFAULT AS IDENTITY` so migrated primary keys can be preserved, followed by sequence reset.

No production `lastrowid` dependency was found. Three backfill counters rely on SQLite `SELECT changes()` and must use cursor row counts or `RETURNING` on PostgreSQL.

### Aggregation, JSON, and row identity

- `GROUP_CONCAT(DISTINCT ...)` appears in company catalog/source reporting queries and maps to PostgreSQL `string_agg(DISTINCT expression, ',')`.
- `json_extract(raw_payload, '$.company')` appears in the fusion dashboard. PostgreSQL migration keeps these existing JSON values losslessly; query compatibility must use a backend JSON extraction helper or PostgreSQL JSON operator.
- one recommendation query uses `ORDER BY ... rowid`; PostgreSQL must use the stable `message_id` tie-breaker because `rowid` does not exist.

### Custom SQL functions

`company_key`, `is_single_position`, and `is_explicit_multi_position_scope` are used by read paths, Hybrid Read metrics, source migration, and data fusion. PostgreSQL cannot call the process-local Python SQLite functions. The PostgreSQL migration needs compatible immutable SQL functions or business queries need to use persisted normalized fields. Initial compatibility will install database functions whose outputs are verified against Python fixtures.

### Parameters

Application SQL uses DB-API `?` placeholders pervasively. Psycopg uses `%s`. A blind string replacement is prohibited because `?` can appear in quoted literals, comments, and operators. The adapter requires a stateful SQL compiler that rewrites placeholders only in SQL code tokens and leaves literals/comments/quoted identifiers unchanged. Dynamic identifiers remain allow-listed and are never passed through parameter values.

### Types and booleans

The SQLite schema stores booleans as `INTEGER` and application code often compares them to `0`/`1`, sums them, and emits integer API fields. To preserve APIs and avoid a large business rewrite, first-stage PostgreSQL mapping keeps these integer flag columns as `SMALLINT` with `CHECK (value IN (0,1))` where existing data permits. This is deliberate compatibility, not PostgreSQL `BOOLEAN` leakage into API payloads.

Timestamps are currently ISO-8601 text, frequently with a `+08:00` offset but not uniformly guaranteed. First migration preserves them as text to avoid silently changing ordering or invalid legacy values. A later typed-timestamp migration requires a separate data-quality audit. JSON is also stored as text and must remain byte/logically lossless in phase one; selected fields can become JSONB only after malformed-value checks and API compatibility tests.

SQLite's permissive typing is a material migration risk. The migration dry-run must validate integer/real fields before PostgreSQL insert and report table/key/value class without printing sensitive values.

### Case and NULL behavior

No `COLLATE NOCASE` dependency was found in application schema/queries. Current `LIKE` behavior is SQLite ASCII-case-insensitive by default; PostgreSQL `LIKE` is case-sensitive. User-facing search must explicitly use `ILIKE` on PostgreSQL or a backend-neutral case-folded expression. Unique constraints containing nullable columns require audit because PostgreSQL and SQLite both permit multiple NULL values by default; expression indexes such as `COALESCE(tenant_key,'')` must be preserved explicitly.

## Row and exception behavior

Business code commonly performs both `row[0]` and `row['column']`, and frequently calls `dict(row)`. The unified row wrapper must support sequence access, mapping access, keys, iteration compatible with `dict(row)`, and stable column names.

Production code catches `sqlite3.IntegrityError` in three locations and `sqlite3.OperationalError` during SQLite initialization. Those catches must use backend-neutral exception aliases. SQLite-only backup/rehearsal tools may keep direct sqlite exceptions.

## Test initialization

SQLite tests set `JOBRADAR_DATA_DIR` before importing application modules or assign a temporary path to `store.DB_PATH`, then call `store.init_db()`. This contract must remain intact for SQLite regression tests.

PostgreSQL integration tests need an explicit `TEST_POSTGRES_DATABASE_URL`. When absent they must report a clear skip. When present, tests must create an isolated database/schema, apply numbered PostgreSQL migrations, and clean only that isolated test target.

## Risk classification and implementation decisions

Adapter-contained work:

- backend selection and validated configuration;
- pool lifecycle and connection checkout/return;
- mapping row normalization;
- safe `?` placeholder compilation;
- backend-neutral exceptions;
- transaction begin/commit/rollback and savepoints;
- SQLite WAL/busy-timeout versus PostgreSQL timeout setup;
- health checks and masked connection diagnostics.

Explicit SQL or migration work:

- PostgreSQL schema and version ledger;
- `INSERT OR REPLACE` conflict targets;
- `GROUP_CONCAT`, JSON extraction, `rowid`, and search case behavior;
- custom SQL functions;
- identity columns and sequence reset;
- source-scoped advisory locking;
- catalog/schema initialization;
- migration type validation and foreign-key order.

SQLite-only work that remains intentionally separate:

- online SQLite backup and integrity checking;
- source snapshot creation;
- SQLite WAL configuration;
- existing SQLite rollback and rehearsal commands.

## Stage 1 conclusion

Audit complete. No data corruption or foreign-key violation was found in the local snapshot. The safe path is a DB-API-compatible adapter plus explicit PostgreSQL migrations and targeted SQL changes, not an ORM rewrite and not a global SQL string replacement.
