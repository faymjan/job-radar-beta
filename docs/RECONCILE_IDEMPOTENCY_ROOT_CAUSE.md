# Reconcile Idempotency Root Cause

## Scope and evidence

This investigation is limited to repeated reconciliation of
`reports/nondemo_snapshot_evidence.json`, three-layer source/job deduplication,
and source occurrence lifecycle. It does not change product pages, ATS adapters,
deployment, `POSSIBLE_MATCH` policy, or verified manual field precedence.

Row-level pre-fix evidence is preserved in:

- `reports/reconcile_idempotency_evidence.json`
- `reports/reconcile_idempotency_evidence.csv`

The evidence compares an SQLite backup taken immediately after the first real
reconcile with the database after the second reconcile. Values are normalized
for Unicode, whitespace, JSON key/set order, URLs, booleans and nullable empty
fields before being classified as business or technical changes.

## The four failing assertions

| Test assertion | Expected | Actual before fix | Code path | Primary tables | Same root cause |
| --- | ---: | ---: | --- | --- | --- |
| `② 相同快照 new=0` | 0 | 2 | `tasks.process_client_snapshot` -> `store.match_canonical_job` -> `store.upsert_job` | `jobs`, `sync_job_match_audit`, `job_source_records` | Yes |
| `② 相同快照 changed=0` | 0 | 14 | priority merge -> hidden identity redirect inside `store.upsert_job` -> `UPDATE jobs` | `jobs`, `job_diff_log`, `job_source_records` | Yes |
| `② occurrence 不翻倍` | unchanged | +11 in the original gate | pre-redirect occurrence write -> second-run canonical-key occurrence write | `job_source_occurrences`, `job_source_records` | Yes |
| `③ push 已开启 push_new>=1` | at least 1 | 0 | `stable_snapshot_count` could not advance after the non-idempotent second run | `system_meta`, `sync_upload_receipts_v2`, `audit_logs` | Consequence |

The dedicated row-level audit found 12 new active occurrence rows: 11 for
`xiaolin` and one for `td4`. The original gate reported an increase of 11 in its
then-current aggregate output. Both numbers are retained: the 11 requested
records are the `xiaolin` set below; the additional `td4` record is explicitly
listed rather than discarded.

## Two false new jobs

| Incoming job ID | Source record key | First-run confirmed target | First run | Second run before fix | Cause |
| --- | --- | --- | --- | --- | --- |
| `j_aeb03b529fe288dba044817ac08150e2416c5229` | `source_job_key:fs24:recvhl7ZFs9znp` | `j_dc0c42be508cb8b36bab34b18247a9605970f80e` | `HIGH_CONFIDENCE`, 0.96 | audit overwritten to `NO_MATCH`; incoming ID inserted | confirmed identity was not authoritative |
| `j_ef8bf6d2076adda69891cd822ebeb53fc51a4fa7` | `source_job_key:fs24:recvjmJgoRoHmd` | `j_8374ba4a5624966858d59816cfde85ba63faa552` | `HIGH_CONFIDENCE`, 0.96 | audit overwritten to `NO_MATCH`; incoming ID inserted | confirmed identity was not authoritative |

The first job is the China Electronics Technology Group No. 8 Institute role
collection; the second is the Shanxi Culture and Tourism Vocational University
faculty role. Neither represented a real source change.

## Fourteen false changed jobs

| Job ID | Source exposed on second run | Normalized business fields changed |
| --- | --- | --- |
| `j_0cfde5013d26cc9990f958692f38b64dfe4b5554` | `fs24` | `company`, `source_job_id` |
| `j_0daf8012b1176e787b085b7c72e51f235f2916ad` | `fs24` | `jiebie_years`, `source_job_id` |
| `j_31a7020cac5a6bc343700b4c1e0569dd60d9fc6a` | `fs24` | `company`, `source_job_id` |
| `j_65a3ce124aca5a099bd7a6945b2acf739939f564` | `td1` | `batch`, `company`, deadline fields, `industry`, `source_job_id` |
| `j_6c97d04a3b4b80f14db53a78a8441685f662bc7b` | `td1` | `jiebie_years`, `source_job_id` |
| `j_762cb1e53c3eff09839e4d0183f66e2487a385c7` | `td1` | `jiebie_years`, `source_job_id` |
| `j_8caf7220a601309b36a24fee78af2b578bebd2eb` | `td1` | `jiebie_years`, `source_job_id` |
| `j_9702f7b776459098beabf57dfe415b01063b8cdc` | `td1` | `jiebie_years`, `source_job_id` |
| `j_a10e73be2e05a6ce99e8ff4c63a21dce198b1c2b` | `td1` | `jiebie_years`, `source_job_id` |
| `j_a290267ed2f0794e907332d6c4e86c138dd2a3ec` | `td1` | `jiebie_years`, `source_job_id` |
| `j_a935534fcb74f6c1465cc0772415d76879c76fc8` | `xiaolin` | `company`, `source_job_id` |
| `j_bc20dcf14282b0b2d2721ad181c035c964f6f65c` | `fs24` | `company`, `source_job_id` |
| `j_c9b58d097050e1da5f7fb64621f5a59a3cdc5245` | `fs24` | `company`, deadline fields, `source_job_id` |
| `j_fb3804a0c848d49fb2f30732d5aa40d009a4c95d` | `td1` | `jiebie_years`, `source_job_id` |

