# JobRadar Daily Data Update Runbook

Status: code ready and local SQLite validated. Production automation remains
disabled. PostgreSQL v0027 must be rehearsed on an explicitly guarded test DB
and separately approved before production migration or apply.

## Architecture

Use an isolated scanner host or the existing trusted client runner for login
sources. Public ATS scans may run there as well. The scanner needs repository
code, source access, a writable release store and read-only access to a current
copy/replica of the governed employer/source registry. It must not have a
production database write role. Keep Playwright and heavy parsers on this host.

Use a private append-only directory, mounted read-only on production, as the
release store. A minimal deployment can use SSH/rsync to a staging directory
followed by atomic rename. Object storage is optional, not required. Never
overwrite a `dr_*` directory. `latest-approved.json` is only a pointer; every
artifact is independently checksummed.

The production host runs only `apply-dry-run` and `apply-once`. It does not run
Playwright, full web crawling, application deployment, migrations, Docker
restart, or any rice service operation.

## Commands

Run from the repository root with the normal private environment injected:

```bash
python3 app/daily_data_cli.py scan-once \
  --store /srv/jobradar-data-releases --workers 4 --due-only

# Login-gated/trusted-client artifact; this still binds companies only through
# an existing canonical employer or verified alias.
python3 app/daily_data_cli.py scan-once \
  --store /srv/jobradar-data-releases --input /staging/trusted-client.json

# Required exactly once. This creates a no-business-write BASELINE; it is never
# inferred from a first scan and cannot run in AUTO.
python3 app/daily_data_cli.py release-once \
  --store /srv/jobradar-data-releases \
  --mode MANUAL_APPROVAL --bootstrap-baseline \
  --public-jobs 48447 --public-companies 29361

python3 app/daily_data_cli.py approve \
  --store /srv/jobradar-data-releases --release dr_PENDING_BASELINE \
  --approved-by operator@example.com

python3 app/daily_data_cli.py apply-dry-run \
  --store /srv/jobradar-data-releases --release dr_APPROVED_BASELINE

python3 app/daily_data_cli.py apply-once \
  --store /srv/jobradar-data-releases --release dr_APPROVED_BASELINE

# Daily release after the approved baseline exists:
python3 app/daily_data_cli.py release-once \
  --store /srv/jobradar-data-releases \
  --mode MANUAL_APPROVAL

python3 app/daily_data_cli.py approve \
  --store /srv/jobradar-data-releases --release dr_PENDING_ID \
  --approved-by operator@example.com

python3 app/daily_data_cli.py apply-dry-run \
  --store /srv/jobradar-data-releases

python3 app/daily_data_cli.py apply-once \
  --store /srv/jobradar-data-releases
```

The initial baseline scan must cover the intended daily source scope and match
the target database. Baseline apply refuses any ordinary record whose identity
does not already resolve in the target. It writes only ledger/cursor controls;
it writes no jobs, matches, summaries or v0026 review batch. Run baseline
dry-run first on the test PostgreSQL copy. After it is approved, public counts
roll forward from the previous approved quality manifest. Explicit
`--public-*` values are required only for this audited initial baseline.

## Modes

- `AUTO`: gate PASS creates and publishes an approved release. Production still
  applies only through its separate updater schedule.
- `MANUAL_APPROVAL`: gate PASS creates an immutable pending release. `approve`
  creates a second immutable approved artifact; it never edits the pending one.
- `PAUSED`: scan/release execution stops with `PIPELINE_PAUSED`; production data
  remains unchanged. Set `JOBRADAR_DATA_UPDATE_MODE=PAUSED` in the scanner and
  production environment files, then stop the updater timer when pausing both
  sides. The service template deliberately does not override that variable.

Start production enablement in `MANUAL_APPROVAL`. Do not select `AUTO` until
several consecutive source-health and dry-run reports have been accepted.

## Scheduling

Scanner schedule: once daily after source feeds have refreshed. Keep each stage
separate: `scan-once`, inspect, `release-once`, then approval if configured.

