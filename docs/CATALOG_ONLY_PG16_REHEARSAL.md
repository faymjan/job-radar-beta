# Catalog-only PostgreSQL 16 rehearsal

This runbook upgrades a restored production backup in an isolated PostgreSQL
16 database. It never replaces the production database with `jobradar_local`.
The golden source and production host are not network peers: catalog data is
transported through a validated offline bundle, never by exposing or tunneling
the golden PostgreSQL loopback listener.

## Fixed boundaries

- Golden catalog source: `127.0.0.1:55441/jobradar_local`.
- Rehearsal target: loopback PostgreSQL 16 with a database name beginning
  `jobradar_rehearsal_`.
- Port 5432 is forbidden.
- `15432/jobradar` is unconditionally rejected by the rehearsal planner.
- Production-preserved tables are never part of catalog copy operations.
- `user_job_matches` is rebuilt only for identities verified in the restored
  production `users` table. Local match rows are never copied.
- Bundle directories, archives, and reports stay under `.runtime` and are not
  committed.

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

## T1-T2: offline bundle export and validation

Export from the fixed golden source using a read-only transaction:

```bash
python3 scripts/catalog_offline_bundle.py export \
  --source-url postgresql://faymeg@127.0.0.1:55441/jobradar_local \
  --bundle-dir .runtime/catalog-offline-bundle/catalog-bundle-v3 \
  --output .runtime/catalog-offline-bundle/export.json

python3 scripts/catalog_offline_bundle.py validate \
  --bundle-dir .runtime/catalog-offline-bundle/catalog-bundle-v3 \
  --output .runtime/catalog-offline-bundle/validate.json
```

The bundle contains exactly the 46 `LOCAL_CATALOG_SYNC` tables. It must not
contain Preserve, Merge, Rebuild, `user_job_matches`, or other user-domain
tables. Each table entry records ordered columns, PostgreSQL types, primary
key, row count, canonical row hash, transport row hash, and CSV file hash.
The validator rejects missing, duplicate, prohibited, or unknown files, any
manifest semantic-hash drift, row-count drift, and a one-byte data change.

Bundle format 3 uses canonical row contract `postgresql-typed-v3`. The
canonicalizer dispatches only from the recorded PostgreSQL UDT inventory and
rejects an unknown type before inspecting its value, including an unknown type
in an empty or all-NULL table. There is no generic Python `str()` fallback.
`float4` and `float8` use their IEEE-754 binary32/binary64 bits, with signed
zero preserved and NaN/infinities normalized. `numeric` preserves Decimal
sign, digits, exponent, and scale. `timestamp` is a naive microsecond value;
`timestamptz` is normalized to UTC microseconds. `json` preserves parsed object
order while `jsonb` sorts object keys structurally. Boolean, date/time, bytea,
integer, and text values have explicit type-specific encodings. Both export
and typed target planning bind the ordered column/UDT inventory into the
bundle identity.

Primary-key row order is also part of the v3 contract. Collatable PostgreSQL
textual key columns use explicit `COLLATE "C"`; approved non-text scalar keys
use their declared PostgreSQL B-tree order. Canonical primary-key bytes are
only used for identity and duplicate detection, never for Python object
ordering. Unknown or unapproved primary-key UDTs fail closed. This makes the
row hash independent of database, column, and session collation. Format 2
bundles are intentionally rejected.

The required root files are `catalog-bundle-manifest.json`,
`checksums.sha256`, `export-summary.json`, and `tables/<table>.csv`. COPY CSV
uses UTF-8, no header, primary-key order, and the unambiguous PostgreSQL `\N`
NULL marker. A repeated export of the same golden state must have the same
catalog and bundle semantic hashes.

## R1-R3: restore and migrate

1. Obtain a PostgreSQL custom-format production backup and its SHA-256 and TOC.
2. Restore it to a newly created `jobradar_rehearsal_*` PostgreSQL 16 database.
3. Record production-preserved table counts and deterministic hashes.
4. Apply repository migrations v0022-v0026 to the rehearsal database.
5. Confirm the restored users and user-domain hashes are unchanged.

Do not install source sync timers and do not point compose services at the
rehearsal database during restore or migration.

## R4: bundle catalog dry-run

```bash
python3 scripts/catalog_offline_bundle.py plan \
  --bundle-dir .runtime/catalog-offline-bundle/catalog-bundle-v3 \
  --target-url postgresql://faymeg@127.0.0.1:55442/jobradar_rehearsal_catalog \
  --output .runtime/reports/catalog-pg16-rehearsal/dry-run.json
```

