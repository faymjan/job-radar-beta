# P0/P1 Complete Test Results

Date: 2026-07-27. All tests were local. No production endpoint or database was accessed.

## Passed

- Python compile with `PYTHONPYCACHEPREFIX=/private/tmp/... python3 -m compileall -q app tests scripts`.
- Full SQLite script regression: all tests passed except the first run of source authorization, which was rerun with the bundled Python dependency and passed.
- `tests/test_accept.py`, including 13,681 real local jobs, security, pagination, sync, and no duplicate second import.
- `tests/test_reconcile_idempotency.py`: 29 assertions passed.
- `tests/test_reconcile_real.py`: three equivalent snapshots produced new=0, changed=0, and occurrence delta=0 on runs 2 and 3; the expected baseline alignment and explicit reopening checks passed.
- Data fusion, graduate eligibility, sync security, dual-client, Hybrid Read, visibility, permissions, notifications, resumes, and migration-tool tests.
- `tests/test_source_authorization.py` with bundled Python: passed.
- `tests/test_postgresql_integration.py` against `jobradar_p0p1_test`: passed; schema migrations=9, source duplicates=0, concurrent claims=1, foreign-key orphans=0, rollback=true.
- `tests/test_postgresql_snapshot_api.py` against the local 9,771/16,656 clone: passed; visible jobs=16,656, canonical companies=9,771, transition catalog companies=9,621, ordinary permission denied for admin-only data.
- Migration status on the quality clone: 0001-0007, 0009, 0010 all `APPLIED`, no checksum mismatch.
- Frontend `pnpm typecheck`: passed.
- Frontend `pnpm test`: 12 files, 64 tests passed.
- Frontend `pnpm build`: passed; generated `app/static/next/` assets updated by the build.

## Skips / Environment Notes

- `tests/test_browser_e2e.py` skipped because the system Python lacked the optional Playwright package. The frontend browser-oriented unit suite passed. A final in-app browser run against the local PostgreSQL quality clone verified ordinary-user companies/jobs page 1 to page 2, URL state, browser back/forward, distinct first records, preserved totals, and visible/clickable pagers at 390x844. A standalone Playwright run remains a deployment-environment follow-up.
- The PostgreSQL server used for tests was a local instance bound to `127.0.0.1:55441`; it is not production.

## Final Browser Evidence

- Ordinary-user companies: `9,621`, with 40 distinct records on page 1 and page 2; sampled pages exposed no technical-name entities.
- Ordinary-user jobs: `16,656`, with 40 distinct records on page 1 and page 2.
- The earlier `9,771` browser observation was reproduced only under a superadmin test account, where canonical-scope access is intentional. Repeating the check with a newly created ordinary test account returned the expected public transition catalog.
- Desktop and 390x844 layouts both completed pagination and history navigation without an overlay blocking the pager.

## Data Quality Counts

On the pristine local SQLite copy and the PostgreSQL quality clone:

| Metric | Count |
| --- | ---: |
| Canonical entities | 9,771 |
| Name-ready | 9,633 |
| Location-ready | 0 |
| Strict `PUBLIC_READY` | 0 |
| Transition-public entities | 9,621 |
| Invalid placeholders | 138 |
| Identity conflicts | 12 |
| `$` natural-name repairs | 22 |
| `$UUID` pending/invalid | 26 |

The strict location-backed gate is intentionally disabled (`ENFORCE_COMPANY_PUBLIC_QUALITY=0`) because no verified headquarters/registered-office evidence exists in the audited snapshot. Enabling it would correctly produce zero public companies, so deployment must use transition mode until enrichment is complete.

## Conclusion

The P0 performance and browse-interaction changes are ready. P1 company identity quality is implemented with an auditable, idempotent backfill but is `READY_WITH_LIMITATIONS` because location evidence is absent; no fabricated locations or names were added.