Production updater schedule: every 15 minutes is sufficient. It reads the
database `data_release_cursor`, discovers the unique approved direct successor,
verifies manifest/artifact checksums and schema 0027, performs a dry-run, then
applies. If the store contains R1/R2/R3 and production is at R1, discovery
returns R2 only. Missing or forked chains fail closed.

Use the templates in `deploy/systemd/job-radar-data-updater.*` only after v0027
production approval. Installation and `systemctl enable` are explicit later
operations; repository presence does not enable them. The service mounts the
release store read-only. It performs dry-run and apply as two commands; a
dry-run error prevents the apply command from starting.

## Failure handling

- Scanner/network/parser/captcha/403 failure: preserve evidence; no missing
  streak advancement and no closure for that source.
- Whole source outage: `SOURCE_HEALTH=FAILED`; all-source failure fails the gate.
- Quality gate failure: release remains `REJECTED_QUALITY`; pointer is unchanged.
- Checksum, format, schema, chain gap or chain fork: updater exits fail closed.
- Apply invariant/error: database transaction rolls back. A failed audit attempt
  is recorded separately; no release ledger/cursor is written.
- Initial baseline identity missing: fail closed; correct the baseline/source
  scope instead of inserting it as daily data.
- Old scan timestamp, approval-state rewrite, ledger/cursor divergence, or a
  ledger chain that does not reach the root: fail closed.
- Duplicate/already applied release: `NOOP_ALREADY_APPLIED`.
- No direct successor: `NOOP_NO_NEW_RELEASE` only when cursor equals latest;
  otherwise a chain gap is an error.

For retry, correct the external failure or publish a new immutable release. Do
not edit an existing artifact. Re-running the same applied release is safe.

## Rollback

The default rollback is forward compensation, not destructive ledger editing:

1. Pause scanner approval and updater scheduling.
2. Restore the pre-apply database backup only when the entire database must be
   returned to the earlier transaction boundary, following the production
   database rollback runbook.
3. Otherwise create a new reviewed compensating release whose
   `previous_release_id` is the current cursor and whose delta restores the
   affected source-owned fields/statuses.
4. Dry-run, apply, verify, then resume.

Never delete a ledger row or move `data_release_cursor` backward in place.

## Verification

For every applied release verify:

- ledger cursor equals release ID and one ledger row exists;
- affected source identities and occurrences match the release;
- no unsafe company names or missing canonical employers;
- affected company summary count equals public company detail opportunities;
- affected active users have one match row per affected job;
- public jobs/companies remain within the approved gate metrics;
- JobRadar application health is normal and rice services are unchanged.

The updater logs release, previous cursor, source success/failure counts, all
delta counts, gate status, inserted/updated/closed/reopened/match counts,
duration and stable error code as JSON suitable for journald aggregation.

## Release transfer and discovery

Publish each approved `dr_*` directory to a private append-only scanner-side
store, transfer it to a production staging path, verify the transferred bytes,
then atomically rename the directory and finally replace
`latest-approved.json`. Do not expose this store publicly. SSH/rsync with a
restricted account is sufficient; no Kafka, Kubernetes or queue is needed.

Production may use a read-only filesystem mount or a separate pull timer owned
by operations. The updater itself never runs `git pull`, deployment, migration,
container restart or scanner code. Every 15 minutes it reads the local pointer,
finds the unique direct successor of `data_release_cursor`, verifies all
checksums/IDs/approval state/schema/chain, dry-runs it, and transactionally
applies it. R1 to R3 always executes R2 first.

## Enablement stages

1. Apply v0027 only after a guarded PostgreSQL rehearsal and migration approval.
2. Run one manual scan and manual baseline approval; dry-run and apply it.
3. Run several daily scans/releases in `MANUAL_APPROVAL`, inspect source health,
   delta and gate, then dry-run/apply each release manually.
4. Schedule scanner/release creation while retaining manual approval.
5. Enable production timer only after successful staged applies. Move release
   creation to `AUTO` only after the observed thresholds are accepted.
