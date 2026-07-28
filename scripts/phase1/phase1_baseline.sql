-- Phase1 · 导入前完整基线快照 (PostgreSQL, 临时库 jobradar_phase1_release_data_test @ 55441)
-- 用法: psql -h 127.0.0.1 -p 55441 -U faymeg -d jobradar_phase1_release_data_test -f phase1_baseline.sql
-- 目的: 在 11 来源导入前记录完整基线, 供导入后差异对比

\set ON_ERROR_STOP off
\timing off
\pset pager off

\echo '=== Phase1 导入前完整基线 ==='
\echo ''

-- 1. 全局表行数
\echo '--- 1. 全局关键表行数 ---'
SELECT 'jobs' AS table_name, count(*) AS row_count FROM jobs
UNION ALL SELECT 'job_source_records', count(*) FROM job_source_records
UNION ALL SELECT 'employer_entities', count(*) FROM employer_entities
UNION ALL SELECT 'fusion_canonical_jobs', count(*) FROM fusion_canonical_jobs
UNION ALL SELECT 'company_public_summaries', count(*) FROM company_public_summaries
UNION ALL SELECT 'users', count(*) FROM users
UNION ALL SELECT 'source_status', count(*) FROM source_status
UNION ALL SELECT 'sync_nonces', count(*) FROM sync_nonces
UNION ALL SELECT 'source_import_batches', count(*) FROM source_import_batches
UNION ALL SELECT 'job_source_occurrences', count(*) FROM job_source_occurrences
UNION ALL SELECT 'source_company_leads', count(*) FROM source_company_leads
UNION ALL SELECT 'employer_aliases', count(*) FROM employer_aliases
UNION ALL SELECT 'company_source_registry', count(*) FROM company_source_registry
UNION ALL SELECT 'company_source_assets', count(*) FROM company_source_assets
UNION ALL SELECT 'audit_logs', count(*) FROM audit_logs
UNION ALL SELECT 'sync_runs', count(*) FROM sync_runs
ORDER BY table_name;

-- 2. source_status 完整内容 (last_known_good 承载)
\echo ''
\echo '--- 2. source_status 完整内容 (last_known_good) ---'
SELECT source_id, state, capability, last_success_at, last_successful_snapshot_at,
       consecutive_failures, job_count, snapshot_tag, updated_at
FROM source_status ORDER BY source_id;

-- 3. job_source_records 各来源行数
\echo ''
\echo '--- 3. job_source_records 各来源行数 ---'
SELECT source_id, count(*) AS rows FROM job_source_records GROUP BY source_id ORDER BY source_id;

-- 4. jobs 按 deadline_status 分布
\echo ''
\echo '--- 4. jobs 按 deadline_status 分布 ---'
SELECT deadline_status, count(*) FROM jobs GROUP BY deadline_status ORDER BY count(*) DESC;

-- 5. jobs 按 batch 分布
\echo ''
\echo '--- 5. jobs 按 batch 分布 (前20) ---'
SELECT COALESCE(batch, '') AS batch, count(*) FROM jobs GROUP BY batch ORDER BY count(*) DESC LIMIT 20;

-- 6. jobs 按 jiebie_years 分布
\echo ''
\echo '--- 6. jobs 含 jiebie_years 的分布 ---'
SELECT jsonb_array_elements_text(jiebie_years::jsonb) AS jiebie_year, count(*)
FROM jobs WHERE jiebie_years IS NOT NULL AND jiebie_years != '[]'
GROUP BY jiebie_year ORDER BY jiebie_year;

-- 7. employer_entities 按 industry 分布 (前20)
\echo ''
\echo '--- 7. employer_entities 按 industry 分布 (前20) ---'
SELECT COALESCE(industry, '') AS industry, count(*) FROM employer_entities
GROUP BY industry ORDER BY count(*) DESC LIMIT 20;

-- 8. company_public_summaries 按 summary_source 分布
\echo ''
\echo '--- 8. company_public_summaries 按 summary_source 分布 ---'
SELECT summary_source, count(*) FROM company_public_summaries
GROUP BY summary_source ORDER BY count(*) DESC;

-- 9. 外键孤儿检查 (必须=0)
\echo ''
\echo '--- 9. 外键孤儿检查 (必须=0) ---'
SELECT 'job_source_records.job_id → jobs.job_id' AS check_name, count(*) AS orphan_count
FROM job_source_records j LEFT JOIN jobs p ON j.job_id = p.job_id
WHERE p.job_id IS NULL;

-- 10. 业务唯一键重复 (必须=0)
\echo ''
\echo '--- 10. jobs.job_id 重复 (必须=0, 显示前10) ---'
SELECT job_id, count(*) AS dup_count FROM jobs GROUP BY job_id HAVING count(*) > 1
ORDER BY dup_count DESC LIMIT 10;

-- 11. company_public_summaries 前50 (公司排序基线)
\echo ''
\echo '--- 11. company_public_summaries 前50 (按 confidence DESC) ---'
SELECT company_key, left(summary_text, 60) AS summary_preview, summary_source,
       confidence, generated_at
FROM company_public_summaries ORDER BY confidence DESC, company_key LIMIT 50;

-- 12. jobs 前50 (岗位排序基线, 按 created_at DESC)
\echo ''
\echo '--- 12. jobs 前50 (按 created_at DESC) ---'
SELECT job_id, company, position, location, deadline_status, days_left, created_at
FROM jobs ORDER BY created_at DESC LIMIT 50;

-- 13. schema_migrations 当前版本
\echo ''
\echo '--- 13. schema_migrations 当前版本 ---'
SELECT name, version, applied_at FROM schema_migrations ORDER BY version DESC;

\echo ''
\echo '=== Phase1 导入前基线记录完成 ==='
