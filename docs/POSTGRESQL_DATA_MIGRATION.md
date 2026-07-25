# SQLite to PostgreSQL Data Migration

This procedure is local/offline until a separate production cutover is approved. It never permits a local client to connect to PostgreSQL; `client_sync` continues to use the signed HTTPS API and the Python backend remains the only database writer.

## 1. Create a consistent source snapshot

Do not copy the live SQLite main file with `cp`. Use SQLite's online backup API:

```bash
python3 scripts/create_sqlite_snapshot.py \
  --source "$SQLITE_DATABASE_PATH" \
  --output "/secure/offline/jobradar-snapshot-$(date +%Y%m%d%H%M%S).sqlite3"
```

The output must be access-controlled and must not be committed. The tool opens the source read-only, uses the SQLite backup API, runs `quick_check` and `foreign_key_check`, then atomically publishes the verified snapshot.

The migration command refuses a source with a non-empty `-wal` or `-shm` sidecar. A filename without `snapshot`, `backup`, or `copy` is also refused unless `--source-snapshot-confirmed` is supplied after an independent write-freeze check.

## 2. Initialize and inspect PostgreSQL

```bash
export DATABASE_BACKEND=postgresql
export DATABASE_URL='postgresql://jobradar:REDACTED@127.0.0.1:55432/jobradar_dev'
python3 scripts/manage_postgres_migrations.py status
python3 scripts/manage_postgres_migrations.py apply
python3 scripts/manage_postgres_migrations.py status
```

All migrations must be `APPLIED`. A `CHECKSUM_MISMATCH` is a hard stop. Never edit an applied migration.

## 3. Dry-run

```bash
python3 scripts/migrate_sqlite_to_postgres.py \
  --source /secure/offline/jobradar-snapshot-YYYYMMDDHHMMSS.sqlite3 \
  --target-env DATABASE_URL \
  --dry-run \
  --batch-size 1000 \
  --report-prefix reports/postgresql_migration_dry_run
```

Dry-run validates the SQLite file, source foreign keys, source/target tables, columns, strict type conversion, dependency order, target emptiness and migration status. It does not copy rows or create an import run.

## 4. Execute or migrate selected tables

```bash
python3 scripts/migrate_sqlite_to_postgres.py \
  --source /secure/offline/jobradar-snapshot-YYYYMMDDHHMMSS.sqlite3 \
  --target-env DATABASE_URL \
  --execute \
  --batch-size 1000 \
  --report-prefix reports/postgresql_migration_full
```

For a bounded rehearsal:

```bash
python3 scripts/migrate_sqlite_to_postgres.py \
  --source /secure/offline/jobradar-snapshot-YYYYMMDDHHMMSS.sqlite3 \
  --target-env DATABASE_URL \
  --execute \
  --table users,invites,jobs \
  --batch-size 500
```

Selected-table migration still obeys foreign-key order among selected tables. The operator is responsible for including required parents.

## Atomicity and safe rerun

- Each table is copied in one PostgreSQL transaction; a failed table leaves zero imported rows from that attempt.
- `sqlite_import_runs` keys a run by the complete snapshot SHA-256.
- `sqlite_import_tables(import_id, table_name)` records table completion atomically with copied rows.
- Re-running the same snapshot skips completed tables after comparing source, ledger and target counts.
- A target containing business data without the matching snapshot fingerprint is refused. The tool never merges into or overwrites an unrelated target.
- Original primary keys, NULL/empty-string distinctions, timestamps, audit states and relationships are inserted as supplied.
- Identity sequences are reset after copy.
- Reports contain counts and hashed primary-key range markers, never row payloads, passwords, cookies or complete database credentials.

## Final validation

The tool checks every declared PostgreSQL foreign key for orphans and critical business uniqueness for source records, receipts, source uploads, revisions and canonical links. It then runs JobRadar's real Hybrid Read/catalog statistics.

```bash
DATABASE_BACKEND=sqlite \
SQLITE_DATABASE_PATH=/secure/offline/jobradar-snapshot-YYYYMMDDHHMMSS.sqlite3 \
python3 scripts/validate_database_backend.py \
  --output reports/sqlite_snapshot_validation.json --iterations 3

DATABASE_BACKEND=postgresql DATABASE_URL="$DATABASE_URL" \
python3 scripts/validate_database_backend.py \
  --output reports/postgresql_snapshot_validation.json --iterations 3
```

The JSON `counts` objects must be identical before cutover. The 2026-07-26 local rehearsal migrated 78 source tables from a 321,843,200-byte snapshot. All table counts matched, foreign-key orphans were 0, business duplicate groups were 0, and an immediate rerun skipped every completed table without adding rows.

## Known schema-drift behavior

The rehearsed SQLite snapshot predates additive multi-client tables and stable source-record key columns. PostgreSQL creates those current tables/columns empty or NULL through versioned schema migrations; it does not invent historical rows. New sync uploads populate them through the unchanged server API.

