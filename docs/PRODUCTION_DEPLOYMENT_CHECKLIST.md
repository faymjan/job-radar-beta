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

## 1. Pre-Maintenance Gates

Complete C1, C2, and C4 before entering the production maintenance window.
These gates are read-only with respect to the production database.

### C1: Release artifact and canonical digest

1. Materialize the exact immutable working-tree release that will be deployed.
   Do not use `git archive` and do not add or remove files after approval.
2. Record `git rev-parse HEAD`, `git status --short --branch`, and the release
   package/image identity.
3. From the release root, compute and record the canonical digest:

```bash
python3 scripts/release_tree_digest.py --root . \
  > /tmp/jobradar-release-tree-digest.json
```

The algorithm hashes each included file, normalizes paths to NFC POSIX relative
paths, sorts them by UTF-8 path bytes, emits canonical
`<sha256> <relative_path>\n` records, and SHA-256 hashes that manifest. It does
not use mtime, uid, gid, or permissions. A symlink is not followed; its entry
hash is SHA-256 of `symlink\\0` plus its NFC-normalized UTF-8 target. The digest
excludes `.git`, `.runtime`, `reports`, `backups`, `uploads`, runtime `data` and
`logs`, dependency/cache directories, Python bytecode, local environment
secrets, and test log/trace/HAR output. Application code, scripts, migrations,
deployment files, and `app/static/next` production hashed assets are included.
The operator must use the reported `release_tree_sha256` as
`JOBRADAR_RELEASE_TREE_SHA256`; an arbitrary 64-hex value is not sufficient.

### C2: Rendered compose configuration

Render the approved compose file, record its SHA-256, and verify the final
configuration contains `extra_hosts: ["host.docker.internal:host-gateway"]`.
Do this against the C1 release artifact:

```bash
docker compose -f deploy/docker-compose.yml config \
  > /tmp/jobradar-production-compose.rendered.yml
```

### C4: Offline catalog bundle

Upload the approved encrypted bundle through the controlled file-transfer
path, decrypt it into a controlled temporary directory, verify the archive
SHA-256, extract it, and run the offline validator. Reject an unknown file,
missing table, row-count drift, archive drift, or semantic-hash drift. This
gate does not connect to production:

```bash
python3 scripts/catalog_offline_bundle.py validate \
  --bundle-dir "$CATALOG_BUNDLE_DIR" \
  --output /tmp/jobradar-catalog-bundle-validation.json
```

## 2. Isolated PG16 Rehearsal Evidence

1. Apply v0022-v0026 only to the isolated target.
2. Validate the offline catalog bundle without a database connection. Verify
   the 40 Preserve, 46 Catalog, 17 Rebuild, and 8 Merge table classes and that
   only the 46 Catalog table files are present.
   Require bundle format 3 and canonical row contract `postgresql-typed-v3`;
   unknown PostgreSQL UDTs fail closed even when the affected table is empty.
   The attached inventory must match the reviewed 46-table schema before any
   typed staging COPY begins. Collatable primary-key text columns must use the
   v3 explicit `COLLATE "C"` ordering contract; format 2 bundles are refused.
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

## 3. Authorized Maintenance Window

Only after the preceding isolated rehearsal is green and a production-write
approval is recorded:

1. Freeze writers and complete C3: take an immediate custom-format production
   backup, record time/size/SHA-256/TOC, and restore it to a new isolated PG16
   database. Verify the restored migration ledger, users, employers, and jobs
   against the just-recorded production baseline. A failed restore proof stops
   the window.
2. Deploy exactly the C1 release artifact with `REGISTRATION_MODE=invite` and
   keep both systemd timers disabled. Recompute the canonical release digest in
   the deployed working tree and require it to equal the C1 value.
3. Verify `schema_migrations` max is exactly `0026`. Production has already
   applied v0022-v0026, so do not rerun those migrations during this replay.
   Schema identity is a prerequisite and is not catalog success.
4. Only now run `scripts/catalog_production_upgrade.py preflight`. This is the
   **post-migration catalog-write authorization**, not a read-only preflight for
   a schema-0021 target. It independently recomputes the deployed release tree
   digest and rejects any mismatch with the C1 authorization input.
5. Review and retain the resulting short-lived authorization artifact. It
   contains no database password, token, cookie, or application secret.
6. Use only `scripts/catalog_production_upgrade.py` for the authorized
   production catalog window. It is bundle-only and accepts exactly
   `127.0.0.1:15432/jobradar`; the existing rehearsal tools continue to reject
   that target permanently. Do not add an `--allow-production` switch to them.
7. Run the reviewed catalog plan/apply, then complete deferred FK and
   parent-employer recovery. Apply only the validated bundle's 46 Catalog
   tables and prove Preserve hashes unchanged.
8. Run the explicit Merge strategies, bounded Rebuild builders, and the
   production-user-only match rebuild. Preserve production users, manual user
   state, import ledgers, and the complete `source_sheet*` domain.
