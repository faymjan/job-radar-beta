-- ============================================================
-- JobRadar 生产只读排查：$UUID 公司名公开展示
-- 目标库：jobradar（生产 PostgreSQL，宿主机 127.0.0.1:15432）
-- ⚠️ 本脚本 100% 只读：不 INSERT/UPDATE/DELETE、不建表、不锁、不改名。
--    纯 SELECT + \echo 分节标记，供 AI 逐节解析。
--
-- 运行方式（任选你 X1 侦察用的连接；heredoc 用 'SQL' 引号防 $ 被 shell 展开）：
--   cat > /tmp/jr_dollar_invest.sql <<'SQL'
--   <本文件全部内容>
--   SQL
--   sudo -u postgres psql -d jobradar -f /tmp/jr_dollar_invest.sql
--   或： psql -h 127.0.0.1 -p 15432 -U jobradar -d jobradar -f /tmp/jr_dollar_invest.sql
-- ============================================================

\echo ===Q1_DOLLAR_COUNT===
SELECT
  (SELECT COUNT(*) FROM employer_entities)                                       AS total_entities,
  (SELECT COUNT(*) FROM employer_entities WHERE canonical_name LIKE '$%')        AS name_like_dollar,
  (SELECT COUNT(*) FROM employer_entities WHERE canonical_name ~ E'^\\$')         AS name_starts_dollar,
  (SELECT COUNT(*) FROM employer_entities WHERE canonical_name ~ E'^\\$[0-9a-fA-F-]{8,}') AS name_dollar_uuid_like;

\echo ===Q2_PUBLIC_DOLLAR===
-- 公开展示的 $ 实体（列表 API 仅返回 ACTIVE + MAPPED）
SELECT COUNT(*) AS public_dollar_entities
FROM employer_entities e
WHERE e.employer_status='ACTIVE' AND e.mapping_status='MAPPED'
  AND e.canonical_name ~ E'^\\$';

\echo ===Q2B_PUBLIC_DOLLAR_JOBCOUNT===
-- 复刻 API 的 active_job_count（依赖 PG 函数 company_key；若本节约错说明该函数不在 DB，可忽略）
WITH dollar_entities AS (
  SELECT employer_id FROM employer_entities
  WHERE employer_status='ACTIVE' AND mapping_status='MAPPED' AND canonical_name ~ E'^\\$'
),
agg AS (
  SELECT company_key(company) AS employer_id,
         COUNT(*) AS active_job_count
  FROM jobs
  WHERE TRIM(COALESCE(company,''))<>''
    AND company<>'企业未公开'
    AND COALESCE(deadline_status,'UNKNOWN') NOT IN ('EXPIRED','OFFICIAL_CLOSED')
  GROUP BY company_key(company)
)
SELECT
  COUNT(*) AS public_dollar,
  SUM(CASE WHEN COALESCE(a.active_job_count,0)=0 THEN 1 ELSE 0 END) AS with_zero_active_jobs,
  SUM(CASE WHEN COALESCE(a.active_job_count,0)>0 THEN 1 ELSE 0 END) AS with_active_jobs
FROM dollar_entities d
LEFT JOIN agg a ON a.employer_id=d.employer_id;

\echo ===Q3A_SAMPLE_DOLLAR_ENTITIES===
SELECT employer_id, canonical_name, entity_type, mapping_status, employer_status,
       industry, province, city, created_at
FROM employer_entities
WHERE employer_status='ACTIVE' AND mapping_status='MAPPED' AND canonical_name ~ E'^\\$'
ORDER BY employer_id
LIMIT 12;

\echo ===Q3B_PATTERN_NAME_VS_ID===
-- canonical_name 是否就是 '$' + employer_id（典型的合成占位写法）
SELECT employer_id, canonical_name,
       CASE WHEN canonical_name = '$'||employer_id THEN 'name_eq_dollar_id'
            ELSE 'other' END AS pattern
