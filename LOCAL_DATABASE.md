# Local Database Canonical Name

The single long-lived local acceptance database is:

    host=127.0.0.1 port=55441 database=jobradar_local

Renamed from `jobradar_integration_v2_test` on 2026-07-28 via
`ALTER DATABASE ... RENAME TO ...` (in-place, no data migration).

## Connection

    DATABASE_URL=postgresql://faymeg@127.0.0.1:55441/jobradar_local

## Test guard note

`tests/test_postgres_test_guard.py` still uses `jobradar_integration_v2_test`
as fixed sample data for guard-logic assertions. The guard requires the
expected database name to contain "test", so `jobradar_local` cannot be
used there. Those are test-case inputs, not live connection targets.

## Historical reports

Reports under `reports/` written before the rename still reference the old
name; they are immutable historical records and are not updated.
