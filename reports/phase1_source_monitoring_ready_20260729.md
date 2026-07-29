# Phase 1 source monitoring readiness

Status: `PHASE1_SOURCE_MONITORING_READY`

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
applied after `0017`; historical migration files and checksum ledger entries
were not edited. Checksum:
`d2bf4312d0ef7f0aedf70e3818a7bfd6846ee61a47178d0af103fbdf479bf630`.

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

- Migration applied with `appliedNow=[]` on the rerun and latest `0018/APPLIED`.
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

Machine-readable evidence is in
`reports/phase1_source_monitoring_validation_20260729.json`.

## Scheduling and restricted sources

`deploy/systemd/job-radar-beta-collect.service` invokes
`monitor-document-sources` every six hours through the existing timer. ATS and
NCSS jobs retain their separate public monitors. A failed or unavailable
provider is logged and quarantined; it is not bulk-deactivated.

Still restricted or requiring operator action:

- WPS sheets remain manual/authorized-upload sources; their LKG is retained.
- `xiaolin` remains quarantined until its partial fresh capture is resolved.
- `fs27_early` is configured history but not in the current ten-workbook fresh
  manifest; it is not represented as refreshed.
- External provider browser sessions, authorization expiry, and live Sheet
  enumeration were not exercised against production credentials in this test.
