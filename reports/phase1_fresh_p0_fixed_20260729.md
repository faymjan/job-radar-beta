# Phase 1 fresh data P0 checkpoint

Status: `PHASE1_FRESH_DATA_P0_FIXED`

Validated only against PostgreSQL `jobradar_phase1_release_data_test` on
`127.0.0.1:55441`. No production/local database, credentials, provisioning,
or historical migration ledger was changed.

## Migration and refresh

- Existing forward migration `0017 company_public_tiers` supplied
  `public_tier_rule_version` and the related tier fields before company
  refresh. No additional repair migration was needed.
- All migrations through `0021` report `APPLIED`; no old migration or ledger
  row was edited.
- Full canonical refresh uses `company_limit=0, job_limit=0` as unbounded mode.
  It produced 14,166 canonical jobs and 26,462 source-to-canonical links from
  34,278 source records. Job rows remained 34,945.
- Company refresh reached a fixed point after
  `summary -> quality -> tier -> summary -> tier`: 9,621 verified summaries,
  9,771 tiered employers, and a safe tier dry-run change count of zero.
- Final Hybrid counts: 6,238 confirmed production jobs, 2,751 possible matches,
  12,916 incomplete, 1,366 unknown eligibility, and 1,303 closed.
- Foreign restricted sources retained their records; fs24 retained all 3,304
  LKG records.
- Integrity checks: job-source orphans 0, fusion-source orphans 0, and duplicate
  non-empty `(source_id, source_record_key)` groups 0.

## Data waterfall

| Measure | Before fresh import | Final checkpoint | Change |
| --- | ---: | ---: | ---: |
| jobs | 15,397 | 34,945 | +19,548 |
| source records | 17,099 | 34,278 | +17,179 |
| canonical jobs | 1,861 | 14,166 | +12,305 |
| company summaries | 3,084 | 9,621 | +6,537 |
| exact OPEN | 1,043 | 861 | -182 |
| fs24 LKG | 3,304 | 3,304 | 0 |

The 34,945 jobs value is a partial-fresh checkpoint, not the final source
monitoring baseline.

## Exact OPEN delta

Exact OPEN changed from 1,043 to 861. The set change was 388 removed and 206
added, for a net change of -182.

| Classification | Removed | Added | Net contribution | Evidence |
| --- | ---: | ---: | ---: | --- |
| explicitly closed | 0 | 0 | 0 | no matching rows |
| reasonable deadline expiry | 2 | 0 | -2 | two 2026-07-28 deadlines |
| status parse error | 315 | 0 | -315 | month/day values without a year became UNKNOWN |
| source restricted | 0 | 0 | 0 | WPS/fs24 were retained |
| other | 71 | 206 | +135 | 71 moved to CLOSING_SOON/DUE_TODAY; 199 fresh jobs and 7 existing jobs entered OPEN |

The category net contributions sum to -182. Samples and job IDs are preserved
in `reports/phase1_fresh_open_delta_20260729.json`.

## Tencent zero-result sheets

Sixteen sheets had physical rows greater than zero and no structured jobs:

| Classification | Sheets | Publish eligible | Absence eligible |
| --- | ---: | --- | --- |
| true empty data region | 0 | no | no |
| guidance/non-job | 7 | no | no |
| company-level leads | 1 | no job publish | no |
| extraction mapping error | 0 | no | no |
| damaged capture file | 8 | no | no |

Every captured file passed its recorded SHA-256 check, but eight job-bearing
files contained only empty cells and are therefore damaged captures, not
successful empty Sheets. One non-empty Sheet contains company-level recruitment
leads without a job-title field; its 3,603 stable lead records remain isolated
from atomic jobs. None of the 16 Sheets can drive absence/inactivation. Per-Sheet
IDs, names, physical rows, file rows, hashes, and evidence are preserved in
`reports/phase1_tencent_empty_sheet_classification_20260729.json`.

## Remaining P0/P1

- P0: re-capture the eight Tencent job-bearing Sheets whose validated TSVs
  contain physical rows but only empty cells. They remain quarantined and
  absence-ineligible.
- P0: re-run the complete `xiaolin` snapshot through the fixed pre-write volume
  baseline path. The stored quarantine is a historical false positive; no LKG
  rows were cleared or deactivated.
- P0: install the Mac LaunchAgent after its mode-600 keystore is available and
  attach two signed no-change receipts; live provider authorization and dynamic
  Sheet enumeration remain externally unverified.
- P1: resolve the 315 missing-year deadline values with source-aware year
  inference rather than treating them as exact OPEN.
- P1: complete verified company location evidence; all 9,771 employers are
  currently location-pending, while 9,621 are otherwise public-summary eligible.

Machine-readable evidence:

- `reports/phase1_fresh_p0_checkpoint.json`
- `reports/phase1_fresh_p0_final_baseline.json`
- `reports/phase1_fresh_open_delta_20260729.json`
- `reports/phase1_tencent_empty_sheet_classification_20260729.json`