These were source-priority oscillations, not technical timestamp noise. The
first run merged some records under separate incoming IDs, after which
`upsert_job()` silently redirected them. The caller had already written
occurrences and had retained only one source record per canonical ID. On the
second run, the now-visible canonical association changed the merge groups and
therefore their priority winner.

## Eleven requested active occurrence records

All 11 requested records are `xiaolin` rows whose first-run source keys mapped
to the listed canonical IDs only after the occurrence was written:

| Canonical job ID | First-run source record key |
| --- | --- |
| `j_0daf8012b1176e787b085b7c72e51f235f2916ad` | `source_job_key:xiaolin:recvkMSeVWVDvL` |
| `j_65a3ce124aca5a099bd7a6945b2acf739939f564` | `source_job_key:xiaolin:recvn0NWra8kkA` |
| `j_6c97d04a3b4b80f14db53a78a8441685f662bc7b` | `source_job_key:xiaolin:recv5mU3OULM8P` |
| `j_762cb1e53c3eff09839e4d0183f66e2487a385c7` | `source_job_key:xiaolin:recv5mU3OUPWF0` |
| `j_8caf7220a601309b36a24fee78af2b578bebd2eb` | `source_job_key:xiaolin:recv5mU3OUufJg` |
| `j_9702f7b776459098beabf57dfe415b01063b8cdc` | `source_job_key:xiaolin:recv7rkswRA81o` |
| `j_a10e73be2e05a6ce99e8ff4c63a21dce198b1c2b` | `source_job_key:xiaolin:recv5mU3OUKKLP` |
| `j_a290267ed2f0794e907332d6c4e86c138dd2a3ec` | `source_job_key:xiaolin:recv5mU3OUoQM3` |
| `j_bc20dcf14282b0b2d2721ad181c035c964f6f65c` | `source_job_key:xiaolin:recvkMSeVWTyXJ` |
| `j_c9b58d097050e1da5f7fb64621f5a59a3cdc5245` | `source_job_key:xiaolin:recvkMSeVWNt1e` |
| `j_fb3804a0c848d49fb2f30732d5aa40d009a4c95d` | `source_job_key:xiaolin:recv5mU3OU590Y` |

Additional audit-only record:
`td4:j_65a3ce124aca5a099bd7a6945b2acf739939f564`, originating from
`source_job_key:td4:DRm1QbFBUeFFiakF1:405`.

## Root cause

The failure was one identity-ordering bug expressed at three layers:

1. `store.upsert_job()` could redirect an incoming ID to an existing job, but
   returned only `new/changed/unchanged`. The caller did not learn the final ID.
2. `tasks.process_client_snapshot()` wrote `job_source_occurrences` before that
   hidden redirect.
3. `ok_source_records[sid].setdefault(canonical_job_id, record)` discarded
   sibling records when one source had multiple rows for a canonical job.
4. A confirmed `sync_job_match_audit` row could later be overwritten by
   `NO_MATCH`.
5. Same-snapshot high-confidence duplicates were matched against the database
   before any member of the current batch existed there, so the hidden upsert
   redirect became an accidental second matching pass.

During final regression, the batch matcher also exposed a related boundary:
two similar rows from the same source are not sufficient evidence for an
automatic merge. Batch groups now contain at most one record per `source_id`.
The signal index retains one deterministic representative per source, so its
cost is bounded by the number of sources rather than the number of rows. This
prevents both direct and transitive same-source merges while retaining
cross-source exact/high-confidence linking.

## Stable identity model after the fix

