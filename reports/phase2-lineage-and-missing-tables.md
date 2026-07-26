# JobRadar Phase 二：数据血缘结论 + 86 表逐张分类

_生成时间：2026-07-27 03:29　对象：本地 307M 治理库(78 表) vs 生产 86M 运行库(85 表) vs main schema.sql(86 表定义)_

## 一、核心血缘结论

1. **内容表：本地 307M 是生产 86M 的严格超集**——jobs(15397≥13675)、job_openings(16662≥16601)、job_source_records(17099≥15418)、job_source_occurrences(17099≥15433) 全部 local≥prod；`local_only_count=0`。
2. **差额零误差闭合**：jsr +1681 = 9 ATS 源 1644 + ncss 20 + wps 2 + 旧源增量 15；jobs +1722 = 新源独立 1665 + 旧源 reconcile 组间迁移净 57（新旧源零混合）。
3. **测试污染扫描 = 0**：test 关键词均为真实检测类公司（谱尼/安泰）。
4. **⚠️ 结论修正（I 段新发现）**：生产有 2 张带数据表本地完全缺失——`source_record_revisions`(15461)、`source_record_conflicts`(1)；生产 users 为 2 个真实账号(faymeg superadmin、chowyeeh admin)，本地为 4 个 @local.test dev-seed。
5. **正式基线 = 307M 内容 + 生产用户域/审计表叠加**。schema.sql 已定义全部 86 表，迁移 307M→跑 main 重建表结构，再叠加生产 users/sessions/source_record_revisions/source_record_conflicts 即得真超集。

## 二、迁移取数原则（按分类）

| 类别 | 表数 | 取数来源 |
|---|---|---|
| L-CONTENT | 46 | 内容治理表 → 取 **本地 307M**（正式基线超集） |
| P-USER | 0 | 用户域 → 取 **生产**（真实账号，禁被 dev-seed 覆盖） |
| P-AUDIT | 2 | 审计/溯源 → 取 **生产**（本地无此历史，须叠加） |
| P-ONLY-DATA | 0 | 生产独有 → 取 **生产** |
| L-USER-INVALID | 6 | 本地 dev-seed 衍生 → **丢弃**，用生产或 app 重算 |
| EMPTY-SHELL | 31 | 两边皆空 → 仅建表结构 |
| REVIEW | 0 | 需人工复核 |

## 三、86 表逐张分类明细

