# SQLite to PostgreSQL Migration Report

- Status: `DRY_RUN_OK`
- Mode: `DRY_RUN`
- Started: `2026-07-25T20:45:44+00:00`
- Completed: ``
- Source fingerprint: `e36eb866c65dba58800ef34a046462e756f1b4bfc8b485190f44d0e926381639`
- Source size: `321843200` bytes
- PostgreSQL target: `postgresql://jobradar@127.0.0.1:55433/jobradar_migration_test`

## Tables

| Table | Source | Target | Status |
|---|---:|---:|---|
| `applications` | 0 | 0 | `PREFLIGHT` |
| `audit_logs` | 78 | 0 | `PREFLIGHT` |
| `company_migration_events` | 20 | 0 | `PREFLIGHT` |
| `company_migration_job_baselines` | 0 | 0 | `PREFLIGHT` |
| `company_reputations` | 0 | 0 | `PREFLIGHT` |
| `company_source_evidence` | 13497 | 0 | `PREFLIGHT` |
| `company_source_registry` | 16 | 0 | `PREFLIGHT` |
| `company_verifications` | 0 | 0 | `PREFLIGHT` |
| `daily_runs` | 0 | 0 | `PREFLIGHT` |
| `data_enrichment_queue` | 229 | 0 | `PREFLIGHT` |
| `employer_audience_diff_reports` | 0 | 0 | `PREFLIGHT` |
| `employer_entities` | 9771 | 0 | `PREFLIGHT` |
| `employer_merge_evidence` | 0 | 0 | `PREFLIGHT` |
| `invites` | 0 | 0 | `PREFLIGHT` |
| `job_browse_events` | 4 | 0 | `PREFLIGHT` |
| `job_diff_log` | 3328 | 0 | `PREFLIGHT` |
| `job_field_enrichment` | 1853 | 0 | `PREFLIGHT` |
| `job_match_confidence` | 1324 | 0 | `PREFLIGHT` |
| `job_source_occurrences` | 17099 | 0 | `PREFLIGHT` |
| `job_source_records` | 17099 | 0 | `PREFLIGHT` |
| `job_translations` | 1697 | 0 | `PREFLIGHT` |
| `jobs` | 15397 | 0 | `PREFLIGHT` |
| `opening_review_logs` | 14122 | 0 | `PREFLIGHT` |
| `profile_drafts` | 0 | 0 | `PREFLIGHT` |
| `rate_limits` | 346 | 0 | `PREFLIGHT` |
| `raw_job_source_record` | 17099 | 0 | `PREFLIGHT` |
| `sessions` | 10 | 0 | `PREFLIGHT` |
| `source_access_checks` | 8 | 0 | `PREFLIGHT` |
| `source_authorization_sessions` | 5 | 0 | `PREFLIGHT` |
| `source_company_leads` | 2703 | 0 | `PREFLIGHT` |
| `source_credentials` | 2 | 0 | `PREFLIGHT` |
| `source_discovery_candidates` | 11294 | 0 | `PREFLIGHT` |
| `source_import_batch` | 16 | 0 | `PREFLIGHT` |
| `source_import_batches` | 16 | 0 | `PREFLIGHT` |
| `source_job_absence_streaks` | 0 | 0 | `PREFLIGHT` |
| `source_overrides` | 2 | 0 | `PREFLIGHT` |
| `source_status` | 26 | 0 | `PREFLIGHT` |
| `spreadsheet_source_record_versions` | 17099 | 0 | `PREFLIGHT` |
| `sync_nonces` | 0 | 0 | `PREFLIGHT` |
| `sync_runs` | 0 | 0 | `PREFLIGHT` |
| `sync_upload_receipts` | 0 | 0 | `PREFLIGHT` |
| `system_meta` | 5 | 0 | `PREFLIGHT` |
| `user_job_matches` | 15397 | 0 | `PREFLIGHT` |
| `user_profiles` | 3 | 0 | `PREFLIGHT` |
| `users` | 4 | 0 | `PREFLIGHT` |
| `company_source_assets` | 9771 | 0 | `PREFLIGHT` |
| `company_source_migrations` | 20 | 0 | `PREFLIGHT` |
| `company_source_sync_runs` | 111 | 0 | `PREFLIGHT` |
| `company_watches` | 1 | 0 | `PREFLIGHT` |
| `employer_aliases` | 9771 | 0 | `PREFLIGHT` |
| `employer_audience_migrations` | 60 | 0 | `PREFLIGHT` |
| `employer_entity_mapping` | 101 | 0 | `PREFLIGHT` |
| `employer_opportunity_scores` | 0 | 0 | `PREFLIGHT` |
| `employer_source_mappings` | 16 | 0 | `PREFLIGHT` |
| `fusion_canonical_jobs` | 1861 | 0 | `PREFLIGHT` |
| `job_enrichments` | 20 | 0 | `PREFLIGHT` |
| `job_graduate_eligibility` | 15397 | 0 | `PREFLIGHT` |
| `job_openings` | 16662 | 0 | `PREFLIGHT` |
| `notification_preferences` | 0 | 0 | `PREFLIGHT` |
| `notification_queue` | 0 | 0 | `PREFLIGHT` |
| `recommendation_messages` | 0 | 0 | `PREFLIGHT` |
| `recruitment_campaigns` | 0 | 0 | `PREFLIGHT` |
| `resumes` | 0 | 0 | `PREFLIGHT` |
| `source_sync_snapshots` | 27 | 0 | `PREFLIGHT` |
| `user_job_feedback` | 0 | 0 | `PREFLIGHT` |
| `user_privacy_preferences` | 0 | 0 | `PREFLIGHT` |
| `user_recommendation_preferences` | 0 | 0 | `PREFLIGHT` |
| `audience_snapshot_counts` | 108 | 0 | `PREFLIGHT` |
| `campaign_employers` | 0 | 0 | `PREFLIGHT` |
| `campaign_jobs` | 0 | 0 | `PREFLIGHT` |
| `company_migration_sources` | 20 | 0 | `PREFLIGHT` |
| `company_source_diff_reports` | 27 | 0 | `PREFLIGHT` |
| `fusion_source_job_record` | 2549 | 0 | `PREFLIGHT` |
| `job_quality_scores` | 1861 | 0 | `PREFLIGHT` |
| `recruitment_announcements` | 0 | 0 | `PREFLIGHT` |
| `resume_job_analyses` | 0 | 0 | `PREFLIGHT` |
| `source_job_record_versions` | 1709 | 0 | `PREFLIGHT` |
| `canonical_job_source_links` | 1638 | 0 | `PREFLIGHT` |

## Validation

- Foreign-key orphans: `not run`
- Business duplicate groups: `not run`
