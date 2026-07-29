# Phase 1 source monitoring readiness

Status: `PHASE1_SOURCE_MONITORING_CODE_READY_WITH_P0_BLOCKERS`

Monitoring is implemented as:

`DISCOVER → FETCH → VALIDATE → DIFF → QUARANTINE → RECONCILE → PUBLISH`

The implementation reads the registered document seed list and provider-native
Sheet descriptors at runtime. It does not assume a document or Sheet count.

## Data model

- `source_documents`: provider/document identity, canonical URL, authorization
  requirement, discovery completeness and aggregate health.
- `source_sheets`: provider-native Sheet ID, document parent, name/kind, schema
  fingerprint, health, and the last-known-good snapshot pointer.
- `source_monitor_runs`: append-only auditable run ledger, idempotency key,
  stage, counts, trigger, actor, and summary.
- `source_sheet_runs`: per-Sheet fetch/validation/diff/quarantine/reconcile/publish
  result, row counts, deltas, reason, and LKG protection flag.
- `source_sheet_snapshots` and `source_sheet_snapshot_records`: immutable
  content/schema snapshots and stable record identities.
- `source_monitor_alerts`: open/resolved authorization, partial discovery,
  integrity, schema, duplicate-key, missing-Sheet and publish alerts.

Stable record identity prefers provider-native permanent record/requisition IDs.
When unavailable it uses a normalized business fingerprint scoped to the
provider Sheet. `row_index`/row coordinate is retained only as audit metadata
and is never part of a long-term key.

Migration `0018 source_monitoring_pipeline` is additive, non-destructive, and
applied after `0017`; `0021 source_monitoring_integrity` adds the idempotency
authority, append-only stage events, and missing monitoring foreign keys. The
complete runner chain through `0021` is `APPLIED`.
Historical migration files and checksum ledger entries were not edited. The
`0018` checksum is:
`d2bf4312d0ef7f0aedf70e3818a7bfd6846ee61a47178d0af103fbdf479bf630`.
The `0021` checksum is:
`200a2b1136198bc5a27667ff51b172b4ce9a32fae934d43b6490779670ad1eaf`.

## Runtime entry points

- CLI: `python app/job_radar.py monitor-document-sources`
- Test/controlled manifest: `python app/job_radar.py monitor-document-sources --manifest PATH`
- Browser capture calls `source_monitor.monitor_capture()` after authorized
  response capture; manual exports call `source_monitor.monitor_manual_jobs()`.
- Existing `/api/v2/admin/sources/{source_id}/import` remains the authorized
  manual upload fallback, now staging-first and absence-ineligible.
- Admin API: `/api/v2/admin/source-monitor` and `/api/source-monitor`.
- Admin page: `/source-monitor`, linked from `/sources`; it shows each Sheet,
  latest validation/diff, LKG state, open alerts, and run history.

## Safety behavior

- Auth loss, fetch errors, partial discovery/fetch, empty files, SHA mismatch,
  schema drift, duplicate business keys and missing previously discovered
  Sheets quarantine the affected scope and preserve its LKG pointer.
- A guidance/non-job Sheet is recorded as `NON_JOB`; it cannot publish or drive
  absence reconciliation. A physical-but-unstructured job Sheet is
  `MAPPING_ERROR`, never success or inactive.
- Only a complete document discovery with all fetched Sheets valid grants
  `absence_eligible=true`. Partial valid additions may publish, but cannot
  deactivate prior occurrence rows.
- Repeated runs with the same explicit idempotency key create an audit no-op;
  row reorder produces zero added/changed/removed diff.

## Verification

Validated on `jobradar_phase1_release_data_test` at `127.0.0.1:55441` only:

- Migration rerun applied nothing (`appliedNow=[]`); the runner reports every
  migration through `0021/APPLIED`, including `0018/APPLIED`.
- Idempotent retry: pass.
- Row reorder stable key/diff: pass (`0/0/0`).
- New Sheet automatic discovery: pass.
- Partial fetch does not clear serving data or authorize absence: pass.
- Authorization loss alert and LKG preservation: pass.
- Schema drift isolation: pass.
- Monitor foreign-key orphans: `0`.
- Snapshot and serving business-key duplicate groups: `0`.
- Job-source foreign-key orphans: `0`.
- fs24 LKG before/after: `3,304/3,304`.
- WPS restricted records before/after: `2/2`.
- Full `tests/test_accept.py` HTTP acceptance passed, including same-snapshot
  `new=0/changed=0`, LKG retention, account switching/logout, and A/B user data
  isolation. The SQLite finalize writer is committed before derived refreshes,
  preventing the prior `database is locked` failure.
- Foreign-enterprise VIP HTTP authorization and unique public opportunity view
  regression suites passed.

Machine-readable evidence is in
`reports/phase1_source_monitoring_validation_20260729.json`.

## Scheduling and restricted sources

`deploy/systemd/job-radar-beta-collect.service` runs on the cloud application
host that owns the `job-radar-beta-app` Docker container. The repository does
not encode that host's DNS name, so a concrete hostname cannot be inferred from
this checkout. Its complete command is
`/usr/bin/docker exec -e JOBRADAR_RUNTIME_ROLE=cloud_receiver job-radar-beta-app python job_radar.py sync-cron`.
The unit requires `docker.service`; the container supplies the application
database configuration and staged `/api/sync/upload` queue. Login-based
Tencent, WPS and Feishu capture runs only in the user's Mac `client_sync`
LaunchAgent. The cloud side accepts signed uploads, validates and stages them,
then atomically publishes and recomputes derived data. It does not hold provider
login cookies.

Still restricted or requiring operator action:

- WPS sheets remain manual/authorized-upload sources; their LKG is retained.
- `xiaolin` was fully captured (`11,490 + 2,837` job-table rows; 13,904
  structured rows). Its stored quarantine is a historical post-write-baseline
  false positive, not a partial capture. The code now freezes the volume
  baseline before inserting this run; no absence or deactivation occurred.
- `fs27_early` is configured history but not in the current ten-workbook fresh
  manifest; it is not represented as refreshed.
- External provider browser sessions, authorization expiry, and live Sheet
  enumeration were not exercised against production credentials in this test.
- The formal Mac LaunchAgent is not installed because the required local
  mode-600 keystore is absent. Consequently, two signed no-change production
  runs have not yet been evidenced.
- Eight Tencent job-bearing Sheet payloads contain only empty cells and remain
  quarantined pending a new local capture. They are not successful snapshots.
- The 315 missing-year deadlines passed guarded row-by-row validation: all
  remain `UNKNOWN`, the public CTE does not exclude `UNKNOWN`, and no row was
  hidden by the status parser. Source-aware year confirmation is now P1; one
  governance-only record also lacks an application URL and remains queued.
