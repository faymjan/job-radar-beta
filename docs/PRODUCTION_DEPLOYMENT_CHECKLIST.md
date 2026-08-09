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
- The deterministic offline catalog archive, its SHA-256, bundle semantic hash,
  catalog semantic hash, and validator report are attached to the change record.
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
2. Validate the offline catalog bundle without a database connection. Verify
   the 40 Preserve, 46 Catalog, 17 Rebuild, and 8 Merge table classes and that
   only the 46 Catalog table files are present.
3. Run bundle dry-run and apply only with the exact dry-run plan SHA, then run
   the explicit offline merge and bounded rebuild tools with their own plan SHA
   checks.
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

1. Freeze writers, take an immediate custom-format production backup, record
   size/SHA/TOC, and repeat the isolated restore proof.
2. Verify the uploaded encrypted transport, decrypt into a controlled temporary
   directory, verify the recorded tar SHA-256, extract it, and run the offline
   bundle validator. Reject unknown files or any checksum drift.
3. Check out the approved immutable working-tree revision. Do not use
   `git archive`. Run `docker compose config` and confirm
   `extra_hosts: ["host.docker.internal:host-gateway"]` is still present.
4. Set `REGISTRATION_MODE=invite`, deploy the approved code, and keep both
   systemd timers disabled.
5. Apply migrations v0022-v0026 and verify the target-owned migration ledger.
6. Run the explicitly authorized production bundle dry-run. Require the same
   manifest semantics and reviewed plan SHA as the isolated rehearsal. The
   rehearsal-only command deliberately rejects `15432/jobradar`; do not bypass
   that guard without a separate production-write authorization and reviewed
   production executor.
7. Apply only the validated bundle's 46 Catalog tables, complete deferred FK
   and parent-employer recovery, and prove Preserve hashes unchanged.
8. Run the explicit Merge strategies, bounded Rebuild builders, and the
   production-user-only match rebuild. Preserve production users, manual user
   state, import ledgers, and the complete `source_sheet*` domain.
9. Run all R8 gates, then repeat catalog, merge, rebuild, and user matches with
   the same bundle and require `planned=0`, `actual=0`, `NO_OP`.
10. Keep writers and registration in invite mode until application smoke and
    the authenticated browser matrix pass.

## 5. Application Smoke and Scheduling

1. Restart the approved application service and verify `/api/health`.
2. Run authenticated smoke checks for login, registration mode, jobs,
   companies, facets, pagination, favorites, applications, recommendations,
   privacy/export, and faymeg-only governance authorization.
3. Confirm public internal identifier leakage is zero, public counts match,
   and HTTP/PostgreSQL/resource error logs contain no new failures.
4. Complete the browser matrix as a normal user, another superadmin, and the
   normalized `faymeg@qq.com` superadmin. The first two must not receive raw
   governance data; only the last identity may access the controlled evidence
   endpoints.
5. After smoke and the three-role matrix pass, explicitly change
   `REGISTRATION_MODE=open`, restart only the required application services,
   and verify that new accounts receive the ordinary `user` role. Invite mode
   must remain available for rollback.
6. Install, but do not enable before the preceding gates pass, the two approved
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
2. Set registration back to `invite` and disable both timers before changing
   code or data.
3. Restore the verified pre-window custom backup to a new database first;
   validate it before directing the application back to it.
4. Roll the application working tree back to the previous immutable revision
   only after confirming migration compatibility and the intended schema/data
   recovery point.
5. Treat code, schema, and data rollback as one reviewed operation. Do not
   overwrite the only backup, production users, or source evidence.