| Object | Stable identity and constraint | Create/update/absence semantics |
| --- | --- | --- |
| Source record | `source_record_current_identities PRIMARY KEY(source_id, source_record_key)` | Atomic UPSERT; content change increments revision; technical last-seen refresh does not create a business version |
| Legacy compatibility record | `job_source_records PRIMARY KEY(source_id, job_id)` plus unique `(source_id, source_record_key)` | Retained for existing reads; one compatibility row may represent sibling identities |
| Production/canonical job | `jobs.job_id` | Exact/high matches share it; possible matches keep independent IDs |
| Occurrence | `job_source_occurrences PRIMARY KEY(source_id, source_job_key)` | Default key remains `source_id:canonical_job_id`; explicit `source_occurrence_id`, `reopening_id`, or `reopened_at` adds a stable reopening suffix |
| Import batch | `source_import_batches.import_batch_id` | `ON CONFLICT DO NOTHING`; batch time is not a source-record identity |
| Active occurrence | occurrence row plus `active` | Repeated snapshots reactivate/update the same row; explicit business reopening may create a new stable occurrence |
| Canonical/source association | current identity row; match audit unique `(source_id, source_record_key, incoming_job_id)` | Confirmed exact/high association is authoritative; a later `NO_MATCH` cannot overwrite it |

The compatibility occurrence key is intentionally preserved for ordinary
records so introducing the identity table does not create a second key space
for the existing 17,099 baseline occurrences.

## Business versus technical changes

Business fingerprints include normalized source-owned fields only. They apply
Unicode NFKC, whitespace normalization, canonical URL normalization, sorted JSON
objects and known set-like arrays, boolean normalization, and nullable blank
normalization. They exclude job/canonical IDs, batch runtime metadata, upload
client/operator, row number, import time, and source update timestamps.

`last_seen_at`, `last_successful_snapshot_at`, import-batch metadata and upload
operator may refresh without incrementing a job version. A changed requirement,
company/title/location, eligibility, campaign, application identity, explicit
status, or verified source value remains a business change. Active
`VERIFIED_OFFICIAL` and `VERIFIED_MANUAL` field overrides remain higher priority
than spreadsheet input; empty input cannot replace a non-empty value.

## Schema change

SQLite receives the additive `source_record_current_identities` table from
`app/schema.sql`. PostgreSQL receives the same table through non-destructive
migration `0006_source_record_current_identity`. PostgreSQL migration `0001`
explicitly excludes this later SQLite initializer block, preserving its already
published checksum:
`77200a63834c9dfa9316655c34ae4568c29ad4df48e0ee6d10835ddae00b4015`.

No existing table, job, occurrence, source record, or audit row is deleted.

## Validation

Focused validation covers three repeated snapshots, normalized fingerprints,
cross-process hash stability, A/B overlap, concurrent reconcile, real business
updates, explicit reopening, `POSSIBLE_MATCH`, `VERIFIED_MANUAL`, and failed
transaction rollback. Post-fix real-snapshot row evidence is written to:

- `reports/reconcile_idempotency_after_fix.json`
- `reports/reconcile_idempotency_after_fix.csv`

Final real-snapshot results:

| Metric | First | Second | Third |
| --- | ---: | ---: | ---: |
| New source records | 18,706 | 0 | 0 |
| Changed source records | 0 | 0 | 0 |
| New split jobs | 2,197 | 0 | 0 |
| Changed split jobs | 16,432 | 0 | 0 |
| New production/canonical jobs | 2,589 | 0 | 0 |
| Changed production/canonical jobs | 12,931 | 0 | 0 |
| New occurrences | 3,662 | 0 | 0 |
| Active occurrence increase | 3,662 | 0 | 0 |
| Deactivated legacy occurrences | 0 | 0 | 992 |
| Business changes | 15,520 | 0 | 0 |
| Technical identity `last_seen_at` refreshes | 0 | 18,706 | 18,706 |

The first-run occurrence figure is the increase from the imported legacy
baseline to the live source snapshot; it is expected baseline alignment. On
the third full snapshot, the existing source lifecycle deactivates 992 baseline
occurrences absent from repeated complete snapshots. It creates no new
occurrence, canonical job or source identity and is not repeated-input identity
drift. The second and third runs have zero business insert/update count; the
third-run deactivation is recorded separately as an existing lifecycle rule.

The gate test independently reported `new=2589, changed=0` on first alignment,
then `new=0, changed=0` and zero occurrence delta on both repeated runs. Adding
one explicit new job after the stable runs produced `new=1` and `push_new=1`.

Final checks passed:

- SQLite and PostgreSQL focused reconcile suites: 29 assertions each;
- real snapshot reconcile gate and row-level normalized audit;
- SQLite and PostgreSQL two-client sync: 17 requests, 12 committed batches,
  three duplicate batches, zero duplicate current source records;
- local-sync ordinary-user visibility, nonce/HMAC security, failed-transaction
  rollback, Hybrid Read, data fusion and graduate eligibility;
- full backend acceptance, Python compilation, frontend TypeScript, 56/56
  frontend tests and production build.

Snapshot parity remains: 15,397 production jobs, 16,662 split jobs, 17,099
source records, 16,901 visible jobs, 16,891 active visible jobs, 9,771 employer
entities, 1,861 fusion canonical jobs, 229 possible matches, 1,366 unknown
eligibility jobs and 100% source coverage.
