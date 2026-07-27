# SQLite to PostgreSQL Migration Report

- Status: `FAILED`
- Mode: `DRY_RUN`
- Started: `2026-07-26T21:57:01+00:00`
- Completed: `2026-07-26T21:57:02+00:00`
- Source fingerprint: `e36eb866c65dba58800ef34a046462e756f1b4bfc8b485190f44d0e926381639`
- Source size: `321843200` bytes
- PostgreSQL target: `postgresql://faymeg@127.0.0.1:55441/jobradar_p0p1_test`

## Tables

| Table | Source | Target | Status |
|---|---:|---:|---|

## Validation

- Foreign-key orphans: `not run`
- Business duplicate groups: `not run`

## Error

`PostgreSQLDependencyError: PostgreSQL backend requires psycopg 3 and psycopg_pool; install app/requirements.txt`
