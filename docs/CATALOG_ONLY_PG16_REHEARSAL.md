# Catalog-only PostgreSQL 16 rehearsal

This runbook upgrades a restored production backup in an isolated PostgreSQL
16 database. It never replaces the production database with `jobradar_local`.

## Fixed boundaries

- Golden catalog source: `127.0.0.1:55441/jobradar_local`.
- Rehearsal target: loopback PostgreSQL 16 with a database name beginning
  `jobradar_rehearsal_`.
- Port 5432 is forbidden.
- `15432/jobradar` is unconditionally rejected by the rehearsal planner.
- Production-preserved tables are never part of catalog copy operations.
- `user_job_matches` is rebuilt only for identities verified in the restored
  production `users` table. Local match rows are never copied.

The formal table partition is
[`deploy/catalog-sync-manifest-v1.json`](../deploy/catalog-sync-manifest-v1.json):

- `PRODUCTION_PRESERVE`: 40 tables.
- `LOCAL_CATALOG_SYNC`: 46 tables.
- `REBUILD_AFTER_IMPORT`: 17 tables.
- `MERGE_REQUIRED`: 8 tables with explicit strategies.

The complete `source_sheet*` FK ring is production-preserved. The catalog FK
cycle is handled by loading `employer_entities` with
`parent_employer_id` and `enterprise_nature_evidence_id` deferred, loading
`company_field_evidence`, and then validating the deferred references.

## R0: read-only source and manifest

```bash
python3 scripts/catalog_pg_sync.py --manifest-only
python3 scripts/catalog_pg_sync.py --source-only \
  --source-url postgresql://faymeg@127.0.0.1:55441/jobradar_local
```

Both commands must report `database_write_count=0`. The source audit requires
111 base tables, migration `0026`, 29,580 employers, 48,447 Hybrid public jobs,
32 unresolved enterprise-nature employers, and 29,361 public companies.

## R1-R3: restore and migrate

1. Obtain a PostgreSQL custom-format production backup and its SHA-256 and TOC.
2. Restore it to a newly created `jobradar_rehearsal_*` PostgreSQL 16 database.
3. Record production-preserved table counts and deterministic hashes.
4. Apply repository migrations v0022-v0026 to the rehearsal database.
5. Confirm the restored users and user-domain hashes are unchanged.

Do not install source sync timers and do not point compose services at the
rehearsal database during restore or migration.

## R4: catalog dry-run

```bash
python3 scripts/catalog_pg_sync.py \
  --source-url postgresql://faymeg@127.0.0.1:55441/jobradar_local \
  --target-url postgresql://faymeg@127.0.0.1:55442/jobradar_rehearsal_catalog \
  --output .runtime/reports/catalog-pg16-rehearsal/dry-run.json
```

The target must be PostgreSQL 16, contain all 111 migrated tables, and have
migration max `0026`. The plan reports per-table before/after count and hash,
insert/update/delete counts, FK insert/delete order, protected-reference
blockers, merge strategies, rebuild strategies, and a deterministic plan SHA.
No temporary or permanent target table is created by dry-run.

## R5-R9: later write rehearsal

The write executor remains disabled until R4 succeeds against a restored
production backup. Its enabling commit must retain these gates:

1. Serializable transaction and advisory lock.
2. The exact R4 manifest and plan SHA.
3. Psycopg streaming `COPY` into transaction-local staging tables.
4. Primary-key merge/delete operations only; no full-database truncate.
5. No `session_replication_role`, trigger disabling, or FK bypass.
6. Deferred employer FK and parent relationship validation before commit.
7. Independent `MERGE_REQUIRED` strategies and derived-table rebuilds.
8. Production-user match recomputation without importing local user IDs.
9. Complete G1-G8 acceptance, identical-manifest NO_OP, and injected-failure
   rollback proof.

Production remains frozen until the authenticated browser release matrix and
the complete PG16 rehearsal both pass.
