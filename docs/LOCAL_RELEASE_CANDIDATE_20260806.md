# JobRadar Local Release Candidate 2026-08-06

Status: `LOCAL_RELEASE_CANDIDATE_VALIDATED_CHECKPOINT_PUSHED_PENDING_MANUAL_PRODUCTION_DEPLOYMENT`

## Release identity

- Branch: `codex/full-refresh-20260730`
- Release code checkpoint: `453a05ddcfa5575cc2e40d2f7c3edd1a1e0148d7`
- Expected remote state after the release-preparation documentation push: ahead/behind `0/0`
- Production deployment: not executed

## Validated data baseline

- Employer entities: 29,580
- Public companies: 29,391
- Hybrid public jobs: 48,447
- Explicit enterprise-nature public jobs: 18,352
- Pending enterprise-nature public jobs: 30,095
- Recruiting organizations: 29
- Confirmed subject assignments: 51
- OPPO public jobs: 41 unique `public_job_id` values
- Jiangxi Copper public jobs: 10
- South Finance strict public jobs: 7
- `POSSIBLE_MATCH_UNRESOLVED`: 12 groups, not merged

Public subject serialization scanned all 48,447 jobs and 29,391 companies.
Public leaked records and serializer errors were both zero. Company catalog,
search, detail, summary, and pagination count mismatches were zero.

## Validation results

- Python compileall: exit 0
- Public-subject unit and PostgreSQL acceptance: exit 0
- Hybrid child-title, company-count, organization, and duplicate checks: exit 0
- Frontend targeted tests: 51/51, exit 0
- Frontend full unit tests: 179/179 across 22 files, exit 0
- Frontend typecheck: exit 0
- Frontend production build: exit 0
- `tests/test_accept.py`: 133 checks, exit 0, final failures 0
- Chromium desktop/mobile and WebKit desktop/mobile: all passed
- Browser HTTP 500, console error, and page error counts: 0
- PostgreSQL errors after the final observation boundary: 0

Performance evidence:

- Jobs hot/cold p95: 1.502 s / 1.487 s
- Companies hot/cold p95: 1.126 s / 1.195 s
- Slowest validated normal-network detail route: 2.363 s
- Fast 3G FCP: 420 ms
- Fast 3G real content: 3.589 s

## Migration state

- PostgreSQL migration `v0026_company_organization_nature` is applied.
- This release adds no migration after `v0026`.
- Do not edit raw subject names to implement this release. Internal identifier
  protection is a public projection/serialization contract; raw evidence and
  lineage must remain intact.

## Pre-deployment backup

Run these commands in the production operator environment. Do not paste
credentials into command history or reports; supply `DATABASE_URL` through the
approved secret manager.

```bash
backup_file="backups/jobradar-before-20260806-$(date +%Y%m%d-%H%M%S).dump"
pg_dump --format=custom --no-owner --no-privileges --file "$backup_file" "$DATABASE_URL"
pg_restore --list "$backup_file" >/dev/null
shasum -a 256 "$backup_file"
```

Record the backup path, checksum, database server identity, migration ledger,
and restore-list success before changing application processes. Verify that
the backup is stored outside the release directory and is readable by the
authorized restore operator.

## Build and runtime contract

Build the frontend from `frontend/` with the locked dependency graph:

```bash
pnpm install --frozen-lockfile
pnpm typecheck
pnpm test
pnpm build
```

Publish the generated `app/static/next/` directory as one atomic asset set.
Do not edit generated files by hand and do not mix old HTML with new hashed
chunks. The validated root bundle is `index-DQeBliz8.js` (165,111 bytes).

Required backend environment variable names include:

- `DATABASE_BACKEND`, `DATABASE_URL`
- `SESSION_SECRET`, `SIGN_SECRET`, `CSRF_SECRET`, `SYNC_SECRET`
- `JOBRADAR_DATA_DIR`, `JOBRADAR_BIND`, `JOBRADAR_PORT`
- `JOBRADAR_DOMAIN`, `JOBRADAR_ENVIRONMENT`, `SECURE_COOKIE`
- `JOBRADAR_ENABLE_JOBS_NEXT`, `ENABLE_HYBRID_JOB_READ`
- `DB_POOL_MIN_SIZE`, `DB_POOL_MAX_SIZE`, `DB_CONNECT_TIMEOUT`
- `DB_STATEMENT_TIMEOUT`, `CATALOG_AGGREGATE_CACHE_TTL_SECONDS`

Values belong in the production secret/configuration system and must not be
committed or copied into deployment reports.

## Production smoke test

After a manual deployment, verify all of the following before declaring it
healthy:

1. Login, HttpOnly session, CSRF, logout, and user isolation work normally.
2. Job list and detail show stable unique job cards and correct child-opening titles.
3. Company list, search, detail, summary, and pagination use the same `public_job_count`.
4. OPPO shows 41 unique jobs in list/search/detail/summary.
5. Jiangxi Copper shows 10 jobs; the rejected opening remains hidden.
6. The two China Mobile organizations show `岗位数据整理中`, not a false zero.
7. Multiple known raw option-ID records expose no internal identifier in public subject fields.
8. Legitimate short brands such as OPPO, 3M, IBM, AMD, SAP, and SHEIN remain visible.
9. Applications, favorites, watched companies, and recommendations retain correct identity links.
10. Static index and every referenced hashed asset return 200 with no mixed bundle versions.
11. HTTP 500, uncaught backend exceptions, browser console/page errors, and new PostgreSQL ERROR/FATAL/PANIC entries remain zero.

## Rollback

Rollback immediately if any P0 contract regresses, including public subject ID
leakage, child-title collapse, company count mismatch, duplicate public job
identity, user-isolation/authentication failure, repeated query cancellation,
HTTP 500, or a mixed/404 production asset set.

Application rollback point:
`453a05ddcfa5575cc2e40d2f7c3edd1a1e0148d7` is the release candidate itself;
use the previously deployed immutable application revision as the rollback
target if this candidate fails production smoke. Because no new migration is
introduced after already-applied `v0026`, application rollback does not require
a schema downgrade. If production data is unexpectedly changed or damaged,
stop writes and restore only from the verified pre-deployment dump under the
normal incident procedure.

Production deployment remains a manual operator action and has not been run as
part of this local release closeout.