9. Run all R8 gates, then run the combined four-domain NO_OP verifier and
   require `planned=0`, `actual=0`, `NO_OP`.
10. Run application smoke and the authenticated three-role browser matrix
    while registration remains `invite`.
11. Only after every audit, NO_OP, smoke, and role gate passes, explicitly set
    `REGISTRATION_MODE=open`, restart only the required application services,
    and verify new accounts receive the ordinary `user` role.

The `/api/health` endpoint is called exactly once by the maintenance-window
preflight. Its production-preserved `system_meta.health_ping` update is
volatile runtime state: it is bound as health proof but must not participate in
catalog, Merge, Rebuild, user-match, or combined NO_OP plan SHA values.

### Guarded production executor commands

The production operator supplies credentials through the protected libpq
environment or `.pgpass`; never put a password in the command history or the
authorization JSON. Fill these values from the current release record and the
immediate pre-window backup, not from an older rehearsal:

```bash
export REGISTRATION_MODE=invite
export JOBRADAR_MAINTENANCE_WINDOW_CONFIRMED=1
export JOBRADAR_RELEASE_COMMIT=<approved-40-hex-commit>
export JOBRADAR_RELEASE_TREE_SHA256=<approved-64-hex-release-tree-digest>
export PRODUCTION_DATABASE_URL=postgresql://jobradar_deploy@127.0.0.1:15432/jobradar
export CATALOG_BUNDLE_DIR=/tmp/jobradar-catalog-bundle-v3
export CATALOG_BUNDLE_ARCHIVE=/tmp/jobradar-catalog-bundle-v3.tar.gz
export CATALOG_BUNDLE_ARCHIVE_SHA256=<approved-archive-sha256>
export CATALOG_BUNDLE_SEMANTIC_SHA256=<approved-bundle-semantic-sha256>
export PRODUCTION_BACKUP_PATH=/tmp/jobradar-production-immediate.dump
export PRODUCTION_BACKUP_SHA256=<fresh-backup-sha256>
export PRODUCTION_BACKUP_TOC_COUNT=<fresh-backup-toc-count>
export PRODUCTION_COMPOSE_CONFIG=/tmp/jobradar-production-compose.rendered.yml
export CATALOG_AUTHORIZATION=/tmp/jobradar-catalog-authorization.json
```

Before maintenance, complete C1/C2/C4 and set the release digest environment
from the C1 JSON, never from an unverified manually typed value:

```bash
python3 scripts/release_tree_digest.py --root . \
  > /tmp/jobradar-release-tree-digest.json

python3 scripts/catalog_offline_bundle.py validate \
  --bundle-dir "$CATALOG_BUNDLE_DIR" \
  --output /tmp/jobradar-catalog-bundle-validation.json

docker compose -f deploy/docker-compose.yml config > "$PRODUCTION_COMPOSE_CONFIG"
```

After explicit production-write authorization opens the maintenance window,
complete C3 and its isolated restore proof, then deploy the C1 release with
`REGISTRATION_MODE=invite`. Do not rerun v0022-v0026: the commands below are
templates for the authorized production operator, not local development
commands, and the catalog executor refuses to run unless migration max is
already `0026`:

```bash
pg_dump --format=custom --file="$PRODUCTION_BACKUP_PATH" \
  "$PRODUCTION_DATABASE_URL"
sha256sum "$PRODUCTION_BACKUP_PATH"
pg_restore --list "$PRODUCTION_BACKUP_PATH" | wc -l

# Deploy exactly the C1 release artifact here. Keep REGISTRATION_MODE=invite
# and both JobRadar systemd timers disabled during catalog work. Verify the
# existing migration ledger is 0026; do not execute the migration runner.

python3 scripts/catalog_production_upgrade.py preflight \
  --mode production --target-url "$PRODUCTION_DATABASE_URL" \
  --bundle-dir "$CATALOG_BUNDLE_DIR" \
  --bundle-archive "$CATALOG_BUNDLE_ARCHIVE" \
  --authorization "$CATALOG_AUTHORIZATION" \
  --expected-archive-sha256 "$CATALOG_BUNDLE_ARCHIVE_SHA256" \
  --expected-bundle-semantic-sha256 "$CATALOG_BUNDLE_SEMANTIC_SHA256" \
  --backup-path "$PRODUCTION_BACKUP_PATH" \
  --backup-sha256 "$PRODUCTION_BACKUP_SHA256" \
  --backup-toc-count "$PRODUCTION_BACKUP_TOC_COUNT" \
  --compose-config "$PRODUCTION_COMPOSE_CONFIG" \
  --health-url http://127.0.0.1:38080/api/health \
  --maintenance-window-id <approved-window-id> \
  --output /tmp/jobradar-catalog-preflight.json
```

This post-migration preflight performs the health read/write probe once and
binds its successful result, the target identity, recomputed canonical release
digest, bundle, fresh backup, compose proof, schema, registration mode, and all
Preserve hashes into a short-lived hashed authorization artifact. Each later
command revalidates the artifact and recomputes the current release digest
without repeating the write probe. If it expires or any bound input changes,
stop and produce a fresh authorization and fresh plans.

