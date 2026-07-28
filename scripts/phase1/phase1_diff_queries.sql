-- Phase1 · 导入前后差异查询 (PostgreSQL, 临时库 jobradar_phase1_release_data_test @ 55441)
-- 用法: psql -h 127.0.0.1 -p 55441 -U faymeg -d jobradar_phase1_release_data_test -f phase1_diff_queries.sql
-- 所有查询只读, 不修改数据.

\set ON_ERROR_STOP off
\timing off
\pset pager off

-- ============================================================
-- A. 逐来源差异 (source rows before/after, 新增/更新/未变化/失活候选/明确关闭/因来源不完整而保留/拒绝/失败/警告)
-- ============================================================

-- A.0 导入前基线快照 (各来源 source_status)
CREATE TEMP TABLE IF NOT EXISTS phase1_baseline_source_status AS
SELECT source_id, state, job_count, last_success_at, last_successful_snapshot_at, snapshot_tag
FROM source_status;
SELECT '=== A.0 导入前 source_status 基线 ===' AS info;
SELECT * FROM phase1_baseline_source_status ORDER BY source_id;

-- A.1 导入前各来源 job_source_records 行数
CREATE TEMP TABLE IF NOT EXISTS phase1_baseline_source_rows AS
SELECT source_id, count(*) AS baseline_rows
FROM job_source_records
GROUP BY source_id;
SELECT '=== A.1 导入前 job_source_records 各来源行数 ===' AS info;
SELECT * FROM phase1_baseline_source_rows ORDER BY source_id;

-- A.2 导入后对比 (导入后再运行此段)
-- SELECT source_id,
--        COALESCE(b.baseline_rows, 0) AS before_rows,
--        count(*) AS after_rows,
--        count(*) - COALESCE(b.baseline_rows, 0) AS delta
-- FROM job_source_records j LEFT JOIN phase1_baseline_source_rows b USING(source_id)
-- GROUP BY source_id, b.baseline_rows ORDER BY source_id;

-- A.3 失活候选 (来源中存在但现在 absent 的 source_record_key)
-- SELECT source_id, count(*) AS absence_candidates
-- FROM job_source_records
-- WHERE source_id IN (:source_list)
--   AND is_current = true  -- 假设有 is_current 字段; 实际字段名以 schema 为准
-- GROUP BY source_id;

-- A.4 明确关闭 (deactivated)
-- SELECT source_id, count(*) AS deactivated
-- FROM job_source_records
-- WHERE source_id IN (:source_list)
--   AND status = 'deactivated'
-- GROUP BY source_id;

-- A.5 因来源不完整而保留 (来源 status=unavailable/error 但 last_known_good 保留)
-- SELECT source_id, state, job_count, consecutive_failures
-- FROM source_status
-- WHERE source_id IN (:source_list)
--   AND state IN ('error','unavailable')
-- ORDER BY source_id;

-- A.6 拒绝 (source_rejected audit logs)
-- SELECT detail, count(*) FROM audit_logs
-- WHERE action='source_rejected' AND created_at > :import_start_time
-- GROUP BY detail ORDER BY count(*) DESC;

-- A.7 失败 (source_<status> audit logs)
-- SELECT action, count(*) FROM audit_logs
-- WHERE action LIKE 'source_%' AND created_at > :import_start_time
--   AND action NOT IN ('source_ok','source_complete_success')
-- GROUP BY action ORDER BY count(*) DESC;

-- A.8 警告 (sync_run warnings)
-- SELECT event, detail, count(*) FROM (
--   SELECT event, detail FROM sync_runs WHERE created_at > :import_start_time
-- ) t GROUP BY event, detail ORDER BY count(*) DESC;

-- ============================================================
-- B. 全局差异
-- ============================================================

-- B.0 导入前全局基线
CREATE TEMP TABLE IF NOT EXISTS phase1_baseline_global AS
SELECT
  (SELECT count(*) FROM jobs) AS jobs_total,
  (SELECT count(*) FROM job_source_records) AS job_source_records_total,
  (SELECT count(*) FROM employer_entities) AS employer_entities_total,
  (SELECT count(*) FROM fusion_canonical_jobs) AS fusion_canonical_jobs_total,
  (SELECT count(*) FROM company_public_summaries) AS company_public_summaries_total,
  (SELECT count(*) FROM users) AS users_total,
  (SELECT count(*) FROM source_status) AS source_status_total;
SELECT '=== B.0 导入前全局基线 ===' AS info;
SELECT * FROM phase1_baseline_global;

-- B.1 Hybrid public jobs (来自 hybrid_jobs.py 5 个分类计数)
-- 需要通过 Python 调用 hybrid_jobs._count_* 函数获取; SQL 仅取 jobs 表基础计数
SELECT '=== B.1 jobs 按 deadline_status 分布 ===' AS info;
SELECT deadline_status, count(*) FROM jobs GROUP BY deadline_status ORDER BY count(*) DESC;

-- B.2 duplicate reduction (confirmed_duplicate 不重复公开)
-- SELECT '=== B.2 duplicate reduction ===' AS info;
-- SELECT match_type, count(*) FROM fusion_canonical_jobs GROUP BY match_type ORDER BY count(*) DESC;

-- B.3 信息待补充 / 资格待确认 / 状态待确认 (Hybrid 5 分类)
-- 这些计数需通过 hybrid_jobs.py 的 _count_* 函数获取, SQL 无法直接查询
-- 运行: python3 -c "import hybrid_jobs; print(hybrid_jobs._count_incomplete(), hybrid_jobs._count_unknown_eligibility(), hybrid_jobs._count_closed())"

-- B.4 外键孤儿检查 (必须=0)
SELECT '=== B.4 外键孤儿检查 (必须=0) ===' AS info;
SELECT 'job_source_records.job_id → jobs.job_id' AS check_name,
       count(*) AS orphan_count
FROM job_source_records j LEFT JOIN jobs p ON j.job_id = p.job_id
WHERE p.job_id IS NULL;

-- B.5 业务唯一键重复 (必须=0)
SELECT '=== B.5 jobs.job_id 重复 (必须=0) ===' AS info;
SELECT job_id, count(*) AS dup_count FROM jobs GROUP BY job_id HAVING count(*) > 1 ORDER BY dup_count DESC LIMIT 20;

-- B.6 sync_nonces 当前行数 (防重放)
SELECT '=== B.6 sync_nonces 行数 ===' AS info;
SELECT count(*) AS nonce_count FROM sync_nonces;

-- B.7 source_import_batches 最近批次
SELECT '=== B.7 source_import_batches 最近20条 ===' AS info;
SELECT source_id, import_batch_id, source_filename, expected_rows, actual_rows, imported_at
FROM source_import_batches ORDER BY imported_at DESC LIMIT 20;

-- ============================================================
-- C. 公司和岗位排序前后对比 (导入后再运行)
-- ============================================================
-- C.1 公司公开摘要 (company_public_summaries)
SELECT '=== C.1 company_public_summaries 前50 ===' AS info;
SELECT company_key, left(summary_text, 80) AS summary_preview, summary_source, confidence, generated_at
FROM company_public_summaries ORDER BY confidence DESC, company_key LIMIT 50;

-- C.2 岗位前50 (jobs 按 deadline_status + created_at)
SELECT '=== C.2 jobs 前50 ===' AS info;
SELECT job_id, company, position, location, deadline_status, days_left, created_at
FROM jobs ORDER BY created_at DESC LIMIT 50;
