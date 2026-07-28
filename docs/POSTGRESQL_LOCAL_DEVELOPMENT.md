# Local PostgreSQL Development

These commands create local test infrastructure only. Do not point `DATABASE_URL` at production while running migration or test commands.

## Python dependencies

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r app/requirements.txt
```

## Docker Compose path

The database binds only to `127.0.0.1` and uses the separate `job-radar-postgres-dev-data` volume.

```bash
export POSTGRES_PASSWORD="$(openssl rand -hex 24)"
export POSTGRES_PORT=55432
docker compose -f deploy/docker-compose.postgres-dev.yml up -d
docker compose -f deploy/docker-compose.postgres-dev.yml ps
docker compose -f deploy/docker-compose.postgres-dev.yml logs -f postgres
```

Configure the application without putting the password in source:

```bash
export DATABASE_BACKEND=postgresql
export DATABASE_URL="postgresql://jobradar:${POSTGRES_PASSWORD}@127.0.0.1:${POSTGRES_PORT}/jobradar_dev"
export DB_POOL_MIN_SIZE=1
export DB_POOL_MAX_SIZE=10
export DB_CONNECT_TIMEOUT=10
export DB_STATEMENT_TIMEOUT=15000
python scripts/manage_postgres_migrations.py status
python scripts/manage_postgres_migrations.py apply
```

Stop while retaining data:

```bash
docker compose -f deploy/docker-compose.postgres-dev.yml down
```

Delete the isolated test volume only after confirming the compose project name:

```bash
docker compose -f deploy/docker-compose.postgres-dev.yml down --volumes
```

This never targets the existing production compose file or SQLite bind mount.

## Native PostgreSQL fallback

Docker was not available on the audited Mac. The same migrations were validated with a native PostgreSQL server in `/private/tmp`, bound to `127.0.0.1:55433`:

```bash
initdb -D /private/tmp/jobradar-postgres-dev --auth=trust --username=jobradar --encoding=UTF8 --locale=C
pg_ctl -D /private/tmp/jobradar-postgres-dev \
  -l /private/tmp/jobradar-postgres-dev.log \
  -o "-h 127.0.0.1 -p 55433" start
createdb -h 127.0.0.1 -p 55433 -U jobradar jobradar_test
```

Use a local-only URL:

```bash
export DATABASE_BACKEND=postgresql
export DATABASE_URL=postgresql://jobradar@127.0.0.1:55433/jobradar_test
python scripts/manage_postgres_migrations.py apply
```

Stop it cleanly:

```bash
pg_ctl -D /private/tmp/jobradar-postgres-dev stop
```

## Migration status

`status` is read-only except for creating the empty `schema_migrations` ledger on a new database:

```bash
DATABASE_BACKEND=postgresql \
DATABASE_URL="$DATABASE_URL" \
python scripts/manage_postgres_migrations.py status
```

Expected states are `PENDING` or `APPLIED`. `CHECKSUM_MISMATCH` is a hard stop: do not edit an applied migration; add a new version.

## Integration tests

With the local database running:

```bash
export TEST_POSTGRES_DATABASE_URL="$DATABASE_URL"
export TEST_POSTGRES_EXPECTED_HOST="127.0.0.1"
export TEST_POSTGRES_EXPECTED_PORT="<isolated-clone-port>"
export TEST_POSTGRES_EXPECTED_DATABASE="<isolated-test-database>"
export TEST_POSTGRES_ALLOW_WRITES="1"
python3 tests/test_postgresql_integration.py
python3 tests/test_local_sync_visibility_e2e.py
python3 tests/test_multi_client_sync_e2e.py
python3 tests/test_postgresql_snapshot_api.py
```

The last test is intended for a disposable clone of a fully migrated snapshot because it creates an invited test user. Both PostgreSQL tests require an explicit URL, expected host/port/database identity, and `TEST_POSTGRES_ALLOW_WRITES=1`. They verify the connected database and server port before migrations or fixtures and fail when any identity input is absent or mismatched. They never fall back to the default PostgreSQL port or to `baseline_jobs.json`.

## Application startup

Set all normal application secrets in the environment, then initialize and serve normally. PostgreSQL configuration failure is fatal and never falls back to SQLite.

```bash
DATABASE_BACKEND=postgresql DATABASE_URL="$DATABASE_URL" python app/job_radar.py initdb
DATABASE_BACKEND=postgresql DATABASE_URL="$DATABASE_URL" python app/job_radar.py serve
```

To use SQLite again for local regression:

```bash
export DATABASE_BACKEND=sqlite
export SQLITE_DATABASE_PATH="$PWD/data/job-radar-beta.sqlite3"
unset DATABASE_URL
python app/job_radar.py initdb
```

This is a backend selection check, not a promise of lossless rollback after PostgreSQL has accepted new writes. See `POSTGRESQL_CUTOVER_AND_ROLLBACK.md` for the write-freeze requirement.
