# JobRadar production replay runbook

This runbook is intentionally staged. It never runs migrations: the current
production ledger is already `0026`. Keep `REGISTRATION_MODE=invite`,
`SOURCE_AUTH_ENABLED=0`, and both JobRadar timers disabled until the final
gates pass.

## Pre-maintenance

1. Verify the uploaded release and bundle SHA-256 values against the frozen
   release record.
2. Extract the release to a new staging directory and run:
   `python3 scripts/release_tree_digest.py --root .`
3. Require the frozen file count/tree SHA and `APPLEDOUBLE=0` from:
   `python3 scripts/package_release_tree.py verify --archive <release.tar.gz> --expected-tree-sha256 <tree-sha>`
4. Render compose and require `host.docker.internal:host-gateway`, bind
   `127.0.0.1:38080`, and `INSTALL_PLAYWRIGHT=0`.
5. Run `deploy/production-release-sync.sh dry-run <absolute-stage>` and require
   zero changes under every protected runtime path.
6. Record all `rice_*` container IDs. Never use `docker compose down`, a global
   restart, daemon restart, prune, or any command targeting `rice_*`.

## Maintenance window

1. Set the maintenance confirmation, review the rsync dry-run, then run
   `deploy/production-release-sync.sh apply <absolute-stage>`.
2. Build only the JobRadar image and recreate only compose project
   `job-radar-beta`, service `app`. Compare all `rice_*` IDs before and after
   build and again after app recreation.
3. Verify the database remains exactly `0026|6|9771|15397`. This is a hard
   stop gate: do not run any migration command and do not rerun v0022-v0026.
4. Create a **new Fresh C3** custom backup, SHA-256 and TOC proof, then restore
   it into an isolated PG16 database and recheck `0026|6|9771|15397`.
5. Run the bundle validator and then the guarded production executor
   `preflight`. This is post-schema catalog-write authorization, not a
   migration preflight. Require `AUTHORIZED`, environment-contract PASS, and
   `database_write_count=0`.
6. Run `catalog-plan`; compare planned changes and plan SHA with the frozen
   production-equivalent rehearsal. Stop on any unexplained difference.
7. Paste only the reviewed catalog plan SHA into `catalog-apply`.
8. Repeat the plan/review/apply split for Merge, Rebuild, and production-user
   match. Never copy local `user_job_matches`.
9. Run audit, then `noop-verify`; all four domains must be planned `0`, actual
   `0`, `NO_OP`.
10. Run smoke, performance, identifier-leak audit, and the ordinary-user,
    other-superadmin, and faymeg-superadmin browser matrix.
11. Only after every gate passes, set `REGISTRATION_MODE=open`, recreate only
    `job-radar-beta/app`, and prove a new account has ordinary `user` role with
    no submitted-role elevation.
12. Recheck health, performance, permissions, counts and every `rice_*` ID.
    Enable the two JobRadar timers only as the final separately reviewed step.

All production executor commands and required environment variables remain in
`PRODUCTION_DEPLOYMENT_CHECKLIST.md`; credentials must come from protected
libpq or compose environment and must never be printed.
