-- job-radar-beta v4.1.1 · SQLite 单容器版 schema
-- 设计: 共享岗位池(jobs) + 按 user_id 严格隔离(用户/画像/匹配/投递/会话/审计)。
-- 不宣称 PostgreSQL / RLS; 本版本即 SQLite 单文件库。
-- v4.1.1 变更:
--   * source_status.state 改为诚实四态: baseline_loaded / live_ok / unavailable / error
--   * 新增 capability(direct / client_sync / unavailable) 与 last_successful_snapshot_at
--   * 新增 job_source_occurrences(来源级出现轨迹, 支撑单来源消失不关岗)
--   * applications 增加 updated_at 与更多状态(想投/已投递/笔试/面试/Offer/拒绝/暂不考虑)
--   * 投递状态枚举扩展

PRAGMA foreign_keys=ON;

-- 系统元信息(版本标记等)
CREATE TABLE IF NOT EXISTS system_meta (
  key   TEXT PRIMARY KEY,
  value TEXT
);

-- 登录用户招聘列表遍历轨迹；只存筛选指纹和页码，不存查询内容。
-- 用于阻止短时间连续批量翻页抓取，7 天后由写入逻辑自动清理。
CREATE TABLE IF NOT EXISTS job_browse_events (
  user_id     TEXT NOT NULL,
  scope       TEXT NOT NULL,
  filter_hash TEXT NOT NULL,
  page        INTEGER NOT NULL,
  page_size   INTEGER NOT NULL,
  created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_job_browse_user_time ON job_browse_events(user_id, created_at);

-- 一次性邀请(首批账号创建用; 不硬编码 Alice/Bob/Carol)
CREATE TABLE IF NOT EXISTS invites (
  invite_code   TEXT PRIMARY KEY,
  email         TEXT NOT NULL,
  created_at    TEXT NOT NULL,
  redeemed_at   TEXT,
  redeemed_by   TEXT
);

-- 用户(账号隔离根)
CREATE TABLE IF NOT EXISTS users (
  user_id        TEXT PRIMARY KEY,
  email          TEXT UNIQUE NOT NULL,
  display_name   TEXT,
  role           TEXT NOT NULL DEFAULT 'user',   -- user / operator / admin
  membership_tier TEXT NOT NULL DEFAULT 'free',  -- free / vip（与管理角色分离）
  membership_expires_at TEXT,                    -- NULL=未设置到期/管理员永久；VIP 可按天发放
  account_status TEXT NOT NULL DEFAULT 'active', -- active / disabled / deleted
  pwd_hash       TEXT NOT NULL,
  pwd_salt       TEXT NOT NULL,
  created_at     TEXT NOT NULL,
  deleted_at     TEXT
);

-- 人物画像(按 user_id 隔离; 用户可在页面提交/修改)
CREATE TABLE IF NOT EXISTS user_profiles (
  user_id            TEXT PRIMARY KEY,
  profile_version   INTEGER NOT NULL DEFAULT 1,
  preference_version INTEGER NOT NULL DEFAULT 1,
  grad_year          INTEGER,
  degree             TEXT,
  school_ug          TEXT, major_ug  TEXT,
  school_grad        TEXT, major_grad TEXT,
  experiences        TEXT,                        -- JSON: 项目/实习经历列表
  languages          TEXT,                        -- JSON: {语言: 证书描述}
  intent_positions   TEXT, intent_industries TEXT, intent_cities TEXT,
  salary_floor       INTEGER, tech_tolerance TEXT,
  accept_sales INTEGER, accept_travel INTEGER, accept_onsite INTEGER, accept_shift INTEGER,
  excluded_positions TEXT,                        -- JSON
  career_direction   TEXT, self_intro TEXT,
  pref_weights       TEXT,                         -- JSON: 可配置偏好权重
  communication_preference TEXT,                  -- 高频沟通 / 适度沟通 / 偏独立
  work_style_preference TEXT,                     -- 独立推进 / 团队协作 / 跨部门协调 / 混合
  value_priorities   TEXT,                        -- JSON: 收入、成长、自由、稳定的完整排序
  risk_appetite      TEXT,                        -- 保守 / 平衡 / 进取
  graduation_status  TEXT NOT NULL DEFAULT 'UNKNOWN',
  work_experience_months INTEGER,
  current_employment_status TEXT,
  accepts_internship INTEGER,
  accepts_public_sector INTEGER,
  accepts_enterprise_roles INTEGER,
  accepts_fixed_term_programs INTEGER,
  updated_at         TEXT
);

-- 画像草稿(验收 #四.1): AI 由 self_intro 推断的候选字段, 待用户逐项确认后才入库。
-- 草稿本身绝不写入正式 user_profiles; 仅 /api/profile/draft/confirm 写入确认项。
-- status: drafted(待确认) / confirmed(已确认入库) / cancelled(已取消)
CREATE TABLE IF NOT EXISTS profile_drafts (
  draft_id    TEXT PRIMARY KEY,
  user_id     TEXT NOT NULL,
  created_at  TEXT NOT NULL,
  mode        TEXT NOT NULL DEFAULT 'rule',    -- rule / deepseek(仅当真实 DeepSeek 调用成功)
  raw_summary TEXT,                            -- 原始输入摘要(self_intro 截断, 不存敏感全文)
  structured  TEXT,                            -- JSON: AI 推断的结构化候选字段(含每项的 ai_conf 与来源)
  status      TEXT NOT NULL DEFAULT 'drafted'
);
CREATE INDEX IF NOT EXISTS idx_pd_user ON profile_drafts(user_id);

-- 共享岗位池(全部用户共享)
CREATE TABLE IF NOT EXISTS jobs (
  job_id          TEXT PRIMARY KEY,
  job_key         TEXT,
  company         TEXT,
  position        TEXT,
  location        TEXT,
  industry        TEXT,
  industry_basis  TEXT,                            -- source_explicit / verified_public_platform / verified_registry
  company_nature  TEXT,                            -- 企业性质；仅保存来源明示或可审计提取值
  company_nature_basis TEXT,                       -- source_explicit / same_company_source_consensus
  batch           TEXT,
  jiebie_years    TEXT,                            -- JSON
  requirements    TEXT,
  apply_url       TEXT,
  apply_instruction TEXT,
  notice_url      TEXT,
  deadline_status TEXT,
  days_left       INTEGER,
  deadline_at     TEXT,
  deadline_raw    TEXT,                          -- 来源原始截止文本(如 "招满即止"/"2026-10-31"), 重算时保留证据
  deadline_evidence TEXT,                        -- 滚动招聘证据关键字(如 "招满即止"); 无则空
  job_version     INTEGER DEFAULT 1,
  first_seen_at   TEXT,
  last_change_at  TEXT,
  sources         TEXT,                          -- JSON: 来源 id 列表(td1/td4/fs24/xiaolin) 集合合并, 不被最后来源覆盖
  data_quality    TEXT,                          -- JSON: 完整性标记(如 网页线索|待核验 / 岗位合集 / 信息充分度低)
  recruit_status  TEXT,                          -- 招聘状态(如 招聘中/已截止), 来自来源 网申状态 列
  job_collection  INTEGER DEFAULT 0,             -- 1=多岗位招聘合集, 0=非合集或尚未判断
  record_kind     TEXT DEFAULT 'unresolved',      -- atomic / collection / unresolved; 计量单位始终是招聘信息
  source_job_id   TEXT,                            -- 来源原始岗位 ID
  requisition_id  TEXT,                            -- 招聘申请/职位编号
  canonical_url   TEXT,                            -- 去追踪参数后的 canonical 岗位链接
  company_domain  TEXT,                            -- 企业主域名
  normalized_position TEXT,                        -- 统一职位名
  normalized_location TEXT,                        -- 统一地点
  body_fingerprint TEXT,                           -- 正文指纹，辅助跨来源去重
  discovery_sources TEXT,                          -- JSON: 发现来源集合
  verification_sources TEXT                        -- JSON: 核验来源集合
);

-- 官网招聘页补全层：不覆盖四来源原始字段，避免下一次同步把补全内容当成来源原文。
-- 普通用户只会看到经过校验的结构化字段；URL、页面证据、失败原因仅供内部审计。
CREATE TABLE IF NOT EXISTS job_enrichments (
  job_id          TEXT PRIMARY KEY,
  source_url      TEXT NOT NULL,
  page_title      TEXT,
  description     TEXT,
  salary_text     TEXT,
  education_text  TEXT,
  experience_text TEXT,
  employment_type TEXT,
  skills          TEXT,
  date_posted     TEXT,
  valid_through   TEXT,
  status          TEXT NOT NULL,
  http_status     INTEGER,
  evidence        TEXT,
  content_hash    TEXT,
  fetched_at      TEXT NOT NULL,
  error_code      TEXT,
  FOREIGN KEY(job_id) REFERENCES jobs(job_id)
);
CREATE INDEX IF NOT EXISTS idx_job_enrichments_status ON job_enrichments(status, fetched_at);

-- 英文岗位的中文检索/阅读缓存。原始 company/position/requirements 永不被覆盖；
-- source_hash 变化后重新生成，避免旧译文和官网新要求错位。
CREATE TABLE IF NOT EXISTS job_translations (
  job_id          TEXT PRIMARY KEY,
  source_hash     TEXT NOT NULL,
  company_zh      TEXT,
  position_zh     TEXT,
  location_zh     TEXT,
  requirements_zh TEXT,
  translation_mode TEXT NOT NULL,                 -- glossary / ai_cached
  updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_job_translations_position ON job_translations(position_zh);

-- 企业行业/性质核验证据。用户页面只显示核验后的字段，证据 URL 与核验人仅供管理员审计。
CREATE TABLE IF NOT EXISTS company_verifications (
  company_key    TEXT PRIMARY KEY,
  company_name   TEXT NOT NULL,
  industry       TEXT,
  company_nature TEXT,
  evidence_url   TEXT NOT NULL,
  evidence_title TEXT,
  verified_at    TEXT NOT NULL,
  verified_by    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_company_verification_name ON company_verifications(company_name);

-- 来源级原始字段记录(验收 #一.3): 每个来源对该岗位的原始字段快照, 支撑 sources 合并、
-- 字段冲突审计(不无审计「最后写入者覆盖」)、来源消失不删已有来源证据。
CREATE TABLE IF NOT EXISTS job_source_records (
  source_id     TEXT NOT NULL,
  job_id        TEXT NOT NULL,
  source_record_key TEXT,
  content_hash TEXT,
  source_updated_at TEXT,
  last_uploaded_by TEXT,
  revision_number INTEGER NOT NULL DEFAULT 1,
  company       TEXT, position TEXT, location TEXT, industry TEXT, company_nature TEXT, batch TEXT,
  jiebie_years  TEXT, requirements TEXT, apply_url TEXT, notice_url TEXT,
  deadline_at   TEXT, deadline_raw TEXT, recruit_status TEXT, apply_instruction TEXT,
  first_seen_at TEXT, last_seen_at TEXT,
  import_batch_id TEXT,
  source_filename TEXT,
  source_row_number INTEGER,
  imported_at TEXT,
  provenance_quality TEXT NOT NULL DEFAULT 'captured',
  raw_json      TEXT,                            -- 该来源原始字段 JSON(审计用)
  PRIMARY KEY (source_id, job_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_job_source_record_stable_key
  ON job_source_records(source_id,source_record_key);

-- 每一条来源记录的稳定当前身份。job_source_records 继续作为旧读取兼容证据，
-- 本表允许同一来源的多条记录安全地指向同一个 canonical_job。
CREATE TABLE IF NOT EXISTS source_record_current_identities (
  source_id TEXT NOT NULL,
  source_record_key TEXT NOT NULL,
  incoming_job_id TEXT NOT NULL,
  canonical_job_id TEXT NOT NULL,
  content_hash TEXT NOT NULL,
  source_updated_at TEXT,
  raw_json TEXT NOT NULL DEFAULT '{}',
  match_type TEXT NOT NULL DEFAULT 'NO_MATCH',
  match_confidence REAL NOT NULL DEFAULT 0,
  first_seen_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  last_uploaded_by TEXT,
  revision_number INTEGER NOT NULL DEFAULT 1,
  PRIMARY KEY(source_id,source_record_key)
);
CREATE INDEX IF NOT EXISTS idx_source_record_identity_canonical
  ON source_record_current_identities(canonical_job_id,source_id);
-- 文档/Sheet 持续监控：先保存不可变快照并验证，再发布到 serving 表。
CREATE TABLE IF NOT EXISTS source_documents (
  document_key TEXT PRIMARY KEY,
  source_id TEXT NOT NULL,
  provider TEXT NOT NULL,
  provider_document_id TEXT NOT NULL,
  canonical_url TEXT NOT NULL DEFAULT '',
  title TEXT NOT NULL DEFAULT '',
  requires_authorization INTEGER NOT NULL DEFAULT 0,
  enabled INTEGER NOT NULL DEFAULT 1,
  health_state TEXT NOT NULL DEFAULT 'DISCOVERED',
  last_discovered_at TEXT,
  last_complete_discovery_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(provider,provider_document_id)
);
CREATE INDEX IF NOT EXISTS idx_source_documents_source
  ON source_documents(source_id,enabled,health_state);

CREATE TABLE IF NOT EXISTS source_sheets (
  sheet_key TEXT PRIMARY KEY,
  document_key TEXT NOT NULL,
  provider_sheet_id TEXT NOT NULL,
  sheet_name TEXT NOT NULL DEFAULT '',
  sheet_kind TEXT NOT NULL DEFAULT 'jobs',
  enabled INTEGER NOT NULL DEFAULT 1,
  health_state TEXT NOT NULL DEFAULT 'DISCOVERED',
  current_schema_hash TEXT,
  last_lkg_snapshot_id TEXT,
  last_discovered_at TEXT,
  last_success_at TEXT,
  metadata_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(document_key,provider_sheet_id),
  FOREIGN KEY(document_key) REFERENCES source_documents(document_key),
  FOREIGN KEY(last_lkg_snapshot_id) REFERENCES source_sheet_snapshots(snapshot_id)
);
CREATE INDEX IF NOT EXISTS idx_source_sheets_document
  ON source_sheets(document_key,enabled,health_state);
CREATE INDEX IF NOT EXISTS idx_source_sheets_last_lkg_snapshot
  ON source_sheets(last_lkg_snapshot_id)
  WHERE last_lkg_snapshot_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS source_monitor_runs (
  run_id TEXT PRIMARY KEY,
  idempotency_key TEXT NOT NULL,
  trigger_kind TEXT NOT NULL,
  actor_user_id TEXT,
  pipeline_version TEXT NOT NULL,
  status TEXT NOT NULL,
  current_stage TEXT NOT NULL,
  discovered_documents INTEGER NOT NULL DEFAULT 0,
  discovered_sheets INTEGER NOT NULL DEFAULT 0,
  published_sheets INTEGER NOT NULL DEFAULT 0,
  quarantined_sheets INTEGER NOT NULL DEFAULT 0,
  alert_count INTEGER NOT NULL DEFAULT 0,
  duplicate_of_run_id TEXT,
  summary_json TEXT NOT NULL DEFAULT '{}',
  error_code TEXT,
  started_at TEXT NOT NULL,
  completed_at TEXT,
  FOREIGN KEY(duplicate_of_run_id) REFERENCES source_monitor_runs(run_id)
);
CREATE INDEX IF NOT EXISTS idx_source_monitor_runs_started
  ON source_monitor_runs(started_at DESC,run_id);
CREATE INDEX IF NOT EXISTS idx_source_monitor_runs_idempotency
  ON source_monitor_runs(idempotency_key,status);
CREATE INDEX IF NOT EXISTS idx_source_monitor_runs_duplicate_of
  ON source_monitor_runs(duplicate_of_run_id)
  WHERE duplicate_of_run_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS source_sheet_runs (
  sheet_run_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL,
  sheet_key TEXT NOT NULL,
  stage TEXT NOT NULL,
  status TEXT NOT NULL,
  fetch_status TEXT NOT NULL,
  physical_row_count INTEGER NOT NULL DEFAULT 0,
  structured_record_count INTEGER NOT NULL DEFAULT 0,
  schema_hash TEXT,
  content_hash TEXT,
  validation_code TEXT,
  quarantine_reason TEXT,
  added_count INTEGER NOT NULL DEFAULT 0,
  changed_count INTEGER NOT NULL DEFAULT 0,
  removed_count INTEGER NOT NULL DEFAULT 0,
  publish_allowed INTEGER NOT NULL DEFAULT 0,
  absence_eligible INTEGER NOT NULL DEFAULT 0,
  lkg_preserved INTEGER NOT NULL DEFAULT 1,
  snapshot_id TEXT,
  started_at TEXT NOT NULL,
  completed_at TEXT,
  UNIQUE(run_id,sheet_key),
  FOREIGN KEY(run_id) REFERENCES source_monitor_runs(run_id),
  FOREIGN KEY(sheet_key) REFERENCES source_sheets(sheet_key),
  FOREIGN KEY(snapshot_id) REFERENCES source_sheet_snapshots(snapshot_id)
);
CREATE INDEX IF NOT EXISTS idx_source_sheet_runs_sheet
  ON source_sheet_runs(sheet_key,started_at);
CREATE INDEX IF NOT EXISTS idx_source_sheet_runs_snapshot
  ON source_sheet_runs(snapshot_id)
  WHERE snapshot_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS source_sheet_snapshots (
  snapshot_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL,
  sheet_key TEXT NOT NULL,
  state TEXT NOT NULL,
  fetch_complete INTEGER NOT NULL DEFAULT 0,
  discovery_complete INTEGER NOT NULL DEFAULT 0,
  schema_hash TEXT NOT NULL DEFAULT '',
  content_hash TEXT NOT NULL DEFAULT '',
  physical_row_count INTEGER NOT NULL DEFAULT 0,
  structured_record_count INTEGER NOT NULL DEFAULT 0,
  record_count INTEGER NOT NULL DEFAULT 0,
  source_file_hash TEXT NOT NULL DEFAULT '',
  captured_at TEXT NOT NULL,
  published_at TEXT,
  UNIQUE(run_id,sheet_key),
  FOREIGN KEY(run_id) REFERENCES source_monitor_runs(run_id),
  FOREIGN KEY(sheet_key) REFERENCES source_sheets(sheet_key)
);
CREATE INDEX IF NOT EXISTS idx_source_sheet_snapshots_lkg
  ON source_sheet_snapshots(sheet_key,state,captured_at);

CREATE TABLE IF NOT EXISTS source_sheet_snapshot_records (
  snapshot_id TEXT NOT NULL,
  stable_record_key TEXT NOT NULL,
  provider_record_id TEXT,
  content_hash TEXT NOT NULL,
  canonical_job_id TEXT,
  row_coordinate TEXT,
  payload_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY(snapshot_id,stable_record_key),
  FOREIGN KEY(snapshot_id) REFERENCES source_sheet_snapshots(snapshot_id)
);
CREATE INDEX IF NOT EXISTS idx_source_sheet_snapshot_records_identity
  ON source_sheet_snapshot_records(stable_record_key,snapshot_id);

CREATE TABLE IF NOT EXISTS source_monitor_alerts (
  alert_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL,
  document_key TEXT,
  sheet_key TEXT,
  alert_code TEXT NOT NULL,
  severity TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT 'OPEN',
  detail TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  resolved_at TEXT,
  FOREIGN KEY(run_id) REFERENCES source_monitor_runs(run_id),
  FOREIGN KEY(document_key) REFERENCES source_documents(document_key),
  FOREIGN KEY(sheet_key) REFERENCES source_sheets(sheet_key)
);
CREATE INDEX IF NOT EXISTS idx_source_monitor_alerts_open
  ON source_monitor_alerts(state,severity,created_at);

-- 唯一 key 的抢占记录是并发幂等权威；延迟外键允许同一事务先抢占再建 run。
CREATE TABLE IF NOT EXISTS source_monitor_idempotency (
  idempotency_key TEXT PRIMARY KEY,
  authority_run_id TEXT NOT NULL UNIQUE,
  state TEXT NOT NULL DEFAULT 'CLAIMED',
  request_hash TEXT NOT NULL DEFAULT '',
  claimed_at TEXT NOT NULL,
  completed_at TEXT,
  metadata_json TEXT NOT NULL DEFAULT '{}',
  FOREIGN KEY(authority_run_id) REFERENCES source_monitor_runs(run_id)
    DEFERRABLE INITIALLY DEFERRED
);
CREATE INDEX IF NOT EXISTS idx_source_monitor_idempotency_state
  ON source_monitor_idempotency(state,claimed_at);

-- DISCOVER -> FETCH -> VALIDATE -> DIFF -> QUARANTINE -> RECONCILE -> PUBLISH
-- 的不可变阶段事件；运行汇总表仍可更新，阶段历史只能追加。
CREATE TABLE IF NOT EXISTS source_monitor_stage_events (
  event_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL,
  sheet_run_id TEXT,
  sheet_key TEXT,
  event_ordinal INTEGER NOT NULL,
  stage TEXT NOT NULL,
  event_kind TEXT NOT NULL,
  stage_status TEXT NOT NULL,
  detail_json TEXT NOT NULL DEFAULT '{}',
  occurred_at TEXT NOT NULL,
  UNIQUE(run_id,event_ordinal),
  FOREIGN KEY(run_id) REFERENCES source_monitor_runs(run_id),
  FOREIGN KEY(sheet_run_id) REFERENCES source_sheet_runs(sheet_run_id),
  FOREIGN KEY(sheet_key) REFERENCES source_sheets(sheet_key)
);
CREATE INDEX IF NOT EXISTS idx_source_monitor_stage_events_run
  ON source_monitor_stage_events(run_id,occurred_at,event_ordinal);
CREATE INDEX IF NOT EXISTS idx_source_monitor_stage_events_sheet_run
  ON source_monitor_stage_events(sheet_run_id,occurred_at)
  WHERE sheet_run_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_source_monitor_stage_events_sheet
  ON source_monitor_stage_events(sheet_key,occurred_at)
  WHERE sheet_key IS NOT NULL;
CREATE TRIGGER IF NOT EXISTS source_monitor_stage_events_no_update
BEFORE UPDATE ON source_monitor_stage_events
BEGIN
  SELECT RAISE(ABORT,'source_monitor_stage_events is append-only');
END;
CREATE TRIGGER IF NOT EXISTS source_monitor_stage_events_no_delete
BEFORE DELETE ON source_monitor_stage_events
BEGIN
  SELECT RAISE(ABORT,'source_monitor_stage_events is append-only');
END;
-- 表格每次导入的 append-only 批次账本；历史数据补录不会改动岗位实体。
CREATE TABLE IF NOT EXISTS source_import_batches (
  import_batch_id TEXT PRIMARY KEY,
  source_id TEXT NOT NULL,
  source_filename TEXT,
  source_file_hash TEXT,
  sheet_name TEXT,
  origin TEXT NOT NULL,
  imported_at TEXT NOT NULL,
  raw_record_count INTEGER NOT NULL DEFAULT 0,
  structured_job_count INTEGER NOT NULL DEFAULT 0,
  failure_count INTEGER NOT NULL DEFAULT 0,
  importer_version TEXT,
  raw_file_reference TEXT,
  provenance_quality TEXT NOT NULL DEFAULT 'captured',
  metadata_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_source_import_batches_source
  ON source_import_batches(source_id, imported_at DESC);

-- 多来源融合原始仓库。与 job_source_records 的兼容读取层并行存在，
-- 每个来源/批次/原始岗位均保留稳定 raw_record_id，不因融合或重跑删除。
CREATE TABLE IF NOT EXISTS raw_job_source_record (
  raw_record_id TEXT PRIMARY KEY,
  source_id TEXT NOT NULL,
  batch_id TEXT NOT NULL,
  source_file_name TEXT,
  sheet_name TEXT,
  row_number INTEGER,
  raw_company_name TEXT,
  raw_company_alias TEXT,
  raw_job_title TEXT,
  raw_job_description TEXT,
  raw_requirement TEXT,
  raw_location TEXT,
  raw_salary TEXT,
  raw_url TEXT,
  raw_apply_url TEXT,
  raw_publish_time TEXT,
  raw_deadline TEXT,
  raw_tags TEXT,
  raw_payload TEXT NOT NULL,
  import_time TEXT NOT NULL,
  content_hash TEXT NOT NULL,
  first_seen_at TEXT,
  last_seen_at TEXT,
  UNIQUE(source_id,batch_id,content_hash)
);
CREATE INDEX IF NOT EXISTS idx_raw_job_source_source
  ON raw_job_source_record(source_id, import_time DESC);
CREATE INDEX IF NOT EXISTS idx_raw_job_source_company
  ON raw_job_source_record(raw_company_name);
CREATE INDEX IF NOT EXISTS idx_raw_job_source_hash
  ON raw_job_source_record(content_hash);

-- 来源批次补充字段；旧 source_import_batches 表仍是兼容入口。
CREATE TABLE IF NOT EXISTS source_import_batch (
  batch_id TEXT PRIMARY KEY,
  source_id TEXT NOT NULL,
  source_name TEXT,
  file_name TEXT,
  file_hash TEXT,
  import_time TEXT NOT NULL,
  record_count INTEGER NOT NULL DEFAULT 0,
  success_count INTEGER NOT NULL DEFAULT 0,
  failure_count INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'COMPLETE',
  operator TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_fusion_import_batch_source
  ON source_import_batch(source_id, import_time DESC);

CREATE TABLE IF NOT EXISTS employer_entity_mapping (
  raw_company_id TEXT PRIMARY KEY,
  canonical_employer_id TEXT,
  raw_company_name TEXT NOT NULL,
  match_type TEXT NOT NULL DEFAULT 'PENDING_REVIEW',
  confidence REAL NOT NULL DEFAULT 0,
  evidence TEXT NOT NULL DEFAULT '{}',
  review_required INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(canonical_employer_id) REFERENCES employer_entities(employer_id)
);
CREATE INDEX IF NOT EXISTS idx_employer_entity_mapping_canonical
  ON employer_entity_mapping(canonical_employer_id, review_required);

CREATE TABLE IF NOT EXISTS fusion_canonical_jobs (
  canonical_job_id TEXT PRIMARY KEY,
  canonical_employer_id TEXT NOT NULL,
  canonical_title TEXT NOT NULL,
  department TEXT,
  job_family TEXT,
  location TEXT,
  employment_type TEXT,
  job_description TEXT,
  requirement TEXT,
  salary TEXT,
  application_url TEXT,
  official_url TEXT,
  source_count INTEGER NOT NULL DEFAULT 0,
  quality_score REAL NOT NULL DEFAULT 0,
  quality_level TEXT NOT NULL DEFAULT 'C',
  first_seen_at TEXT,
  last_seen_at TEXT,
  job_status TEXT NOT NULL DEFAULT 'ACTIVE',
  production_job_id TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(canonical_employer_id) REFERENCES employer_entities(employer_id)
);
CREATE INDEX IF NOT EXISTS idx_fusion_canonical_employer
  ON fusion_canonical_jobs(canonical_employer_id, job_status, quality_score DESC);
CREATE INDEX IF NOT EXISTS idx_fusion_canonical_quality
  ON fusion_canonical_jobs(quality_level, quality_score DESC);

CREATE TABLE IF NOT EXISTS fusion_source_job_record (
  source_record_id TEXT PRIMARY KEY,
  raw_record_id TEXT NOT NULL,
  source_id TEXT NOT NULL,
  canonical_job_id TEXT,
  raw_title TEXT,
  raw_description TEXT,
  raw_url TEXT,
  content_hash TEXT NOT NULL,
  source_last_seen_at TEXT,
  match_type TEXT NOT NULL DEFAULT 'NO_MATCH',
  match_confidence REAL NOT NULL DEFAULT 0,
  match_evidence TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(raw_record_id),
  FOREIGN KEY(raw_record_id) REFERENCES raw_job_source_record(raw_record_id),
  FOREIGN KEY(canonical_job_id) REFERENCES fusion_canonical_jobs(canonical_job_id)
);
CREATE INDEX IF NOT EXISTS idx_fusion_source_record_job
  ON fusion_source_job_record(canonical_job_id, match_confidence DESC);
CREATE INDEX IF NOT EXISTS idx_fusion_source_record_confidence
  ON fusion_source_job_record(match_type, match_confidence);

CREATE TABLE IF NOT EXISTS job_match_confidence (
  match_id TEXT PRIMARY KEY,
  raw_record_id_a TEXT NOT NULL,
  raw_record_id_b TEXT NOT NULL,
  canonical_job_id TEXT,
  match_type TEXT NOT NULL,
  confidence REAL NOT NULL DEFAULT 0,
  evidence TEXT NOT NULL DEFAULT '{}',
  review_required INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  UNIQUE(raw_record_id_a,raw_record_id_b)
);

CREATE TABLE IF NOT EXISTS job_field_enrichment (
  enrichment_id TEXT PRIMARY KEY,
  job_id TEXT NOT NULL,
  field_name TEXT NOT NULL,
  old_value TEXT,
  new_value TEXT,
  source TEXT NOT NULL,
  confidence REAL NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  UNIQUE(job_id,field_name,source,new_value)
);
CREATE INDEX IF NOT EXISTS idx_job_field_enrichment_job
  ON job_field_enrichment(job_id, field_name);

CREATE TABLE IF NOT EXISTS job_quality_scores (
  job_id TEXT PRIMARY KEY,
  source_trust_score REAL NOT NULL DEFAULT 0,
  field_completeness_score REAL NOT NULL DEFAULT 0,
  freshness_score REAL NOT NULL DEFAULT 0,
  consistency_score REAL NOT NULL DEFAULT 0,
  official_verification_score REAL NOT NULL DEFAULT 0,
  quality_score REAL NOT NULL DEFAULT 0,
  quality_level TEXT NOT NULL DEFAULT 'C',
  evidence TEXT NOT NULL DEFAULT '{}',
  calculated_at TEXT NOT NULL,
  FOREIGN KEY(job_id) REFERENCES fusion_canonical_jobs(canonical_job_id)
);
CREATE INDEX IF NOT EXISTS idx_job_quality_score
  ON job_quality_scores(quality_level, quality_score DESC);

CREATE TABLE IF NOT EXISTS data_enrichment_queue (
  task_id TEXT PRIMARY KEY,
  task_type TEXT NOT NULL,
  source_id TEXT,
  target_id TEXT NOT NULL,
  priority INTEGER NOT NULL DEFAULT 50,
  status TEXT NOT NULL DEFAULT 'PENDING',
  claimed_by TEXT,
  claimed_at TEXT,
  lease_expires_at TEXT,
  completed_at TEXT,
  retry_count INTEGER NOT NULL DEFAULT 0,
  last_error TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(task_type,target_id)
);
CREATE INDEX IF NOT EXISTS idx_data_enrichment_queue
  ON data_enrichment_queue(status, priority DESC, created_at);
CREATE INDEX IF NOT EXISTS idx_data_enrichment_queue_claim
  ON data_enrichment_queue(status, lease_expires_at, claimed_by);

-- 表格来源记录的不可变版本历史。job_source_records 保持旧读取兼容，
-- 每次成功导入同时追加本表，避免后续更新覆盖历史原文和行级溯源。
CREATE TABLE IF NOT EXISTS spreadsheet_source_record_versions (
  record_version_id TEXT PRIMARY KEY,
  source_id TEXT NOT NULL,
  job_id TEXT NOT NULL,
  import_batch_id TEXT NOT NULL,
  source_filename TEXT,
  source_row_number INTEGER,
  imported_at TEXT NOT NULL,
  payload_hash TEXT NOT NULL,
  raw_json TEXT NOT NULL,
  provenance_quality TEXT NOT NULL DEFAULT 'captured',
  UNIQUE(source_id, job_id, import_batch_id)
);
CREATE INDEX IF NOT EXISTS idx_spreadsheet_record_versions_source
  ON spreadsheet_source_record_versions(source_id, imported_at DESC);
CREATE INDEX IF NOT EXISTS idx_spreadsheet_record_versions_job
  ON spreadsheet_source_record_versions(job_id, imported_at DESC);

-- 岗位实体层：jobs 保留不可丢失的来源父记录；structured 表示岗位边界已有原文证据、
-- 企业字段仍在补全，verified 表示岗位及企业字段均已完成证据校验。
CREATE TABLE IF NOT EXISTS job_openings (
  opening_id        TEXT PRIMARY KEY,
  parent_job_id     TEXT NOT NULL,
  company           TEXT,
  position          TEXT NOT NULL,
  normalized_position TEXT NOT NULL,
  location          TEXT,
  industry          TEXT,
  batch             TEXT,
  jiebie_years      TEXT,
  requirements      TEXT,
  apply_url         TEXT,
  deadline_status   TEXT,
  deadline_at       TEXT,
  extraction_method TEXT NOT NULL,
  extraction_version TEXT NOT NULL,
  confidence        REAL NOT NULL DEFAULT 0,
  evidence          TEXT NOT NULL,
  duplicate_key     TEXT,
  review_status     TEXT NOT NULL DEFAULT 'candidate',
  reviewed_by       TEXT,
  reviewed_at       TEXT,
  created_at        TEXT NOT NULL,
  updated_at        TEXT NOT NULL,
  UNIQUE(parent_job_id, normalized_position),
  FOREIGN KEY(parent_job_id) REFERENCES jobs(job_id)
);

CREATE TABLE IF NOT EXISTS opening_review_logs (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  opening_id      TEXT NOT NULL,
  parent_job_id   TEXT NOT NULL,
  actor_user_id   TEXT NOT NULL,
  old_status      TEXT,
  new_status      TEXT NOT NULL,
  changed_fields  TEXT,
  reviewed_at     TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_openings_parent ON job_openings(parent_job_id);
CREATE INDEX IF NOT EXISTS idx_openings_review ON job_openings(review_status, confidence DESC);
CREATE INDEX IF NOT EXISTS idx_openings_company_position ON job_openings(company, normalized_position);
CREATE INDEX IF NOT EXISTS idx_opening_reviews_opening ON opening_review_logs(opening_id, reviewed_at DESC);

-- 用户-岗位匹配(按 user_id 隔离)
CREATE TABLE IF NOT EXISTS user_job_matches (
  user_id TEXT NOT NULL,
  job_id TEXT NOT NULL,
  eligible INTEGER DEFAULT 0,
  eligibility TEXT,
  eligibility_basis TEXT,
  overall_score INTEGER,
  career_score INTEGER,
  bg_score INTEGER,
  pref_score INTEGER,
  capability_fit TEXT,
  capability_evidence TEXT,
  preference_fit TEXT,
  preference_evidence TEXT,
  action_suggestion TEXT,
  info_confidence TEXT,
  rec_level TEXT,
  daily_tier TEXT,
  reasons TEXT, gaps TEXT,
  scored_at TEXT,
  job_version INTEGER, profile_version INTEGER, preference_version INTEGER,
  model_version TEXT,
  PRIMARY KEY (user_id, job_id)
);

-- 已完成推荐版本与构建中版本并存。HTTP 只读取 current 指针指向的完整版本，
-- profile-worker 在 staging 版本完成全部评分和排序后才原子切换指针。
CREATE TABLE IF NOT EXISTS recommendation_versions (
  user_id TEXT NOT NULL,
  recommendation_version TEXT NOT NULL,
  profile_version INTEGER NOT NULL,
  profile_hash TEXT NOT NULL,
  status TEXT NOT NULL,
  item_count INTEGER NOT NULL DEFAULT 0,
  error_code TEXT,
  created_at TEXT NOT NULL,
  completed_at TEXT,
  PRIMARY KEY (user_id, recommendation_version),
  FOREIGN KEY(user_id) REFERENCES users(user_id)
);

CREATE TABLE IF NOT EXISTS recommendation_current_versions (
  user_id TEXT PRIMARY KEY,
  recommendation_version TEXT NOT NULL,
  profile_version INTEGER NOT NULL,
  profile_hash TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(user_id, recommendation_version)
    REFERENCES recommendation_versions(user_id, recommendation_version)
);

CREATE TABLE IF NOT EXISTS recommendation_version_items (
  user_id TEXT NOT NULL,
  recommendation_version TEXT NOT NULL,
  target_id TEXT NOT NULL,
  root_job_id TEXT NOT NULL,
  target_kind TEXT NOT NULL,
  final_eligible INTEGER NOT NULL DEFAULT 1,
  final_score INTEGER NOT NULL,
  rec_level TEXT,
  eligibility TEXT,
  direction_key TEXT NOT NULL,
  direction_precision TEXT,
  evidence_gate TEXT,
  recommendation_group TEXT NOT NULL,
  is_today_new INTEGER NOT NULL DEFAULT 0,
  daily_tier TEXT NOT NULL DEFAULT 'pool',
  sort_quality INTEGER NOT NULL DEFAULT 0,
  direction_exact INTEGER NOT NULL DEFAULT 0,
  opening_quality_rank INTEGER NOT NULL DEFAULT 0,
  normalized_company TEXT NOT NULL,
  normalized_position TEXT NOT NULL,
  company TEXT NOT NULL,
  position TEXT NOT NULL,
  location TEXT,
  industry TEXT,
  requirements TEXT,
  deadline_status TEXT,
  rank_position INTEGER,
  job_json TEXT NOT NULL,
  match_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (user_id, recommendation_version, target_id),
  FOREIGN KEY(user_id, recommendation_version)
    REFERENCES recommendation_versions(user_id, recommendation_version)
);
CREATE INDEX IF NOT EXISTS idx_recommendation_versions_status
  ON recommendation_versions(status,created_at,user_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_recommendation_items_rank
  ON recommendation_version_items(user_id,recommendation_version,rank_position)
  WHERE rank_position IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_recommendation_items_page
  ON recommendation_version_items(user_id,recommendation_version,final_eligible,rank_position,target_id);
CREATE INDEX IF NOT EXISTS idx_recommendation_items_filters
  ON recommendation_version_items(user_id,recommendation_version,rec_level,deadline_status,rank_position);

-- 投递记录(按 user_id 隔离)
-- 状态枚举: intended(想投)/applied(已投递)/written(笔试)/interview(面试)/
--           offer(Offer)/rejected(拒绝)/ignored(暂不考虑)
CREATE TABLE IF NOT EXISTS applications (
  user_id    TEXT NOT NULL,
  job_id     TEXT NOT NULL,
  status     TEXT NOT NULL DEFAULT 'intended',
  note       TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT,
  PRIMARY KEY (user_id, job_id)
);

-- VIP 简历资产：文件与可检索正文都按 user_id 隔离。
-- 原始文件只保存在服务端私有目录，storage_path 绝不返回前端。
CREATE TABLE IF NOT EXISTS resumes (
  resume_id     TEXT PRIMARY KEY,
  user_id       TEXT NOT NULL,
  name          TEXT NOT NULL,
  file_name     TEXT,
  file_type     TEXT,
  file_size     INTEGER NOT NULL DEFAULT 0,
  storage_path  TEXT,
  content_text  TEXT,
  parse_status  TEXT NOT NULL DEFAULT 'ready', -- ready / needs_text / invalid
  selected_template_id TEXT NOT NULL DEFAULT 'classic',
  source_resume_id TEXT,
  target_job_id TEXT,
  target_company TEXT,
  target_position TEXT,
  variant_kind TEXT NOT NULL DEFAULT 'base', -- base / targeted
  is_primary    INTEGER NOT NULL DEFAULT 0,
  archived      INTEGER NOT NULL DEFAULT 0,
  created_at    TEXT NOT NULL,
  updated_at    TEXT NOT NULL,
  FOREIGN KEY(user_id) REFERENCES users(user_id)
);
CREATE INDEX IF NOT EXISTS idx_resumes_user ON resumes(user_id, archived, updated_at DESC);

-- 简历与具体岗位的诊断快照。不共用跨用户分析，也不把建议写回原简历。
CREATE TABLE IF NOT EXISTS resume_job_analyses (
  analysis_id   TEXT PRIMARY KEY,
  user_id       TEXT NOT NULL,
  resume_id     TEXT NOT NULL,
  job_id        TEXT NOT NULL,
  job_signature TEXT NOT NULL,
  result_json   TEXT NOT NULL,
  created_at    TEXT NOT NULL,
  UNIQUE(user_id, resume_id, job_id, job_signature),
  FOREIGN KEY(user_id) REFERENCES users(user_id),
  FOREIGN KEY(resume_id) REFERENCES resumes(resume_id)
);
CREATE INDEX IF NOT EXISTS idx_resume_analysis_user ON resume_job_analyses(user_id, created_at DESC);

-- 岗位差异日志(支撑“今日更新”页面; sh驱动每日采集)
CREATE TABLE IF NOT EXISTS job_diff_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id TEXT NOT NULL,
  change_type TEXT NOT NULL,                      -- new / changed / reopened
  changed_fields TEXT,                            -- JSON
  at TEXT NOT NULL
);

-- 每日运行记录(采集/差异/评分/推送汇总)
CREATE TABLE IF NOT EXISTS daily_runs (
  run_date TEXT PRIMARY KEY,                      -- YYYY-MM-DD
  collected_at TEXT,
  new_jobs INTEGER DEFAULT 0,
  changed_jobs INTEGER DEFAULT 0,
  scored_users INTEGER DEFAULT 0,
  mode TEXT,                                      -- deepseek / rule
  detail TEXT                                     -- JSON
);

-- 审计日志
CREATE TABLE IF NOT EXISTS audit_logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  actor_user_id TEXT,
  actor_role TEXT,
  action TEXT,
  target_user_id TEXT,
  detail TEXT,
  ip TEXT,
  created_at TEXT
);

-- 会话(HttpOnly/Secure/SameSite 由 Web 层设置; 服务端存库可撤销)
CREATE TABLE IF NOT EXISTS sessions (
  session_id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  device_id TEXT,
  ip TEXT,
  user_agent TEXT,
  csrf_token TEXT,
  created_at TEXT NOT NULL,
  last_seen_at TEXT,
  expires_at TEXT,
  revoked INTEGER DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_matches_user ON user_job_matches(user_id);
CREATE INDEX IF NOT EXISTS idx_matches_job  ON user_job_matches(job_id);
CREATE INDEX IF NOT EXISTS idx_applications_user ON applications(user_id);
CREATE INDEX IF NOT EXISTS idx_diff_at ON job_diff_log(at);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_audit_actor ON audit_logs(actor_user_id);
CREATE INDEX IF NOT EXISTS idx_invites_email ON invites(email);
CREATE INDEX IF NOT EXISTS idx_jobs_company ON jobs(company);
CREATE INDEX IF NOT EXISTS idx_jobs_deadline ON jobs(deadline_status);

-- 公司关注：用户按公司订阅当前在招岗位。公司键由规范化公司名稳定生成，
-- 不暴露来源链接，也不保存第三方账号凭据。
CREATE TABLE IF NOT EXISTS company_watches (
  user_id       TEXT NOT NULL,
  company_key   TEXT NOT NULL,
  company_name  TEXT NOT NULL,
  email_enabled INTEGER NOT NULL DEFAULT 1,
  created_at    TEXT NOT NULL,
  updated_at    TEXT NOT NULL,
  PRIMARY KEY (user_id, company_key),
  FOREIGN KEY(user_id) REFERENCES users(user_id)
);
CREATE INDEX IF NOT EXISTS idx_company_watches_user ON company_watches(user_id, updated_at DESC);

-- VIP 自然语言偏好与对话。structured_json 只保存受约束的筛选/偏好字段，
-- 不允许模型写入任意 SQL 或覆盖用户已确认的人物画像。
CREATE TABLE IF NOT EXISTS user_recommendation_preferences (
  user_id        TEXT PRIMARY KEY,
  preference_text TEXT,
  structured_json TEXT NOT NULL DEFAULT '{}',
  updated_at     TEXT NOT NULL,
  FOREIGN KEY(user_id) REFERENCES users(user_id)
);
CREATE TABLE IF NOT EXISTS recommendation_messages (
  message_id    TEXT PRIMARY KEY,
  user_id       TEXT NOT NULL,
  role          TEXT NOT NULL, -- user / assistant
  content       TEXT NOT NULL,
  parsed_json   TEXT,
  created_at    TEXT NOT NULL,
  FOREIGN KEY(user_id) REFERENCES users(user_id)
);
CREATE INDEX IF NOT EXISTS idx_recommendation_messages_user
  ON recommendation_messages(user_id, created_at DESC);

-- 用户对具体岗位的结果反馈；与“被企业拒绝”区分开，
-- 只有 not_interested / poor_fit 等明确偏好反馈参与后续降权。
CREATE TABLE IF NOT EXISTS user_job_feedback (
  user_id       TEXT NOT NULL,
  job_id        TEXT NOT NULL,
  outcome       TEXT NOT NULL,
  reason        TEXT,
  note          TEXT,
  created_at    TEXT NOT NULL,
  updated_at    TEXT NOT NULL,
  PRIMARY KEY (user_id, job_id),
  FOREIGN KEY(user_id) REFERENCES users(user_id)
);
CREATE INDEX IF NOT EXISTS idx_job_feedback_user ON user_job_feedback(user_id, updated_at DESC);

-- 企业风评只接收可审计证据；pending 数据永不参与用户推荐。
CREATE TABLE IF NOT EXISTS company_reputations (
  company_key       TEXT PRIMARY KEY,
  company_name      TEXT NOT NULL,
  worklife_score    INTEGER,
  benefits_score    INTEGER,
  overtime_risk     TEXT,
  summary           TEXT,
  evidence_url      TEXT NOT NULL,
  evidence_title    TEXT,
  evidence_date     TEXT,
  review_status     TEXT NOT NULL DEFAULT 'pending', -- pending / verified / rejected
  verified_by       TEXT,
  verified_at       TEXT,
  updated_at        TEXT NOT NULL
);

-- 邮件提醒采用队列，数据同步事务不直接连接 SMTP。
CREATE TABLE IF NOT EXISTS notification_preferences (
  user_id       TEXT PRIMARY KEY,
  email_enabled INTEGER NOT NULL DEFAULT 1,
  frequency     TEXT NOT NULL DEFAULT 'daily', -- instant / daily / weekly
  min_score     INTEGER NOT NULL DEFAULT 75,
  quiet_start   TEXT NOT NULL DEFAULT '22:00',
  quiet_end     TEXT NOT NULL DEFAULT '08:00',
  updated_at    TEXT NOT NULL,
  FOREIGN KEY(user_id) REFERENCES users(user_id)
);

-- 用户可控的非必要数据使用偏好。安全审计、限流和履行账号服务所需处理不受此开关影响。
CREATE TABLE IF NOT EXISTS user_privacy_preferences (
  user_id                 TEXT PRIMARY KEY,
  recommendation_learning INTEGER NOT NULL DEFAULT 1,
  usage_analytics         INTEGER NOT NULL DEFAULT 0,
  updated_at              TEXT NOT NULL,
  FOREIGN KEY(user_id) REFERENCES users(user_id)
);

CREATE TABLE IF NOT EXISTS notification_queue (
  notification_id TEXT PRIMARY KEY,
  user_id          TEXT NOT NULL,
  channel          TEXT NOT NULL DEFAULT 'email',
  template_key     TEXT NOT NULL,
  subject          TEXT NOT NULL,
  payload_json     TEXT NOT NULL,
  status           TEXT NOT NULL DEFAULT 'pending', -- pending / sent / failed / suppressed
  attempts         INTEGER NOT NULL DEFAULT 0,
  available_at     TEXT NOT NULL,
  sent_at          TEXT,
  last_error       TEXT,
  created_at       TEXT NOT NULL,
  UNIQUE(user_id, template_key, subject, available_at),
  FOREIGN KEY(user_id) REFERENCES users(user_id)
);
CREATE INDEX IF NOT EXISTS idx_notification_queue_status
  ON notification_queue(status, available_at);

-- 超级管理员来源中心：只保存来源 URL 覆盖、开关与授权健康状态，
-- 不在数据库保存 WPS/腾讯文档/飞书的 Cookie 或明文密码。
CREATE TABLE IF NOT EXISTS source_overrides (
  source_id       TEXT PRIMARY KEY,
  source_url      TEXT,
  enabled         INTEGER NOT NULL DEFAULT 1,
  auth_state      TEXT NOT NULL DEFAULT 'unknown', -- healthy / reauth_required / invalid / unknown
  operator_note   TEXT,
  updated_by      TEXT NOT NULL,
  updated_at      TEXT NOT NULL
);

-- 登录型文档的云端授权会话。这里只保存会话生命周期与审计元数据；
-- 第三方密码永不进入数据库，浏览器授权状态由 SOURCE_AUTH_KEY 加密后存入私有数据目录。
CREATE TABLE IF NOT EXISTS source_authorization_sessions (
  session_id       TEXT PRIMARY KEY,
  source_id        TEXT NOT NULL,
  provider         TEXT NOT NULL,
  status           TEXT NOT NULL, -- starting / awaiting_scan / authorized / failed / expired / cancelled
  authorization_url TEXT NOT NULL,
  started_by       TEXT NOT NULL,
  created_at       TEXT NOT NULL,
  expires_at       TEXT NOT NULL,
  completed_at     TEXT,
  last_error       TEXT,
  interaction_mode TEXT NOT NULL DEFAULT 'qr', -- qr / feishu_sms
  worker_pid       INTEGER,
  updated_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_source_auth_sessions_provider
  ON source_authorization_sessions(provider, created_at);

-- 登录态只代表平台级凭据存在；每张表仍需逐一验证访问权限。
CREATE TABLE IF NOT EXISTS source_access_checks (
  source_id       TEXT PRIMARY KEY,
  state           TEXT NOT NULL, -- accessible / login_required / error
  checked_at      TEXT NOT NULL,
  error           TEXT
);

-- 一个提供商共享一次最小权限授权：3 个 WPS、3 个腾讯文档、2 个飞书分别复用各自会话。
-- encrypted_state_path 指向 DATA_DIR/source-auth 下的加密文件，接口永不返回该路径或密文。
CREATE TABLE IF NOT EXISTS source_credentials (
  provider          TEXT PRIMARY KEY,
  encrypted_state_path TEXT NOT NULL,
  key_fingerprint   TEXT NOT NULL,
  state             TEXT NOT NULL DEFAULT 'healthy', -- healthy / reauth_required / revoked
  granted_by        TEXT NOT NULL,
  granted_at        TEXT NOT NULL,
  last_verified_at  TEXT,
  expires_at        TEXT,
  last_error        TEXT,
  updated_at        TEXT NOT NULL
);

-- 来源状态(每日采集对各来源的成功/失败记录; 登录型来源不可直读时明示 unavailable)
-- state 诚实四态:
--   baseline_loaded : 仅静态基线已载入(无实时采集成功)
--   live_ok         : 本轮真实读到了该来源快照(客户端同步的真实导出)
--   unavailable     : 无登录态/无导入文件, 该登录态来源不可直读
--   error           : 解析/异常失败
-- capability 能力维度(用于四来源能力矩阵, 不随单次 run 改变):
--   direct      : 服务端可直接采集
--   client_sync : 依赖本地 Chrome 登录态, 需客户端同步真实导出
--   unavailable : 当前不可用
CREATE TABLE IF NOT EXISTS source_status (
  source_id           TEXT PRIMARY KEY,
  state               TEXT NOT NULL,
  capability          TEXT NOT NULL DEFAULT 'client_sync',
  detail              TEXT,
  last_success_at     TEXT,
  last_attempt_at     TEXT,
  last_successful_snapshot_at TEXT,
  consecutive_failures INTEGER DEFAULT 0,
  job_count           INTEGER DEFAULT 0,
  snapshot_tag        TEXT,
  updated_at          TEXT
);

-- 企业来源注册表：一个企业可以同时登记官网、ATS 职位板和公开发现入口。
-- source_id 稳定不变，tenant_key/board token 只描述公开租户，不保存登录凭据。
CREATE TABLE IF NOT EXISTS company_source_registry (
  source_id TEXT PRIMARY KEY,
  company_id TEXT NOT NULL,
  company_name TEXT NOT NULL,
  company_domain TEXT NOT NULL,
  careers_url TEXT NOT NULL,
  ats_type TEXT NOT NULL,
  tenant_key TEXT,
  country TEXT,
  source_priority INTEGER NOT NULL DEFAULT 50,
  discovery_source TEXT NOT NULL,
  review_status TEXT NOT NULL DEFAULT 'verified',
  sync_enabled INTEGER NOT NULL DEFAULT 1,
  access_status TEXT NOT NULL DEFAULT 'not_checked',
  health_status TEXT NOT NULL DEFAULT 'not_run',
  health_detail TEXT,
  last_success_at TEXT,
  last_attempt_at TEXT,
  last_job_count INTEGER NOT NULL DEFAULT 0,
  last_recruitment_count INTEGER NOT NULL DEFAULT 0,
  last_independent_job_count INTEGER NOT NULL DEFAULT 0,
  consecutive_failures INTEGER NOT NULL DEFAULT 0,
  last_snapshot_tag TEXT,
  processing_status TEXT NOT NULL DEFAULT 'ready',
  next_poll_at TEXT,
  retry_after_at TEXT,
  last_run_duration_ms INTEGER NOT NULL DEFAULT 0,
  last_error_code TEXT,
  source_quality_score REAL NOT NULL DEFAULT 0,
  field_completeness_score REAL NOT NULL DEFAULT 0,
  stability_score REAL NOT NULL DEFAULT 0,
  source_quality_factors TEXT NOT NULL DEFAULT '{}',
  source_quality_status TEXT NOT NULL DEFAULT 'WARNING',
  verified_at TEXT,
  verified_by TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(ats_type, tenant_key, company_domain)
);
CREATE INDEX IF NOT EXISTS idx_company_source_company ON company_source_registry(company_id);
CREATE INDEX IF NOT EXISTS idx_company_source_health ON company_source_registry(health_status, sync_enabled);
CREATE INDEX IF NOT EXISTS idx_company_source_review ON company_source_registry(review_status, created_at);
CREATE INDEX IF NOT EXISTS idx_company_source_quality
  ON company_source_registry(source_quality_status, source_quality_score DESC);

-- 自动发现候选池：只记录真实页面/岗位链接推导出的候选，不自动公开、不自动启用。
CREATE TABLE IF NOT EXISTS source_discovery_candidates (
  candidate_id TEXT PRIMARY KEY,
  company_id TEXT,
  company_name TEXT NOT NULL,
  company_domain TEXT NOT NULL,
  careers_url TEXT,
  detected_ats_type TEXT NOT NULL DEFAULT 'generic_site',
  tenant_key TEXT,
  discovery_source TEXT NOT NULL,
  evidence_url TEXT NOT NULL,
  confidence REAL NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'pending',
  reason TEXT,
  first_seen_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  occurrence_count INTEGER NOT NULL DEFAULT 1,
  reviewed_by TEXT,
  reviewed_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_source_discovery_evidence
  ON source_discovery_candidates(company_domain, detected_ats_type, COALESCE(tenant_key,''), evidence_url);
CREATE INDEX IF NOT EXISTS idx_source_discovery_status ON source_discovery_candidates(status, confidence DESC);

-- 公司与来源证据的多对多关联。同一集团招聘页可服务多个子公司，不能因为 URL
-- 相同就只把证据归给第一家公司。
CREATE TABLE IF NOT EXISTS company_source_evidence (
  company_id TEXT NOT NULL,
  company_name TEXT NOT NULL,
  evidence_url TEXT NOT NULL,
  evidence_domain TEXT NOT NULL,
  detected_ats_type TEXT NOT NULL DEFAULT 'generic_site',
  tenant_key TEXT,
  discovery_source TEXT NOT NULL,
  confidence REAL NOT NULL DEFAULT 0,
  first_seen_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  occurrence_count INTEGER NOT NULL DEFAULT 1,
  PRIMARY KEY(company_id,evidence_url)
);
CREATE INDEX IF NOT EXISTS idx_company_evidence_ats
  ON company_source_evidence(detected_ats_type,company_id);
CREATE INDEX IF NOT EXISTS idx_company_evidence_domain
  ON company_source_evidence(evidence_domain,company_id);

-- 公司来源资产池：完整保存从上游记录识别出的公司实体。
-- 这里允许只有表格证据、尚未核实官网的公司；只有 canonical_source_id 指向
-- company_source_registry 的已核实来源才会进入自动轮询。
CREATE TABLE IF NOT EXISTS company_source_assets (
  company_id TEXT PRIMARY KEY,
  company_name TEXT NOT NULL,
  identity_status TEXT NOT NULL DEFAULT 'source_backed',
  official_source_status TEXT NOT NULL DEFAULT 'pending_verification',
  detected_ats_type TEXT NOT NULL DEFAULT 'unknown',
  tenant_key TEXT,
  best_evidence_url TEXT,
  best_evidence_domain TEXT,
  canonical_source_id TEXT,
  evidence_sources TEXT NOT NULL DEFAULT '[]',
  evidence_url_count INTEGER NOT NULL DEFAULT 0,
  candidate_count INTEGER NOT NULL DEFAULT 0,
  recruitment_record_count INTEGER NOT NULL DEFAULT 0,
  active_recruitment_count INTEGER NOT NULL DEFAULT 0,
  independent_job_count INTEGER NOT NULL DEFAULT 0,
  current_open_job_count INTEGER NOT NULL DEFAULT 0,
  first_seen_at TEXT,
  last_seen_at TEXT,
  refreshed_at TEXT NOT NULL,
  FOREIGN KEY(canonical_source_id) REFERENCES company_source_registry(source_id)
);
CREATE INDEX IF NOT EXISTS idx_company_assets_status
  ON company_source_assets(official_source_status, company_name);
CREATE INDEX IF NOT EXISTS idx_company_assets_ats
  ON company_source_assets(detected_ats_type, company_name);
CREATE INDEX IF NOT EXISTS idx_company_assets_domain
  ON company_source_assets(best_evidence_domain);

-- 只有公司级招聘入口、尚未提供明确岗位名的结构化线索。
-- 线索进入公司来源治理和官网/ATS 发现，但绝不伪装成用户可见岗位。
CREATE TABLE IF NOT EXISTS source_company_leads (
  source_id TEXT NOT NULL,
  lead_key TEXT NOT NULL,
  company TEXT NOT NULL,
  industry TEXT,
  company_nature TEXT,
  batch TEXT,
  jiebie TEXT,
  apply_url TEXT,
  apply_instruction TEXT,
  recruit_status TEXT,
  first_seen_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  active INTEGER NOT NULL DEFAULT 1,
  PRIMARY KEY(source_id, lead_key)
);
CREATE INDEX IF NOT EXISTS idx_source_company_leads_company
  ON source_company_leads(company, active);
CREATE INDEX IF NOT EXISTS idx_source_company_leads_source
  ON source_company_leads(source_id, active);

-- 企业来源每轮同步审计：区分上游招聘信息数和用户可见独立岗位数。
CREATE TABLE IF NOT EXISTS company_source_sync_runs (
  run_id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_id TEXT NOT NULL,
  run_at TEXT NOT NULL,
  snapshot_tag TEXT,
  state TEXT NOT NULL,
  recruitment_count INTEGER NOT NULL DEFAULT 0,
  independent_job_count INTEGER NOT NULL DEFAULT 0,
  new_count INTEGER NOT NULL DEFAULT 0,
  changed_count INTEGER NOT NULL DEFAULT 0,
  closed_count INTEGER NOT NULL DEFAULT 0,
  reopened_count INTEGER NOT NULL DEFAULT 0,
  trigger_kind TEXT NOT NULL DEFAULT 'scheduler',
  adapter_type TEXT,
  duration_ms INTEGER NOT NULL DEFAULT 0,
  attempt_number INTEGER NOT NULL DEFAULT 1,
  error TEXT,
  FOREIGN KEY(source_id) REFERENCES company_source_registry(source_id)
);
CREATE INDEX IF NOT EXISTS idx_company_source_sync_runs
  ON company_source_sync_runs(source_id, run_at DESC);

-- 公司级双轨迁移状态。它与 company_source_registry 分离，确保来源注册、
-- 调度状态和线上切换决策互不覆盖；未登记公司等价于 LEGACY_ONLY。
CREATE TABLE IF NOT EXISTS company_source_migrations (
  company_id TEXT PRIMARY KEY,
  company_name TEXT NOT NULL,
  migration_state TEXT NOT NULL DEFAULT 'LEGACY_ONLY',
  previous_state TEXT,
  official_source_id TEXT,
  legacy_source_ids TEXT NOT NULL DEFAULT '[]',
  fallback_source_ids TEXT NOT NULL DEFAULT '[]',
  state_version INTEGER NOT NULL DEFAULT 1,
  consecutive_complete_successes INTEGER NOT NULL DEFAULT 0,
  last_complete_success_at TEXT,
  last_good_snapshot_id TEXT,
  last_diff_report_id TEXT,
  field_completeness REAL NOT NULL DEFAULT 0,
  match_rate REAL NOT NULL DEFAULT 0,
  rollback_ready INTEGER NOT NULL DEFAULT 1,
  manual_switch_approved_by TEXT,
  manual_switch_approved_at TEXT,
  official_primary_since TEXT,
  rollback_reason TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(official_source_id) REFERENCES company_source_registry(source_id)
);
CREATE INDEX IF NOT EXISTS idx_company_migration_state
  ON company_source_migrations(migration_state, updated_at);
CREATE INDEX IF NOT EXISTS idx_company_migration_source
  ON company_source_migrations(official_source_id, migration_state);

-- 一个官方招聘入口可能服务集团内多个公司实体；迁移按 company_id 独立控制。
CREATE TABLE IF NOT EXISTS company_migration_sources (
  company_id TEXT NOT NULL,
  source_id TEXT NOT NULL,
  source_role TEXT NOT NULL DEFAULT 'official_candidate',
  enabled INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY(company_id, source_id),
  FOREIGN KEY(company_id) REFERENCES company_source_migrations(company_id),
  FOREIGN KEY(source_id) REFERENCES company_source_registry(source_id)
);
CREATE INDEX IF NOT EXISTS idx_company_migration_sources_source
  ON company_migration_sources(source_id, enabled);

-- 每次官方来源同步的不可变结果。只有 COMPLETE_SUCCESS 会成为 last known good；
-- 请求失败、分页不完整、解析失败、空结果异常和骤降都只记审计，不改变线上岗位。
CREATE TABLE IF NOT EXISTS source_sync_snapshots (
  snapshot_id TEXT PRIMARY KEY,
  source_id TEXT NOT NULL,
  company_id TEXT NOT NULL,
  started_at TEXT NOT NULL,
  completed_at TEXT NOT NULL,
  outcome TEXT NOT NULL,
  is_complete INTEGER NOT NULL DEFAULT 0,
  page_count INTEGER NOT NULL DEFAULT 0,
  expected_page_count INTEGER,
  detail_total INTEGER NOT NULL DEFAULT 0,
  detail_succeeded INTEGER NOT NULL DEFAULT 0,
  detail_failed INTEGER NOT NULL DEFAULT 0,
  job_count INTEGER NOT NULL DEFAULT 0,
  previous_good_job_count INTEGER NOT NULL DEFAULT 0,
  drop_ratio REAL NOT NULL DEFAULT 0,
  payload_hash TEXT,
  error_code TEXT,
  error_detail TEXT,
  created_at TEXT NOT NULL,
  FOREIGN KEY(source_id) REFERENCES company_source_registry(source_id)
);
CREATE INDEX IF NOT EXISTS idx_source_snapshots_source
  ON source_sync_snapshots(source_id, completed_at DESC);
CREATE INDEX IF NOT EXISTS idx_source_snapshots_company
  ON source_sync_snapshots(company_id, completed_at DESC);
CREATE INDEX IF NOT EXISTS idx_source_snapshots_outcome
  ON source_sync_snapshots(outcome, completed_at DESC);

-- 来源记录版本层。jobs 继续是 canonical_job；影子同步只写本表，不覆盖 jobs。
-- import_batch/file/row/imported_at/raw_json 为原始来源可追溯字段。
CREATE TABLE IF NOT EXISTS source_job_record_versions (
  record_version_id TEXT PRIMARY KEY,
  snapshot_id TEXT NOT NULL,
  source_id TEXT NOT NULL,
  company_id TEXT NOT NULL,
  source_type TEXT NOT NULL,
  source_job_id TEXT NOT NULL,
  canonical_job_id TEXT,
  requisition_id TEXT,
  company TEXT,
  position TEXT,
  location TEXT,
  requirements TEXT,
  apply_url TEXT,
  canonical_url TEXT,
  normalized_position TEXT,
  normalized_location TEXT,
  body_fingerprint TEXT,
  record_status TEXT NOT NULL DEFAULT 'OPEN',
  import_batch_id TEXT,
  source_filename TEXT,
  source_row_number INTEGER,
  imported_at TEXT NOT NULL,
  payload_hash TEXT NOT NULL,
  raw_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE(snapshot_id, source_id, source_job_id),
  FOREIGN KEY(snapshot_id) REFERENCES source_sync_snapshots(snapshot_id)
);
CREATE INDEX IF NOT EXISTS idx_source_record_versions_source
  ON source_job_record_versions(source_id, source_job_id, imported_at DESC);
CREATE INDEX IF NOT EXISTS idx_source_record_versions_company
  ON source_job_record_versions(company_id, imported_at DESC);
CREATE INDEX IF NOT EXISTS idx_source_record_versions_canonical
  ON source_job_record_versions(canonical_job_id, imported_at DESC);

-- canonical_job(jobs) 与各来源记录版本的多对多关联。
CREATE TABLE IF NOT EXISTS canonical_job_source_links (
  canonical_job_id TEXT NOT NULL,
  record_version_id TEXT NOT NULL,
  source_relationship TEXT NOT NULL,
  match_method TEXT NOT NULL,
  match_confidence REAL NOT NULL DEFAULT 0,
  active INTEGER NOT NULL DEFAULT 1,
  linked_at TEXT NOT NULL,
  linked_by TEXT NOT NULL,
  PRIMARY KEY(canonical_job_id, record_version_id),
  FOREIGN KEY(canonical_job_id) REFERENCES jobs(job_id),
  FOREIGN KEY(record_version_id) REFERENCES source_job_record_versions(record_version_id)
);
CREATE INDEX IF NOT EXISTS idx_canonical_source_links_record
  ON canonical_job_source_links(record_version_id, active);

-- 每家公司每次影子对比的固定报告，支持切换前审计与批次汇总。
CREATE TABLE IF NOT EXISTS company_source_diff_reports (
  report_id TEXT PRIMARY KEY,
  company_id TEXT NOT NULL,
  company_name TEXT NOT NULL,
  source_id TEXT NOT NULL,
  snapshot_id TEXT NOT NULL,
  generated_at TEXT NOT NULL,
  legacy_job_count INTEGER NOT NULL DEFAULT 0,
  official_job_count INTEGER NOT NULL DEFAULT 0,
  matched_count INTEGER NOT NULL DEFAULT 0,
  legacy_only_count INTEGER NOT NULL DEFAULT 0,
  official_only_count INTEGER NOT NULL DEFAULT 0,
  duplicate_count INTEGER NOT NULL DEFAULT 0,
  field_completeness REAL NOT NULL DEFAULT 0,
  match_rate REAL NOT NULL DEFAULT 0,
  sync_success_rate REAL NOT NULL DEFAULT 0,
  anomaly_source_count INTEGER NOT NULL DEFAULT 0,
  effective_jobs_before INTEGER NOT NULL DEFAULT 0,
  projected_jobs_after INTEGER NOT NULL DEFAULT 0,
  details_json TEXT NOT NULL DEFAULT '{}',
  FOREIGN KEY(snapshot_id) REFERENCES source_sync_snapshots(snapshot_id)
);
CREATE INDEX IF NOT EXISTS idx_company_diff_reports_company
  ON company_source_diff_reports(company_id, generated_at DESC);

-- 连续完整成功快照中的岗位缺失计数。异常/失败快照绝不增加 streak。
CREATE TABLE IF NOT EXISTS source_job_absence_streaks (
  source_id TEXT NOT NULL,
  source_job_key TEXT NOT NULL,
  canonical_job_id TEXT,
  consecutive_complete_absences INTEGER NOT NULL DEFAULT 0,
  last_complete_snapshot_id TEXT,
  updated_at TEXT NOT NULL,
  PRIMARY KEY(source_id, source_job_key)
);

-- 公司迁移状态变化的 append-only 审计和乐观锁回滚依据。
CREATE TABLE IF NOT EXISTS company_migration_events (
  event_id INTEGER PRIMARY KEY AUTOINCREMENT,
  company_id TEXT NOT NULL,
  from_state TEXT,
  to_state TEXT NOT NULL,
  state_version INTEGER NOT NULL,
  actor_user_id TEXT NOT NULL,
  reason TEXT,
  metadata_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_company_migration_events_company
  ON company_migration_events(company_id, created_at DESC);

-- 每家公司首次正式切换前的岗位服务基线。回滚只恢复这些状态；
-- 官方独有岗位继续保留在 jobs 中供审计，但 LEGACY_ONLY 时不对用户展示。
CREATE TABLE IF NOT EXISTS company_migration_job_baselines (
  company_id TEXT NOT NULL,
  job_id TEXT NOT NULL,
  was_legacy_present INTEGER NOT NULL DEFAULT 1,
  deadline_status TEXT,
  days_left INTEGER,
  recruit_status TEXT,
  captured_at TEXT NOT NULL,
  introduced_by_snapshot_id TEXT,
  PRIMARY KEY(company_id, job_id)
);
CREATE INDEX IF NOT EXISTS idx_company_migration_job_baselines_job
  ON company_migration_job_baselines(job_id, company_id);

-- 毕业生就业第一阶段：兼容 company 的通用用人单位实体。原 company_id/company
-- 及原始记录全部保留；任何自动合并只写候选证据，不改现有岗位外键或名称。
CREATE TABLE IF NOT EXISTS employer_entities (
  employer_id TEXT PRIMARY KEY,
  canonical_name TEXT NOT NULL,
  english_name TEXT,
  official_domain TEXT,
  entity_type TEXT NOT NULL DEFAULT 'OTHER',
  ownership_type TEXT,
  parent_employer_id TEXT,
  industry TEXT,
  country TEXT,
  province TEXT,
  city TEXT,
  target_regions TEXT NOT NULL DEFAULT '[]',
  employer_status TEXT NOT NULL DEFAULT 'ACTIVE',
  fresh_graduate_recruiting_status TEXT NOT NULL DEFAULT 'UNKNOWN',
  previous_graduate_recruiting_status TEXT NOT NULL DEFAULT 'UNKNOWN',
  fresh_graduate_fit_score REAL NOT NULL DEFAULT 0,
  previous_graduate_fit_score REAL NOT NULL DEFAULT 0,
  recruiting_activity_score REAL NOT NULL DEFAULT 0,
  source_control_score REAL NOT NULL DEFAULT 0,
  user_demand_score REAL NOT NULL DEFAULT 0,
  data_completeness_score REAL NOT NULL DEFAULT 0,
  monitoring_priority_score REAL NOT NULL DEFAULT 0,
  monitoring_tier TEXT NOT NULL DEFAULT 'TIER_3',
  mapping_status TEXT NOT NULL DEFAULT 'MAPPED',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(parent_employer_id) REFERENCES employer_entities(employer_id)
);
CREATE INDEX IF NOT EXISTS idx_employer_entity_type
  ON employer_entities(entity_type, canonical_name);
CREATE INDEX IF NOT EXISTS idx_employer_monitoring
  ON employer_entities(monitoring_tier, monitoring_priority_score DESC);

CREATE TABLE IF NOT EXISTS employer_aliases (
  alias_id TEXT PRIMARY KEY,
  employer_id TEXT NOT NULL,
  alias_name TEXT NOT NULL,
  alias_type TEXT NOT NULL DEFAULT 'SOURCE_NAME',
  normalized_alias TEXT NOT NULL,
  confidence REAL NOT NULL DEFAULT 1,
  evidence TEXT NOT NULL DEFAULT '{}',
  mapping_status TEXT NOT NULL DEFAULT 'VERIFIED',
  created_at TEXT NOT NULL,
  UNIQUE(employer_id, normalized_alias),
  FOREIGN KEY(employer_id) REFERENCES employer_entities(employer_id)
);
CREATE INDEX IF NOT EXISTS idx_employer_alias_lookup
  ON employer_aliases(normalized_alias, mapping_status);

CREATE TABLE IF NOT EXISTS employer_merge_evidence (
  evidence_id TEXT PRIMARY KEY,
  source_employer_id TEXT NOT NULL,
  target_employer_id TEXT NOT NULL,
  confidence REAL NOT NULL DEFAULT 0,
  evidence TEXT NOT NULL DEFAULT '{}',
  decision TEXT NOT NULL DEFAULT 'PENDING_REVIEW',
  reviewed_by TEXT,
  reviewed_at TEXT,
  created_at TEXT NOT NULL
);

-- 现有 company_source_registry 保持调度权威；本映射使同一来源可覆盖多个
-- 用人单位并分别声明应届/往届范围。
CREATE TABLE IF NOT EXISTS employer_source_mappings (
  employer_id TEXT NOT NULL,
  source_id TEXT NOT NULL,
  relationship_type TEXT NOT NULL DEFAULT 'RECRUITING_SOURCE',
  audience_scope TEXT NOT NULL DEFAULT 'UNKNOWN',
  coverage_scope TEXT NOT NULL DEFAULT '[]',
  is_primary INTEGER NOT NULL DEFAULT 0,
  valid_from TEXT,
  valid_to TEXT,
  confidence REAL NOT NULL DEFAULT 0,
  evidence TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY(employer_id, source_id, audience_scope),
  FOREIGN KEY(employer_id) REFERENCES employer_entities(employer_id),
  FOREIGN KEY(source_id) REFERENCES company_source_registry(source_id)
);
CREATE INDEX IF NOT EXISTS idx_employer_source_mapping_source
  ON employer_source_mappings(source_id, audience_scope);

CREATE TABLE IF NOT EXISTS recruitment_campaigns (
  campaign_id TEXT PRIMARY KEY,
  campaign_name TEXT NOT NULL,
  campaign_type TEXT NOT NULL DEFAULT 'OTHER',
  source_id TEXT,
  organizer_employer_id TEXT,
  audience_scope TEXT NOT NULL DEFAULT 'UNKNOWN',
  graduation_cohort TEXT,
  eligible_graduation_years TEXT NOT NULL DEFAULT '[]',
  graduation_year_start INTEGER,
  graduation_year_end INTEGER,
  maximum_years_since_graduation INTEGER,
  recruitment_season TEXT,
  application_start_at TEXT,
  application_deadline TEXT,
  exam_date TEXT,
  interview_period TEXT,
  target_regions TEXT NOT NULL DEFAULT '[]',
  target_degrees TEXT NOT NULL DEFAULT '[]',
  target_majors TEXT NOT NULL DEFAULT '[]',
  employment_status_requirements TEXT NOT NULL DEFAULT '[]',
  announcement_url TEXT,
  official_status TEXT NOT NULL DEFAULT 'UNKNOWN',
  first_seen_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  last_verified_at TEXT,
  content_hash TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(source_id) REFERENCES company_source_registry(source_id),
  FOREIGN KEY(organizer_employer_id) REFERENCES employer_entities(employer_id)
);

CREATE TABLE IF NOT EXISTS recruitment_announcements (
  announcement_id TEXT PRIMARY KEY,
  campaign_id TEXT,
  source_id TEXT,
  title TEXT NOT NULL,
  announcement_url TEXT NOT NULL,
  raw_content TEXT,
  audience_scope TEXT NOT NULL DEFAULT 'UNKNOWN',
  content_hash TEXT,
  official_status TEXT NOT NULL DEFAULT 'UNKNOWN',
  first_seen_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  last_verified_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(campaign_id) REFERENCES recruitment_campaigns(campaign_id),
  FOREIGN KEY(source_id) REFERENCES company_source_registry(source_id)
);

CREATE TABLE IF NOT EXISTS campaign_employers (
  campaign_id TEXT NOT NULL,
  employer_id TEXT NOT NULL,
  relationship_type TEXT NOT NULL DEFAULT 'PARTICIPATING_EMPLOYER',
  PRIMARY KEY(campaign_id, employer_id),
  FOREIGN KEY(campaign_id) REFERENCES recruitment_campaigns(campaign_id),
  FOREIGN KEY(employer_id) REFERENCES employer_entities(employer_id)
);

CREATE TABLE IF NOT EXISTS campaign_jobs (
  campaign_id TEXT NOT NULL,
  job_id TEXT NOT NULL,
  confidence REAL NOT NULL DEFAULT 1,
  evidence TEXT NOT NULL DEFAULT '{}',
  PRIMARY KEY(campaign_id, job_id),
  FOREIGN KEY(campaign_id) REFERENCES recruitment_campaigns(campaign_id),
  FOREIGN KEY(job_id) REFERENCES jobs(job_id)
);

-- 岗位资格旁路层：不参与现有 jobs 查询，保存规则版本、原文证据和复核状态。
CREATE TABLE IF NOT EXISTS job_graduate_eligibility (
  job_id TEXT PRIMARY KEY,
  current_student_eligible INTEGER,
  fresh_graduate_eligible INTEGER,
  previous_graduate_eligible INTEGER,
  audience_type TEXT NOT NULL DEFAULT 'UNCERTAIN',
  eligible_graduation_years TEXT NOT NULL DEFAULT '[]',
  graduation_year_start INTEGER,
  graduation_year_end INTEGER,
  maximum_years_since_graduation INTEGER,
  work_experience_min INTEGER,
  work_experience_max INTEGER,
  employment_status_requirements TEXT NOT NULL DEFAULT '[]',
  eligibility_confidence REAL NOT NULL DEFAULT 0,
  eligibility_positive_evidence TEXT NOT NULL DEFAULT '[]',
  eligibility_negative_evidence TEXT NOT NULL DEFAULT '[]',
  eligibility_review_required INTEGER NOT NULL DEFAULT 1,
  raw_requirement_text TEXT,
  raw_eligibility_text TEXT,
  raw_announcement_text TEXT,
  classifier_version TEXT NOT NULL,
  input_hash TEXT NOT NULL,
  classified_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(job_id) REFERENCES jobs(job_id)
);
CREATE INDEX IF NOT EXISTS idx_job_graduate_audience
  ON job_graduate_eligibility(audience_type, eligibility_review_required);

-- 切换最小单位：用人单位 + 目标人群。公司级旧表仍保留用于兼容。
CREATE TABLE IF NOT EXISTS employer_audience_migrations (
  employer_id TEXT NOT NULL,
  audience_scope TEXT NOT NULL,
  migration_state TEXT NOT NULL DEFAULT 'LEGACY_ONLY',
  previous_state TEXT,
  official_source_id TEXT,
  legacy_source_ids TEXT NOT NULL DEFAULT '[]',
  fallback_source_ids TEXT NOT NULL DEFAULT '[]',
  state_version INTEGER NOT NULL DEFAULT 1,
  consecutive_complete_successes INTEGER NOT NULL DEFAULT 0,
  last_complete_success_at TEXT,
  last_good_snapshot_id TEXT,
  last_diff_report_id TEXT,
  field_completeness REAL NOT NULL DEFAULT 0,
  match_rate REAL NOT NULL DEFAULT 0,
  rollback_ready INTEGER NOT NULL DEFAULT 1,
  manual_switch_approved_by TEXT,
  manual_switch_approved_at TEXT,
  rollback_reason TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY(employer_id, audience_scope),
  FOREIGN KEY(employer_id) REFERENCES employer_entities(employer_id),
  FOREIGN KEY(official_source_id) REFERENCES company_source_registry(source_id)
);
CREATE INDEX IF NOT EXISTS idx_employer_audience_migration_state
  ON employer_audience_migrations(audience_scope, migration_state, updated_at);

CREATE TABLE IF NOT EXISTS employer_audience_diff_reports (
  report_id TEXT PRIMARY KEY,
  employer_id TEXT NOT NULL,
  audience_scope TEXT NOT NULL,
  source_id TEXT NOT NULL,
  snapshot_id TEXT,
  legacy_job_count INTEGER NOT NULL DEFAULT 0,
  official_job_count INTEGER NOT NULL DEFAULT 0,
  matched_count INTEGER NOT NULL DEFAULT 0,
  legacy_only_count INTEGER NOT NULL DEFAULT 0,
  official_only_count INTEGER NOT NULL DEFAULT 0,
  duplicate_count INTEGER NOT NULL DEFAULT 0,
  eligibility_conflict_count INTEGER NOT NULL DEFAULT 0,
  graduation_year_conflict_count INTEGER NOT NULL DEFAULT 0,
  field_completeness REAL NOT NULL DEFAULT 0,
  sync_success_rate REAL NOT NULL DEFAULT 0,
  anomaly_count INTEGER NOT NULL DEFAULT 0,
  details_json TEXT NOT NULL DEFAULT '{}',
  generated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS employer_opportunity_scores (
  employer_id TEXT PRIMARY KEY,
  score REAL NOT NULL DEFAULT 0,
  ranking INTEGER,
  early_career_fit REAL NOT NULL DEFAULT 0,
  recruiting_activity REAL NOT NULL DEFAULT 0,
  source_quality REAL NOT NULL DEFAULT 0,
  career_value REAL NOT NULL DEFAULT 0,
  user_interest REAL NOT NULL DEFAULT 0,
  evidence_json TEXT NOT NULL DEFAULT '{}',
  monitoring_tier TEXT NOT NULL DEFAULT 'TIER_3',
  calculated_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(employer_id) REFERENCES employer_entities(employer_id)
);
CREATE INDEX IF NOT EXISTS idx_employer_opportunity_score
  ON employer_opportunity_scores(score DESC, monitoring_tier);

CREATE TABLE IF NOT EXISTS audience_snapshot_counts (
  snapshot_id TEXT NOT NULL,
  employer_id TEXT NOT NULL,
  audience_scope TEXT NOT NULL,
  job_count INTEGER NOT NULL DEFAULT 0,
  is_complete INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  PRIMARY KEY(snapshot_id, employer_id, audience_scope),
  FOREIGN KEY(snapshot_id) REFERENCES source_sync_snapshots(snapshot_id)
);

-- 兼容命名：现有 jobs 与 company_source_registry 分别是 canonical job 和来源注册权威。
CREATE VIEW IF NOT EXISTS canonical_jobs AS SELECT * FROM jobs;
CREATE VIEW IF NOT EXISTS employer_source_registry AS
  SELECT source_id,
         company_name || ' · ' || ats_type AS source_name,
         careers_url AS source_url,
         company_domain AS source_domain,
         CASE WHEN ats_type IN ('greenhouse','lever','ashby','workday','smartrecruiters',
              'workable','teamtailor','jobvite','icims','recruitee','personio','bamboohr',
              'oracle_recruiting','sap_successfactors','eightfold') THEN 'ATS_BOARD'
              ELSE 'EMPLOYER_CAREERS_SITE' END AS source_type,
         'EMPLOYER' AS source_scope, 'UNKNOWN' AS audience_scope, ats_type, tenant_key,
         NULL AS board_token, ats_type AS parser_type, 'PUBLIC_API' AS access_mode,
         1 AS is_official, 1 AS is_canonical, 0 AS is_discovery_source,
         0 AS is_fallback_source, 1.0 AS source_confidence,
         review_status AS source_status, health_status, NULL AS sync_frequency,
         'TIER_2' AS monitoring_tier, verified_at AS last_verified_at,
         last_attempt_at AS last_sync_at, last_success_at, NULL AS last_failure_at,
         consecutive_failures, last_job_count, last_job_count AS current_job_count,
         created_at, updated_at
    FROM company_source_registry;

-- 来源级出现轨迹: 每个来源内某条岗位的“出现/消失”记录。
-- 单来源消失不得直接关岗; 仅在多来源联合证据下才可标记待关闭/关闭。
CREATE TABLE IF NOT EXISTS job_source_occurrences (
  source_id TEXT NOT NULL,
  source_job_key TEXT NOT NULL,
  job_id TEXT NOT NULL,
  first_seen_at TEXT,
  last_seen_at TEXT,
  last_successful_snapshot_at TEXT,
  active INTEGER DEFAULT 1,
  PRIMARY KEY (source_id, source_job_key)
);
CREATE INDEX IF NOT EXISTS idx_jso_job ON job_source_occurrences(job_id);
CREATE INDEX IF NOT EXISTS idx_jso_src ON job_source_occurrences(source_id);

-- 客户端同步上传: 防重放 nonce(验收 #一.4)
CREATE TABLE IF NOT EXISTS sync_nonces (
  nonce    TEXT PRIMARY KEY,
  exp_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_nonce_exp ON sync_nonces(exp_at);

-- 每台可信本地同步客户端使用独立身份。高熵密钥仅来自进程环境；
-- 数据库只保留不可逆 SHA-256 摘要用于配置漂移审计和单客户端撤销。
CREATE TABLE IF NOT EXISTS sync_clients (
  client_id TEXT PRIMARY KEY,
  client_name TEXT NOT NULL,
  operator_name TEXT NOT NULL,
  secret_hash TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'ACTIVE',
  created_at TEXT NOT NULL,
  last_seen_at TEXT,
  revoked_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_sync_clients_operator
  ON sync_clients(operator_name,status);

-- 客户端上传收据：幂等键只允许对应同一 payload，重复提交返回原结果。
CREATE TABLE IF NOT EXISTS sync_upload_receipts (
  idempotency_key TEXT PRIMARY KEY,
  client_id TEXT NOT NULL,
  payload_hash TEXT NOT NULL,
  status TEXT NOT NULL,
  dry_run INTEGER NOT NULL DEFAULT 0,
  response_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  completed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_sync_receipts_client
  ON sync_upload_receipts(client_id, created_at DESC);

-- v2 回执保留旧表兼容，同时把幂等边界改为客户端级并由唯一约束仲裁并发。
CREATE TABLE IF NOT EXISTS sync_upload_receipts_v2 (
  receipt_id TEXT PRIMARY KEY,
  client_id TEXT NOT NULL,
  operator_name TEXT NOT NULL,
  idempotency_key TEXT NOT NULL,
  request_hash TEXT NOT NULL,
  payload_hash TEXT NOT NULL,
  batch_id TEXT NOT NULL,
  sync_mode TEXT NOT NULL DEFAULT 'FULL_SNAPSHOT',
  status TEXT NOT NULL,
  dry_run INTEGER NOT NULL DEFAULT 0,
  response_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  completed_at TEXT,
  UNIQUE(client_id,idempotency_key),
  FOREIGN KEY(client_id) REFERENCES sync_clients(client_id)
);
CREATE INDEX IF NOT EXISTS idx_sync_receipts_v2_status
  ON sync_upload_receipts_v2(status,created_at);

-- 相同来源、相同标准数据包即使由不同客户端提交，也只能预留一次。
CREATE TABLE IF NOT EXISTS sync_source_uploads (
  source_upload_id TEXT PRIMARY KEY,
  source_id TEXT NOT NULL,
  source_payload_hash TEXT NOT NULL,
  snapshot_scope TEXT NOT NULL,
  receipt_id TEXT NOT NULL,
  client_id TEXT NOT NULL,
  batch_id TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'STAGED',
  created_at TEXT NOT NULL,
  committed_at TEXT,
  UNIQUE(source_id,source_payload_hash,snapshot_scope),
  FOREIGN KEY(receipt_id) REFERENCES sync_upload_receipts_v2(receipt_id),
  FOREIGN KEY(client_id) REFERENCES sync_clients(client_id)
);
CREATE INDEX IF NOT EXISTS idx_sync_source_uploads_receipt
  ON sync_source_uploads(receipt_id,status);

-- 来源记录不可变修订历史与同一 source_updated_at 的冲突审计。
CREATE TABLE IF NOT EXISTS source_record_revisions (
  revision_id TEXT PRIMARY KEY,
  source_id TEXT NOT NULL,
  source_record_key TEXT NOT NULL,
  job_id TEXT NOT NULL,
  revision_number INTEGER NOT NULL,
  content_hash TEXT NOT NULL,
  source_updated_at TEXT,
  raw_json TEXT NOT NULL,
  uploaded_by TEXT,
  created_at TEXT NOT NULL,
  UNIQUE(source_id,source_record_key,revision_number)
);
CREATE INDEX IF NOT EXISTS idx_source_record_revisions_job
  ON source_record_revisions(job_id,created_at);

CREATE TABLE IF NOT EXISTS source_record_conflicts (
  conflict_id TEXT PRIMARY KEY,
  source_id TEXT NOT NULL,
  source_record_key TEXT NOT NULL,
  job_id TEXT NOT NULL,
  existing_content_hash TEXT NOT NULL,
  incoming_content_hash TEXT NOT NULL,
  source_updated_at TEXT,
  existing_raw_json TEXT NOT NULL,
  incoming_raw_json TEXT NOT NULL,
  uploaded_by TEXT,
  status TEXT NOT NULL DEFAULT 'PENDING',
  created_at TEXT NOT NULL,
  UNIQUE(source_id,source_record_key,incoming_content_hash)
);
CREATE INDEX IF NOT EXISTS idx_source_record_conflicts_status
  ON source_record_conflicts(status,created_at);

-- 人工或官方核实字段覆盖。普通表格更新不能覆盖仍有效的高优先级值。
CREATE TABLE IF NOT EXISTS field_overrides (
  override_id TEXT PRIMARY KEY,
  target_type TEXT NOT NULL DEFAULT 'JOB',
  target_id TEXT NOT NULL,
  field_name TEXT NOT NULL,
  value TEXT NOT NULL,
  source_type TEXT NOT NULL,
  source_id TEXT,
  operator_id TEXT,
  confidence REAL NOT NULL DEFAULT 1,
  evidence TEXT NOT NULL DEFAULT '{}',
  verified_at TEXT NOT NULL,
  created_at TEXT NOT NULL,
  superseded_at TEXT,
  UNIQUE(target_type,target_id,field_name,source_type,verified_at)
);
CREATE INDEX IF NOT EXISTS idx_field_overrides_active
  ON field_overrides(target_type,target_id,field_name,superseded_at);

CREATE TABLE IF NOT EXISTS sync_job_match_audit (
  match_id TEXT PRIMARY KEY,
  source_id TEXT NOT NULL,
  source_record_key TEXT NOT NULL,
  incoming_job_id TEXT NOT NULL,
  canonical_job_id TEXT,
  match_type TEXT NOT NULL,
  confidence REAL NOT NULL DEFAULT 0,
  evidence TEXT NOT NULL DEFAULT '{}',
  review_required INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  UNIQUE(source_id,source_record_key,incoming_job_id)
);
CREATE INDEX IF NOT EXISTS idx_sync_job_match_review
  ON sync_job_match_audit(match_type,review_required,created_at);

-- 客户端同步处理记录(验收 #一.7): 记录每次 cron 处理的最近快照 / “无新客户端快照”
CREATE TABLE IF NOT EXISTS sync_runs (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  run_at       TEXT NOT NULL,
  event        TEXT NOT NULL,        -- processed / no_new_snapshot
  snapshot     TEXT,                 -- 处理的快照文件名(无新则为空)
  new_jobs     INTEGER DEFAULT 0,
  changed_jobs INTEGER DEFAULT 0,
  detail       TEXT
);

-- 限流/冻结计数(基于 SQLite, 无 Redis)
CREATE TABLE IF NOT EXISTS rate_limits (
  id     INTEGER PRIMARY KEY AUTOINCREMENT,
  bucket TEXT NOT NULL,        -- 动作(login/register/invite_redeem/api_page/api_write/api_job_detail/api_today/api_sources)
  key    TEXT NOT NULL,        -- IP 或 user_id
  ts     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_rl_bucket_key ON rate_limits(bucket, key, ts);
