# PostgreSQL Cutover and Rollback

No production cutover was performed in this work. These are the required steps for a later maintenance window.

## Preconditions

- A fresh, restorable SQLite backup and its SHA-256 are stored outside the deployment directory.
- PostgreSQL backup/restore has been tested.
- All five PostgreSQL migrations report `APPLIED`.
- Dry-run and full migration reports are `COMPLETED` with zero orphan and duplicate groups.
- SQLite and PostgreSQL `validate_database_backend.py` count objects match.
- Authenticated HTTP, signed sync, Hybrid Read on/off, ordinary/admin permissions and frontend regressions pass.
- `OFFICIAL_PRIMARY=0` and the existing `ENABLE_HYBRID_JOB_READ` value are preserved.

## Cutover checklist

1. Announce and begin a write-freeze. Stop sync-cron, registration and other mutating jobs; local clients may retain packages but must not submit them.
2. Record the final SQLite application counts and `jobs_data_version`/equivalent metadata.
3. Create a consistent SQLite snapshot with `create_sqlite_snapshot.py`.
4. Apply PostgreSQL migrations and run migration dry-run.
5. Execute the migration and compare reports/counts.
6. Start one application instance with `DATABASE_BACKEND=postgresql` and the secret-injected `DATABASE_URL`.
7. Run health, login, ordinary job/company/detail, Hybrid Read, admin, notification and signed sync dry-run checks.
8. Take a PostgreSQL backup before reopening writes.
9. Switch application traffic to the PostgreSQL-backed instance, then reopen writes.
10. Retain the frozen SQLite snapshot unchanged for the rollback window.

The PostgreSQL connection failure is fatal. The application must never silently create or fall back to an empty SQLite database.

## Rollback before PostgreSQL accepts writes

If the failure occurs while the write-freeze is still active:

```bash
export DATABASE_BACKEND=sqlite
export SQLITE_DATABASE_PATH=/absolute/path/to/frozen-jobradar-snapshot.sqlite3
unset DATABASE_URL
python3 app/job_radar.py health
```

Restart the application with those values, run authenticated smoke checks, then reopen sync and user writes. This rollback is lossless because no PostgreSQL-only write exists.

## Rollback after PostgreSQL accepts writes

Changing only `DATABASE_BACKEND` is **not** lossless after PostgreSQL has accepted registration, sessions, applications, watches, feedback, sync uploads, audits or source governance changes. An automatic PostgreSQL-to-SQLite reverse migration is not implemented in this phase.

Choose one of these controlled responses:

1. Keep PostgreSQL authoritative, stop traffic and fix/restore PostgreSQL.
2. Freeze writes, export every PostgreSQL-only write since cutover, reconcile it into a new SQLite copy with a separately reviewed reverse-migration tool, validate all counts/relationships, then switch.
3. Accept a documented recovery point objective and restore the frozen SQLite snapshot only with explicit business approval.

Never write concurrently to both databases as independent authorities. That would break idempotency receipts, sessions and user relationships.

## Rollback checklist

- Traffic and all writers frozen.
- Timestamp and last successful write recorded for both databases.
- Decision made for PostgreSQL-only writes.
- Target SQLite file restored to a new path, not over the only backup.
- `PRAGMA quick_check` and `foreign_key_check` pass.
- 10 spreadsheet sources, client sync, idempotency, Hybrid Read, user relationships and permissions pass.
- Counts compared against the approved rollback recovery point.
- Only then change `DATABASE_BACKEND=sqlite` and resume traffic.