Run each plan, review its JSON and exact SHA, then provide that SHA to only the
matching apply command. The four phases must remain separate:

```bash
python3 scripts/catalog_production_upgrade.py catalog-plan \
  --mode production --target-url "$PRODUCTION_DATABASE_URL" \
  --bundle-dir "$CATALOG_BUNDLE_DIR" --bundle-archive "$CATALOG_BUNDLE_ARCHIVE" \
  --authorization "$CATALOG_AUTHORIZATION" \
  --output /tmp/jobradar-catalog-plan.json
python3 scripts/catalog_production_upgrade.py catalog-apply \
  --mode production --target-url "$PRODUCTION_DATABASE_URL" \
  --bundle-dir "$CATALOG_BUNDLE_DIR" --bundle-archive "$CATALOG_BUNDLE_ARCHIVE" \
  --authorization "$CATALOG_AUTHORIZATION" \
  --expected-plan-sha256 <reviewed-catalog-plan-sha256> \
  --output /tmp/jobradar-catalog-apply.json

python3 scripts/catalog_production_upgrade.py merge-plan \
  --mode production --target-url "$PRODUCTION_DATABASE_URL" \
  --bundle-dir "$CATALOG_BUNDLE_DIR" --bundle-archive "$CATALOG_BUNDLE_ARCHIVE" \
  --authorization "$CATALOG_AUTHORIZATION" \
  --output /tmp/jobradar-merge-plan.json
python3 scripts/catalog_production_upgrade.py merge-apply \
  --mode production --target-url "$PRODUCTION_DATABASE_URL" \
  --bundle-dir "$CATALOG_BUNDLE_DIR" --bundle-archive "$CATALOG_BUNDLE_ARCHIVE" \
  --authorization "$CATALOG_AUTHORIZATION" \
  --expected-plan-sha256 <reviewed-merge-plan-sha256> \
  --output /tmp/jobradar-merge-apply.json

python3 scripts/catalog_production_upgrade.py rebuild-plan \
  --mode production --target-url "$PRODUCTION_DATABASE_URL" \
  --bundle-dir "$CATALOG_BUNDLE_DIR" --bundle-archive "$CATALOG_BUNDLE_ARCHIVE" \
  --authorization "$CATALOG_AUTHORIZATION" \
  --output /tmp/jobradar-rebuild-plan.json
python3 scripts/catalog_production_upgrade.py rebuild-apply \
  --mode production --target-url "$PRODUCTION_DATABASE_URL" \
  --bundle-dir "$CATALOG_BUNDLE_DIR" --bundle-archive "$CATALOG_BUNDLE_ARCHIVE" \
  --authorization "$CATALOG_AUTHORIZATION" \
  --expected-plan-sha256 <reviewed-rebuild-plan-sha256> \
  --output /tmp/jobradar-rebuild-apply.json

python3 scripts/catalog_production_upgrade.py user-match-plan \
  --mode production --target-url "$PRODUCTION_DATABASE_URL" \
  --bundle-dir "$CATALOG_BUNDLE_DIR" --bundle-archive "$CATALOG_BUNDLE_ARCHIVE" \
  --authorization "$CATALOG_AUTHORIZATION" \
  --output /tmp/jobradar-user-match-plan.json
python3 scripts/catalog_production_upgrade.py user-match-apply \
  --mode production --target-url "$PRODUCTION_DATABASE_URL" \
  --bundle-dir "$CATALOG_BUNDLE_DIR" --bundle-archive "$CATALOG_BUNDLE_ARCHIVE" \
  --authorization "$CATALOG_AUTHORIZATION" \
  --expected-plan-sha256 <reviewed-user-match-plan-sha256> \
  --output /tmp/jobradar-user-match-apply.json
```

Finish the data window with the read-only catalog/public audit and the combined
NO_OP proof. Keep registration in invite mode until the smoke and authenticated
three-role browser matrix below pass:

```bash
python3 scripts/catalog_production_upgrade.py audit \
  --mode production --target-url "$PRODUCTION_DATABASE_URL" \
  --bundle-dir "$CATALOG_BUNDLE_DIR" --bundle-archive "$CATALOG_BUNDLE_ARCHIVE" \
  --authorization "$CATALOG_AUTHORIZATION" \
  --public-audit-output-dir /tmp/jobradar-public-identifier-audit \
  --output /tmp/jobradar-production-r8-audit.json

python3 scripts/catalog_production_upgrade.py noop-verify \
  --mode production --target-url "$PRODUCTION_DATABASE_URL" \
  --bundle-dir "$CATALOG_BUNDLE_DIR" --bundle-archive "$CATALOG_BUNDLE_ARCHIVE" \
  --authorization "$CATALOG_AUTHORIZATION" \
  --output /tmp/jobradar-production-noop-verify.json
```

## 4. Application Smoke and Scheduling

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

## 5. Rollback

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