| 表 | local | prod | 类别 | 处理 |
|---|---|---|---|---|
| source_record_conflicts | — | 1 | P-AUDIT | 生产审计/溯源：本地无此历史，须从生产叠加保留 |
| source_record_revisions | — | 15461 | P-AUDIT | 生产审计/溯源：本地无此历史，须从生产叠加保留 |
| audience_snapshot_counts | 108 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| audit_logs | 78 | 6 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| canonical_job_source_links | 1638 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| company_migration_events | 20 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| company_migration_sources | 20 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| company_source_assets | 9771 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| company_source_diff_reports | 27 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| company_source_evidence | 13497 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| company_source_migrations | 20 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| company_source_registry | 16 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| company_source_sync_runs | 111 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| data_enrichment_queue | 229 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| employer_aliases | 9771 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| employer_audience_migrations | 60 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| employer_entities | 9771 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| employer_entity_mapping | 101 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| employer_source_mappings | 16 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| fusion_canonical_jobs | 1861 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| fusion_source_job_record | 2549 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| job_diff_log | 3328 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| job_enrichments | 20 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| job_field_enrichment | 1853 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| job_graduate_eligibility | 15397 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| job_match_confidence | 1324 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| job_openings | 16662 | 16601 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| job_quality_scores | 1861 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| job_source_occurrences | 17099 | 15433 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| job_source_records | 17099 | 15418 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| job_translations | 1697 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| jobs | 15397 | 13675 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| opening_review_logs | 14122 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| rate_limits | 352 | 65 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| raw_job_source_record | 17099 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| source_access_checks | 8 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| source_authorization_sessions | 5 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| source_company_leads | 2703 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| source_credentials | 2 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| source_discovery_candidates | 11294 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| source_import_batch | 16 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| source_import_batches | 16 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| source_job_record_versions | 1709 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| source_overrides | 2 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| source_status | 26 | 10 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| source_sync_snapshots | 27 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| spreadsheet_source_record_versions | 17099 | 0 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| system_meta | 5 | 5 | L-CONTENT | 内容治理表：本地=正式基线(超集) |
| company_watches | 1 | 0 | L-USER-INVALID | 本地dev-seed用户衍生，对真实用户无意义→改用生产/由app重算 |
| job_browse_events | 5 | 0 | L-USER-INVALID | 本地dev-seed用户衍生，对真实用户无意义→改用生产/由app重算 |
| sessions | 11 | 6 | L-USER-INVALID | 本地dev-seed用户衍生，对真实用户无意义→改用生产/由app重算 |
| user_job_matches | 15397 | 0 | L-USER-INVALID | 本地dev-seed用户衍生，对真实用户无意义→改用生产/由app重算 |
| user_profiles | 3 | 0 | L-USER-INVALID | 本地dev-seed用户衍生，对真实用户无意义→改用生产/由app重算 |
| users | 4 | 2 | L-USER-INVALID | 本地dev-seed用户衍生，对真实用户无意义→改用生产/由app重算 |
| applications | 0 | 0 | EMPTY-SHELL | 两边皆空：仅建表结构 |
| campaign_employers | 0 | 0 | EMPTY-SHELL | 两边皆空：仅建表结构 |
| campaign_jobs | 0 | 0 | EMPTY-SHELL | 两边皆空：仅建表结构 |
| company_migration_job_baselines | 0 | 0 | EMPTY-SHELL | 两边皆空：仅建表结构 |
| company_reputations | 0 | 0 | EMPTY-SHELL | 两边皆空：仅建表结构 |
| company_verifications | 0 | 0 | EMPTY-SHELL | 两边皆空：仅建表结构 |
| daily_runs | 0 | 0 | EMPTY-SHELL | 两边皆空：仅建表结构 |
| employer_audience_diff_reports | 0 | 0 | EMPTY-SHELL | 两边皆空：仅建表结构 |
| employer_merge_evidence | 0 | 0 | EMPTY-SHELL | 两边皆空：仅建表结构 |
| employer_opportunity_scores | 0 | 0 | EMPTY-SHELL | 两边皆空：仅建表结构 |
| field_overrides | — | 0 | EMPTY-SHELL | 两边皆空：仅建表结构 |
| invites | 0 | 0 | EMPTY-SHELL | 两边皆空：仅建表结构 |
| notification_preferences | 0 | 0 | EMPTY-SHELL | 两边皆空：仅建表结构 |
| notification_queue | 0 | 0 | EMPTY-SHELL | 两边皆空：仅建表结构 |
| profile_drafts | 0 | 0 | EMPTY-SHELL | 两边皆空：仅建表结构 |
| recommendation_messages | 0 | 0 | EMPTY-SHELL | 两边皆空：仅建表结构 |
| recruitment_announcements | 0 | 0 | EMPTY-SHELL | 两边皆空：仅建表结构 |
| recruitment_campaigns | 0 | 0 | EMPTY-SHELL | 两边皆空：仅建表结构 |
| resume_job_analyses | 0 | 0 | EMPTY-SHELL | 两边皆空：仅建表结构 |
| resumes | 0 | 0 | EMPTY-SHELL | 两边皆空：仅建表结构 |
| source_job_absence_streaks | 0 | 0 | EMPTY-SHELL | 两边皆空：仅建表结构 |
| sync_clients | — | 0 | EMPTY-SHELL | 两边皆空：仅建表结构 |
| sync_job_match_audit | — | 0 | EMPTY-SHELL | 两边皆空：仅建表结构 |
| sync_nonces | 0 | 0 | EMPTY-SHELL | 两边皆空：仅建表结构 |
| sync_runs | 0 | 0 | EMPTY-SHELL | 两边皆空：仅建表结构 |
| sync_source_uploads | — | 0 | EMPTY-SHELL | 两边皆空：仅建表结构 |
| sync_upload_receipts | 0 | 0 | EMPTY-SHELL | 两边皆空：仅建表结构 |
| sync_upload_receipts_v2 | — | 0 | EMPTY-SHELL | 两边皆空：仅建表结构 |
| user_job_feedback | 0 | 0 | EMPTY-SHELL | 两边皆空：仅建表结构 |
| user_privacy_preferences | 0 | 0 | EMPTY-SHELL | 两边皆空：仅建表结构 |
| user_recommendation_preferences | 0 | 0 | EMPTY-SHELL | 两边皆空：仅建表结构 |