# SQLite to PostgreSQL Migration Report

- Status: `COMPLETED`
- Mode: `EXECUTE`
- Started: `2026-07-25T21:02:51+00:00`
- Completed: `2026-07-25T21:02:58+00:00`
- Source fingerprint: `e36eb866c65dba58800ef34a046462e756f1b4bfc8b485190f44d0e926381639`
- Source size: `321843200` bytes
- PostgreSQL target: `postgresql://jobradar@127.0.0.1:55433/jobradar_migration_test`

## Tables

| Table | Source | Target | Status |
|---|---:|---:|---|
| `applications` | 0 | 0 | `SKIPPED_COMPLETED` |
| `audit_logs` | 78 | 78 | `SKIPPED_COMPLETED` |
| `company_migration_events` | 20 | 20 | `SKIPPED_COMPLETED` |
| `company_migration_job_baselines` | 0 | 0 | `SKIPPED_COMPLETED` |
| `company_reputations` | 0 | 0 | `SKIPPED_COMPLETED` |
| `company_source_evidence` | 13497 | 13497 | `SKIPPED_COMPLETED` |
| `company_source_registry` | 16 | 16 | `SKIPPED_COMPLETED` |
| `company_verifications` | 0 | 0 | `SKIPPED_COMPLETED` |
| `daily_runs` | 0 | 0 | `SKIPPED_COMPLETED` |
| `data_enrichment_queue` | 229 | 229 | `SKIPPED_COMPLETED` |
| `employer_audience_diff_reports` | 0 | 0 | `SKIPPED_COMPLETED` |
| `employer_entities` | 9771 | 9771 | `SKIPPED_COMPLETED` |
| `employer_merge_evidence` | 0 | 0 | `SKIPPED_COMPLETED` |
| `invites` | 0 | 0 | `SKIPPED_COMPLETED` |
| `job_browse_events` | 4 | 4 | `SKIPPED_COMPLETED` |
| `job_diff_log` | 3328 | 3328 | `SKIPPED_COMPLETED` |
| `job_field_enrichment` | 1853 | 1853 | `SKIPPED_COMPLETED` |
| `job_match_confidence` | 1324 | 1324 | `SKIPPED_COMPLETED` |
| `job_source_occurrences` | 17099 | 17099 | `SKIPPED_COMPLETED` |
| `job_source_records` | 17099 | 17099 | `SKIPPED_COMPLETED` |
| `job_translations` | 1697 | 1697 | `SKIPPED_COMPLETED` |
| `jobs` | 15397 | 15397 | `SKIPPED_COMPLETED` |
| `opening_review_logs` | 14122 | 14122 | `SKIPPED_COMPLETED` |
| `profile_drafts` | 0 | 0 | `SKIPPED_COMPLETED` |
| `rate_limits` | 346 | 346 | `SKIPPED_COMPLETED` |
| `raw_job_source_record` | 17099 | 17099 | `SKIPPED_COMPLETED` |
| `sessions` | 10 | 10 | `SKIPPED_COMPLETED` |
| `source_access_checks` | 8 | 8 | `SKIPPED_COMPLETED` |
| `source_authorization_sessions` | 5 | 5 | `SKIPPED_COMPLETED` |
| `source_company_leads` | 2703 | 2703 | `SKIPPED_COMPLETED` |
| `source_credentials` | 2 | 2 | `SKIPPED_COMPLETED` |
| `source_discovery_candidates` | 11294 | 11294 | `SKIPPED_COMPLETED` |
| `source_import_batch` | 16 | 16 | `SKIPPED_COMPLETED` |
| `source_import_batches` | 16 | 16 | `SKIPPED_COMPLETED` |
| `source_job_absence_streaks` | 0 | 0 | `SKIPPED_COMPLETED` |
| `source_overrides` | 2 | 2 | `SKIPPED_COMPLETED` |
| `source_status` | 26 | 26 | `SKIPPED_COMPLETED` |
| `spreadsheet_source_record_versions` | 17099 | 17099 | `SKIPPED_COMPLETED` |
| `sync_nonces` | 0 | 0 | `SKIPPED_COMPLETED` |
| `sync_runs` | 0 | 0 | `SKIPPED_COMPLETED` |
| `sync_upload_receipts` | 0 | 0 | `SKIPPED_COMPLETED` |
| `system_meta` | 5 | 5 | `SKIPPED_COMPLETED` |
| `user_job_matches` | 15397 | 15397 | `SKIPPED_COMPLETED` |
| `user_profiles` | 3 | 3 | `SKIPPED_COMPLETED` |
| `users` | 4 | 4 | `SKIPPED_COMPLETED` |
| `company_source_assets` | 9771 | 9771 | `SKIPPED_COMPLETED` |
| `company_source_migrations` | 20 | 20 | `SKIPPED_COMPLETED` |
| `company_source_sync_runs` | 111 | 111 | `SKIPPED_COMPLETED` |
| `company_watches` | 1 | 1 | `SKIPPED_COMPLETED` |
| `employer_aliases` | 9771 | 9771 | `SKIPPED_COMPLETED` |
| `employer_audience_migrations` | 60 | 60 | `SKIPPED_COMPLETED` |
| `employer_entity_mapping` | 101 | 101 | `SKIPPED_COMPLETED` |
| `employer_opportunity_scores` | 0 | 0 | `SKIPPED_COMPLETED` |
| `employer_source_mappings` | 16 | 16 | `SKIPPED_COMPLETED` |
| `fusion_canonical_jobs` | 1861 | 1861 | `SKIPPED_COMPLETED` |
| `job_enrichments` | 20 | 20 | `SKIPPED_COMPLETED` |
| `job_graduate_eligibility` | 15397 | 15397 | `SKIPPED_COMPLETED` |
| `job_openings` | 16662 | 16662 | `SKIPPED_COMPLETED` |
| `notification_preferences` | 0 | 0 | `SKIPPED_COMPLETED` |
| `notification_queue` | 0 | 0 | `SKIPPED_COMPLETED` |
| `recommendation_messages` | 0 | 0 | `SKIPPED_COMPLETED` |
| `recruitment_campaigns` | 0 | 0 | `SKIPPED_COMPLETED` |
| `resumes` | 0 | 0 | `SKIPPED_COMPLETED` |
| `source_sync_snapshots` | 27 | 27 | `SKIPPED_COMPLETED` |
| `user_job_feedback` | 0 | 0 | `SKIPPED_COMPLETED` |
| `user_privacy_preferences` | 0 | 0 | `SKIPPED_COMPLETED` |
| `user_recommendation_preferences` | 0 | 0 | `SKIPPED_COMPLETED` |
| `audience_snapshot_counts` | 108 | 108 | `SKIPPED_COMPLETED` |
| `campaign_employers` | 0 | 0 | `SKIPPED_COMPLETED` |
| `campaign_jobs` | 0 | 0 | `SKIPPED_COMPLETED` |
| `company_migration_sources` | 20 | 20 | `SKIPPED_COMPLETED` |
| `company_source_diff_reports` | 27 | 27 | `SKIPPED_COMPLETED` |
| `fusion_source_job_record` | 2549 | 2549 | `SKIPPED_COMPLETED` |
| `job_quality_scores` | 1861 | 1861 | `SKIPPED_COMPLETED` |
| `recruitment_announcements` | 0 | 0 | `SKIPPED_COMPLETED` |
| `resume_job_analyses` | 0 | 0 | `SKIPPED_COMPLETED` |
| `source_job_record_versions` | 1709 | 1709 | `SKIPPED_COMPLETED` |
| `canonical_job_source_links` | 1638 | 1638 | `SKIPPED_COMPLETED` |

## Validation

- Foreign-key orphans: `0`
- Business duplicate groups: `0`
