# CURRENT_DATA_FLOW_AUDIT

Audit date: 2026-08-14. Scope: the canonical working copy at
`/Users/faymeg/Projects/job-radar-beta`. This audit describes the repository
before daily pipeline enablement. It does not authorize a production migration
or data write.

## Current sources and scan entrypoints

JobRadar currently has three ingestion families:

1. Login-gated document exports. `client_sync/sync_client.py` reads locally
   exported Tencent/WPS/Feishu snapshots through `app/collectors/`, signs them,
   and uploads them to `/api/sync/upload`. `app/tasks.py::process_client_snapshot`
   validates and publishes these snapshots. A failed/unavailable source is
   already protected from absence and closure.
2. Verified public ATS sources. `company_source_registry` is the scheduling
   authority. `app/source_orchestrator.py` materializes Greenhouse, Lever,
   Ashby, Workday, SmartRecruiters and Workable feeds and calls parsers in
   `app/ats_sources.py`. The legacy `sync_feed` path can write `jobs` directly;
   it is retained for compatibility but is not the new daily release path.
3. Registered official/document sources. `app/official_sources.py`,
   `app/source_monitor.py`, and `app/source_registry.py` preserve source health,
   immutable sheet/source snapshots and last-known-good state.

Current CLI entrypoints include `collect`, `sync-cron`, `monitor-ats`,
`monitor-company-sources`, `monitor-official`, `monitor-public-documents`, and
`monitor-document-sources`. They are not aliases for the new four-stage daily
release CLI.

## Data relationships

- `jobs` is the shared serving/canonical compatibility table. It retains stable
  public job IDs, source-owned fields, deadline state and `job_version`.
- `job_source_records` stores the current raw/source view for each source and
  canonical job. `source_record_current_identities` preserves every stable
  `(source_id, source_record_key)` identity, including sibling records that
  resolve to one canonical job.
- `job_source_occurrences` stores active/last-seen source occurrence state.
  `source_job_absence_streaks` advances only on complete, healthy snapshots.
- `source_sync_snapshots` and `source_job_record_versions` already form an
  immutable official-source shadow history. Only `COMPLETE_SUCCESS` may become
  last-known-good; partial, failed, empty-suspicious and sharp-drop snapshots
  are quarantined.
- `fusion_canonical_jobs` and `fusion_source_job_record` are the frozen
  catalog/merge governance assets. `app/hybrid_jobs.py` overlays confirmed
  canonical fields at read time while retaining production `jobs.job_id`.
- `employer_entities`, `employer_aliases`, `employer_source_mappings`,
  `recruiting_organizations`, `job_subject_assignments`, company verification
  and field override tables own governed company/recruitment-subject identity.
  Daily scanning must not rebuild or silently rewrite these assets.

## Current identity and deduplication

`store.stable_source_record_key` prefers source-native record/job/requisition
IDs and permanent row IDs. `source_record_current_identities` is the durable
source-local identity map. Cross-source exact matching can use requisition IDs
or canonical URLs. Existing high-confidence catalog matching also has richer
company/title/location/body signals; the daily pipeline deliberately does not
use title/company alone to merge newly scanned siblings.

`store.canonical_job_url` removes known tracking parameters, normalizes scheme,
host and path, and now sorts remaining query pairs. The shared source-key helper
now uses canonical URL after native IDs and before its legacy derived-job/fallback
fingerprint. Therefore tracking changes and query ordering do not create new
source identities. A URL slug-only move is rebound only when the same source has
one unique prior record with every other semantic field identical; ambiguity is
`NEEDS_REVIEW`, not title/company deduplication.

## Status and closure

The serving job status is primarily `jobs.deadline_status`:
`OPEN`, `CLOSING_SOON`, `DUE_TODAY`, `ROLLING`, `UNKNOWN`, `EXPIRED`, or
`OFFICIAL_CLOSED`. Source occurrence activity is independent. Existing source
logic already protects failures and quarantined drops, and requires a
configurable number of complete successful absences before occurrence
deactivation. The new release layer adds explicit `NEW`, `UPDATED`,
`UNCHANGED`, `CLOSED`, `REOPENED`, `FETCH_FAILED`, `INVALID`, and
`NEEDS_REVIEW` events without equating fetch failure to closure.

## Public projection and counts

The 48,447 public-job fact is produced by `_opportunity_cte(hybrid=True)`:
publishable direct `jobs`, verified/structured `job_openings`, migration
visibility rules, confirmed fusion overlay and v0026 subject assignment. It is
not a separately maintained full rebuild table.

Public companies are `employer_entities` filtered by governed identity/quality
rules and joined to `company_job_aggregates`, which counts the exact same public
opportunity projection. Company detail and company list therefore share the
same `public_job_count`. `company_public_summaries` is a derived textual cache;
the daily updater refreshes only affected company IDs.

Catalog/filter/list caches are process-local and generation bound.
`system_meta.catalog_data_generation` is the exact invalidation cursor. Public
reference maps are preloaded at process start; a future hot updater service
integration must notify the application process to refresh them after apply,
or allow the normal bounded restart/reload procedure for the JobRadar service
only. The updater itself never restarts services.

## Matches

`user_job_matches` is keyed by `(user_id, job_id)` and records the job/profile/
preference/model versions used by `scoring.py`. Full profile scoring currently
reads all jobs, but the new updater directly scores only affected job IDs for
active users with profiles. Closed jobs are rescored as ineligible; no full
match-table rebuild is performed.

## Field ownership

Scanner-owned fields: position/title, location, requirements/description,
application URL, deadline source values, recruiting status, batch/cohort,
education/major requirement, employment type/category, source job/requisition
identity, canonical source URL, first/last seen,
occurrence activity, scan health and raw source evidence.

Human-governed fields: canonical employer and alias mapping, recruiting
organization and display subject, industry/company nature when verified,
enterprise nature, manual field overrides, merge membership, public-quality
status, review decisions and source authorization. The daily updater preserves
these fields. A source company conflict, missing canonical binding, unsafe
UUID/`opt`/`company_key` name, or ambiguous identity becomes an append-only
`data_release_review_items` record and is not published.

## Frozen one-time tools

The catalog bundle/sync/merge/rebuild scripts, source migration CLI, data fusion
backfills, company-organization local write, phase1 frozen imports and
`rebuild_rehearsal_user_matches.py` are historical governance/rehearsal tools.
They are not scheduled by the daily pipeline and must not be renamed or wrapped
as a daily job.

## Incremental boundary

The reusable boundary is: existing registry and parsers for scan, existing
stable source identity/canonical URL functions for normalization, existing
source evidence tables and `jobs` upsert for bounded apply, existing scoring
for affected jobs, existing company projection SQL for affected summaries, and
the catalog generation key for invalidation. The missing control plane was an
immutable approved release, checksum/chain verification, production ledger and
one transactional updater; v0027 adds only those controls.
