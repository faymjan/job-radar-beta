# Production Deployment Checklist

This is an execution checklist, not an authorization to change production.
Run it only on the production host after an explicit production-write approval.
It does not use `git archive`, port `5432`, or a local database replacement.

## Preconditions

- The application revision is an immutable, pushed commit.
- `deploy/docker-compose.yml` retains
  `extra_hosts: ["host.docker.internal:host-gateway"]`.
- `REGISTRATION_MODE` is explicitly set to `closed`, `invite`, or `open` in
  the protected deployment environment. The default is `closed`.
- The authenticated browser release matrix and the isolated PG16 rehearsal
  are attached to the change record.
- Stop catalog writers and preserve the production user domain during the
  data operation.

## 1. Read-Only Inventory

1. Record `git rev-parse HEAD`, `git status --short --branch`, image digest,
   compose configuration, running service status, and the migration ledger.
2. Record production counts and hashes for `users` and all
   `PRODUCTION_PRESERVE` tables.
3. Reject an unexpected port, database name, migration version, or an
   unclean data-write window before proceeding.

## 2. Backup and Restore Proof

1. Create a PostgreSQL custom-format backup with `pg_dump --format=custom`.
2. Record the timestamp, size, SHA-256, and `pg_restore --list` TOC.
3. Restore the archive with the matching PostgreSQL 16 client into a newly
   named isolated database. Use `--no-owner --no-privileges --exit-on-error`
   when the restored local role differs from production.
4. Verify the isolated restore's migration ledger, users, employers, and jobs
   match the recorded production baseline. A failed restore proof stops here.

## 3. Isolated PG16 Rehearsal

1. Apply v0022-v0026 only to the isolated target.
2. Run `scripts/catalog_pg_sync.py` dry-run from the read-only golden source.
   Verify the 40 Preserve, 46 Catalog, 17 Rebuild, and 8 Merge table classes.
3. Apply catalog sync only with the exact dry-run plan SHA, then run the
   explicit merge and bounded rebuild tools with their own plan SHA checks.
4. Verify the user-match policy: no local `user_job_matches` copy, only
   verified production users are recomputed, and unknown user IDs are zero.
5. Run `scripts/audit_pg16_catalog_rehearsal.py`, public subject acceptance,
   and serializer/leak audits. Repeat catalog, merge, and rebuild with the
   same manifest and require NO_OP.
6. Drop and restore only the isolated rehearsal database to prove rollback.
   Do not point any rehearsal command at production.

## 4. Authorized Production Data Window

Only after the preceding isolated rehearsal is green and a production-write
approval is recorded:

1. Take a new production backup and repeat the restore proof.
2. Deploy the approved application revision without starting catalog timers.
3. Apply migrations, catalog sync, merge, and bounded rebuild in the same
   order proven in the isolated rehearsal. Preserve production users and the
   complete `source_sheet*` domain.
4. Require plan-SHA agreement, transactional success, FK and unique-key
   checks, public reference preload, and a second-run NO_OP before reopening
   writers.

## 5. Application Smoke and Scheduling

1. Restart the approved application service and verify `/api/health`.
2. Run authenticated smoke checks for login, registration mode, jobs,
   companies, facets, pagination, favorites, applications, recommendations,
   privacy/export, and faymeg-only governance authorization.
3. Confirm public internal identifier leakage is zero, public counts match,
   and HTTP/PostgreSQL/resource error logs contain no new failures.
4. Install, but do not enable before this smoke passes, the two approved
   timers:

```bash
sudo install -m 0644 deploy/systemd/job-radar-beta-collect.service /etc/systemd/system/
sudo install -m 0644 deploy/systemd/job-radar-beta-collect.timer /etc/systemd/system/
sudo install -m 0644 deploy/systemd/job-radar-beta-notifications.service /etc/systemd/system/
sudo install -m 0644 deploy/systemd/job-radar-beta-notifications.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now job-radar-beta-collect.timer
sudo systemctl enable --now job-radar-beta-notifications.timer
sudo systemctl list-timers 'job-radar-beta-*'
```

The install and enable commands above are for the authorized production
operator. They are intentionally not executed from local development.

## 6. Rollback

1. Freeze writes and retain the failed-run logs and plan SHA.
2. Restore the verified pre-window custom backup to a new database first;
   validate it before directing the application back to it.
3. Roll the application back to the previous immutable revision only after
   confirming migration compatibility and the intended data recovery point.
4. Do not overwrite the only backup, production users, or source evidence.
