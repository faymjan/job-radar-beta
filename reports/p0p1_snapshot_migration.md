# SQLite to PostgreSQL Migration Report

- Status: `COMPLETED`
- Mode: `EXECUTE`
- Started: `2026-07-26T23:52:25+00:00`
- Completed: `2026-07-26T23:52:41+00:00`
- Source fingerprint: `bf938dd061f807ad0c9ea08a9101dc6141f4728105fd13e110caf92d2a9921bb`
- Source size: `323350528` bytes
- PostgreSQL target: `postgresql://faymeg@127.0.0.1:55441/jobradar_p0p1_snapshot_test`

## Tables

| Table | Source | Target | Status |
|---|---:|---:|---|
| `applications` | 0 | 0 | `COMPLETED` |
| `audit_logs` | 79 | 79 | `COMPLETED` |
| `company_migration_events` | 20 | 20 | `COMPLETED` |
| `company_migration_job_baselines` | 0 | 0 | `COMPLETED` |
| `company_reputations` | 0 | 0 | `COMPLETED` |
| `company_source_evidence` | 13497 | 13497 | `COMPLETED` |
| `company_source_registry` | 16 | 16 | `COMPLETED` |
| `company_verifications` | 0 | 0 | `COMPLETED` |
| `daily_runs` | 0 | 0 | `COMPLETED` |
| `data_enrichment_queue` | 229 | 229 | `COMPLETED` |
| `employer_audience_diff_reports` | 0 | 0 | `COMPLETED` |
| `employer_entities` | 9771 | 9771 | `COMPLETED` |
| `employer_merge_evidence` | 0 | 0 | `COMPLETED` |
| `field_overrides` | 0 | 0 | `COMPLETED` |
| `invites` | 1 | 1 | `COMPLETED` |
| `job_browse_events` | 10 | 10 | `COMPLETED` |
| `job_diff_log` | 3328 | 3328 | `COMPLETED` |
| `job_field_enrichment` | 1853 | 1853 | `COMPLETED` |
| `job_match_confidence` | 1324 | 1324 | `COMPLETED` |
| `job_source_occurrences` | 17099 | 17099 | `COMPLETED` |
| `job_source_records` | 17099 | 17099 | `COMPLETED` |
| `job_translations` | 1697 | 1697 | `COMPLETED` |
| `jobs` | 15397 | 15397 | `COMPLETED` |
| `opening_review_logs` | 14122 | 14122 | `COMPLETED` |
| `profile_drafts` | 0 | 0 | `COMPLETED` |
| `rate_limits` | 365 | 365 | `COMPLETED` |
| `raw_job_source_record` | 17099 | 17099 | `COMPLETED` |
| `sessions` | 13 | 13 | `COMPLETED` |
| `source_access_checks` | 8 | 8 | `COMPLETED` |
| `source_authorization_sessions` | 5 | 5 | `COMPLETED` |
| `source_company_leads` | 2703 | 2703 | `COMPLETED` |
| `source_credentials` | 2 | 2 | `COMPLETED` |
| `source_discovery_candidates` | 11294 | 11294 | `COMPLETED` |
| `source_import_batch` | 16 | 16 | `COMPLETED` |
| `source_import_batches` | 16 | 16 | `COMPLETED` |
| `source_job_absence_streaks` | 0 | 0 | `COMPLETED` |
| `source_overrides` | 2 | 2 | `COMPLETED` |
| `source_record_conflicts` | 0 | 0 | `COMPLETED` |
| `source_record_current_identities` | 0 | 0 | `COMPLETED` |
| `source_record_revisions` | 0 | 0 | `COMPLETED` |
| `source_status` | 26 | 26 | `COMPLETED` |
| `spreadsheet_source_record_versions` | 17099 | 17099 | `COMPLETED` |
| `sync_clients` | 0 | 0 | `COMPLETED` |
| `sync_job_match_audit` | 0 | 0 | `COMPLETED` |
| `sync_nonces` | 0 | 0 | `COMPLETED` |
| `sync_runs` | 0 | 0 | `COMPLETED` |
| `sync_upload_receipts` | 0 | 0 | `COMPLETED` |
| `system_meta` | 5 | 5 | `COMPLETED` |
| `user_job_matches` | 15397 | 15397 | `COMPLETED` |
| `user_profiles` | 3 | 3 | `COMPLETED` |
| `users` | 5 | 5 | `COMPLETED` |
| `company_source_assets` | 9771 | 9771 | `COMPLETED` |
| `company_source_migrations` | 20 | 20 | `COMPLETED` |
| `company_source_sync_runs` | 111 | 111 | `COMPLETED` |
| `company_watches` | 1 | 1 | `COMPLETED` |
| `employer_aliases` | 9771 | 9771 | `COMPLETED` |
| `employer_audience_migrations` | 60 | 60 | `COMPLETED` |
| `employer_entity_mapping` | 101 | 101 | `COMPLETED` |
| `employer_opportunity_scores` | 0 | 0 | `COMPLETED` |
| `employer_source_mappings` | 16 | 16 | `COMPLETED` |
| `fusion_canonical_jobs` | 1861 | 1861 | `COMPLETED` |
| `job_enrichments` | 20 | 20 | `COMPLETED` |
| `job_graduate_eligibility` | 15397 | 15397 | `COMPLETED` |
| `job_openings` | 16662 | 16662 | `COMPLETED` |
| `notification_preferences` | 0 | 0 | `COMPLETED` |
| `notification_queue` | 0 | 0 | `COMPLETED` |
| `recommendation_messages` | 0 | 0 | `COMPLETED` |
| `recruitment_campaigns` | 0 | 0 | `COMPLETED` |
| `resumes` | 0 | 0 | `COMPLETED` |
| `source_sync_snapshots` | 27 | 27 | `COMPLETED` |
| `sync_upload_receipts_v2` | 0 | 0 | `COMPLETED` |
| `user_job_feedback` | 0 | 0 | `COMPLETED` |
| `user_privacy_preferences` | 0 | 0 | `COMPLETED` |
| `user_recommendation_preferences` | 0 | 0 | `COMPLETED` |
| `audience_snapshot_counts` | 108 | 108 | `COMPLETED` |
| `campaign_employers` | 0 | 0 | `COMPLETED` |
| `campaign_jobs` | 0 | 0 | `COMPLETED` |
| `company_migration_sources` | 20 | 20 | `COMPLETED` |
| `company_source_diff_reports` | 27 | 27 | `COMPLETED` |
| `fusion_source_job_record` | 2549 | 2549 | `COMPLETED` |
| `job_quality_scores` | 1861 | 1861 | `COMPLETED` |
| `recruitment_announcements` | 0 | 0 | `COMPLETED` |
| `resume_job_analyses` | 0 | 0 | `COMPLETED` |
| `source_job_record_versions` | 1709 | 1709 | `COMPLETED` |
| `sync_source_uploads` | 0 | 0 | `COMPLETED` |
| `canonical_job_source_links` | 1638 | 1638 | `COMPLETED` |

## Validation

- Foreign-key orphans: `0`
- Business duplicate groups: `0`