FROM employer_entities
WHERE canonical_name ~ E'^\\$'
ORDER BY employer_id
LIMIT 12;

\echo ===Q3C_ALIASES_FOR_DOLLAR===
-- 真实公司名是否保留在别名层
SELECT e.employer_id, e.canonical_name, a.alias_name, a.alias_type,
       a.normalized_alias, a.mapping_status
FROM employer_entities e
LEFT JOIN employer_aliases a ON a.employer_id=e.employer_id
WHERE e.employer_status='ACTIVE' AND e.mapping_status='MAPPED' AND e.canonical_name ~ E'^\\$'
ORDER BY e.employer_id
LIMIT 24;

\echo ===Q3C2_ALIAS_RECOVERY===
-- 多少 $ 实体能从别名恢复到真实名
SELECT
  COUNT(DISTINCT e.employer_id) AS dollar_entities,
  COUNT(DISTINCT a.employer_id) FILTER (WHERE a.alias_name IS NOT NULL AND a.alias_name NOT LIKE '$%')
    AS with_real_alias
FROM employer_entities e
LEFT JOIN employer_aliases a ON a.employer_id=e.employer_id
WHERE e.canonical_name ~ E'^\\$';

\echo ===Q3D_SOURCE_ASSETS===
-- 同源资产是否有真实公司名
SELECT e.employer_id, e.canonical_name, s.company_name AS asset_name,
       s.identity_status, s.official_source_status, s.evidence_url_count, s.candidate_count
FROM employer_entities e
LEFT JOIN company_source_assets s ON s.company_id=e.employer_id
WHERE e.employer_status='ACTIVE' AND e.mapping_status='MAPPED' AND e.canonical_name ~ E'^\\$'
ORDER BY e.employer_id
LIMIT 24;

\echo ===Q3D2_ASSET_RECOVERY==
-- 多少 $ 实体能从 source_assets 恢复到真实名
SELECT
  COUNT(DISTINCT e.employer_id) AS dollar_entities,
  COUNT(DISTINCT s.company_id) FILTER (WHERE s.company_name IS NOT NULL AND s.company_name NOT LIKE '$%')
    AS with_real_asset_name
FROM employer_entities e
LEFT JOIN company_source_assets s ON s.company_id=e.employer_id
WHERE e.canonical_name ~ E'^\\$';

\echo ===Q3E_SOURCE_EVIDENCE===
-- 证据层记录的真实公司名 + 来源 URL（抽样追踪）
SELECT e.employer_id, ev.company_name AS evidence_name, ev.evidence_domain,
       ev.detected_ats_type, ev.confidence, ev.evidence_url
FROM employer_entities e
LEFT JOIN company_source_evidence ev ON ev.company_id=e.employer_id
WHERE e.employer_status='ACTIVE' AND e.mapping_status='MAPPED' AND e.canonical_name ~ E'^\\$'
ORDER BY e.employer_id
LIMIT 24;

\echo ===Q4_UPSTREAM_DOLLAR===
-- 占位名是否在上游（source_assets / source_evidence）也存在？
SELECT
  (SELECT COUNT(*) FROM company_source_assets    WHERE company_name ~ E'^\\$') AS assets_dollar,
  (SELECT COUNT(*) FROM company_source_evidence  WHERE company_name ~ E'^\\$') AS evidence_dollar,
  (SELECT COUNT(*) FROM employer_entities        WHERE canonical_name ~ E'^\\$') AS entity_dollar;

\echo ===Q4B_ENTITY_TYPE_DIST===
SELECT entity_type, COUNT(*) AS n
FROM employer_entities
WHERE canonical_name ~ E'^\\$'
GROUP BY entity_type ORDER BY n DESC;

\echo ===Q5_COMPANY_KEY_FUNC==
-- 确认 company_key() 是否为库内 PG 函数（Q2B 依赖）
SELECT proname, pronargs, prolang::regnamespace AS lang
FROM pg_proc WHERE proname='company_key';