The target must be PostgreSQL 16, contain all 111 migrated tables, and have
migration max `0026`. The plan reports per-table before/after count and hash,
insert/update/delete counts, FK insert/delete order, protected-reference
blockers, merge strategies, rebuild strategies, and a deterministic plan SHA.
No temporary or permanent target table is created by dry-run.

## R5-R6: isolated write rehearsal

After R4 succeeds against a restored production backup, apply the already
validated bundle only to the same isolated target and require its exact plan
SHA:

```bash
python3 scripts/catalog_offline_bundle.py apply \
  --bundle-dir .runtime/catalog-offline-bundle/catalog-bundle-v3 \
  --target-url postgresql://faymeg@127.0.0.1:55442/jobradar_rehearsal_catalog \
  --expected-plan-sha256 <R4_PLAN_SHA> \
  --output .runtime/reports/catalog-pg16-rehearsal/apply.json
```

The executor retains these gates:

1. Serializable transaction and advisory lock.
2. The exact R4 manifest and plan SHA.
3. Psycopg streaming CSV `COPY` into transaction-local staging tables.
4. Primary-key merge/delete operations only; no full-database truncate.
5. No `session_replication_role`, trigger disabling, or FK bypass.
6. Deferred employer FK and parent relationship validation before commit.
7. `PRODUCTION_PRESERVE` count/hash equality before and after apply.
8. Exact post-apply catalog count/hash equality with the R4 source snapshot.
9. Identical-manifest NO_OP and injected-failure rollback proof.
10. Equality of the previously proven live-source final catalog hash and the
    bundle-source final catalog hash.

`MERGE_REQUIRED` and `REBUILD_AFTER_IMPORT` remain separate R7 operations.
They must not be inferred or copied by the catalog executor. In particular,
local `user_job_matches` rows are never read by apply mode.

## R7: explicit merge and rebuild strategies

For bundle mode, run `catalog_offline_bundle.py merge-plan` followed by
`merge-apply` with the exact current plan SHA. No Merge table data is present
in the bundle. `schema_migrations` is target-authoritative and is produced only
by the target migration runner; a known target-only runner migration is allowed,
but a shared-version checksum mismatch or an unknown ledger entry blocks.
Historical import ledgers remain target-preserved. `system_meta` is
production-preserved except for the manifest's explicit catalog replacement
allowlist; unknown keys fail closed.

Run `scripts/catalog_pg_rebuild.py` and
`scripts/rebuild_rehearsal_user_matches.py` only against the isolated PG16
target and with their current dry-run plan SHA. Each R7 builder declares its
inputs, bounded target-only outputs, clear semantics, and dependencies in the
manifest. The rebuild guard compares Preserve, Catalog, and Merge hashes before
and after each operation. `user_job_matches` selects verified production users
and profiles, disables external AI calls, and never reads or copies golden-source
match rows. Unknown user IDs must remain zero.

## R8-R9: acceptance and rollback

`scripts/audit_pg16_catalog_rehearsal.py` runs the fixed read-only catalog,
company, Pending, user, FK, lineage, and duplicate-group gates. After the
identical-manifest NO_OP proof, drop and recreate only the named 55442 rehearsal
database and restore the same verified R1 archive with
`pg_restore --exit-on-error`. The rollback proof must end at migration `0021`,
six production users, 9,771 employers, and 15,397 jobs. A partial R7 result must
never be reported as a complete R0-R9 pass.

Production remains frozen until the authenticated browser release matrix and
the complete PG16 rehearsal both pass.

## T5: deterministic archive transport

After validation and R3-R9 rehearsal, create the transport archive without
changing bundle contents:

```bash
python3 scripts/catalog_offline_bundle.py pack \
  --bundle-dir .runtime/catalog-offline-bundle/catalog-bundle-v3 \
  --archive .runtime/catalog-offline-bundle/catalog-bundle-v3.tar.gz \
  --output .runtime/catalog-offline-bundle/pack.json
```

Packing normalizes file order, owner, group, mode, and timestamps. Record the
archive byte size and SHA-256 before any separate encryption or manual upload.
On the production host, verify the encrypted transport as required, verify the
decrypted archive SHA-256, extract into a controlled temporary directory, and
run the offline validator again before any authorized data window. Never upload
credentials with the bundle and never make port 55441 remotely reachable.

The repository rehearsal importer intentionally and permanently rejects port
5432, `15432/jobradar`, non-loopback targets, and database names without the
`jobradar_rehearsal_` prefix. The separate bundle-only production entry point is
`scripts/catalog_production_upgrade.py`; it has distinct production and
self-test target allowlists and requires a short-lived preflight authorization
artifact. Its reviewed commands are documented in
`docs/PRODUCTION_DEPLOYMENT_CHECKLIST.md`. Never weaken the rehearsal guard or
add an `--allow-production` bypass to the rehearsal tools.
