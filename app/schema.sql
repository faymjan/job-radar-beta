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
  record_kind     TEXT DEFAULT 'unresolved'       -- atomic / collection / unresolved; 计量单位始终是招聘信息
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
  company       TEXT, position TEXT, location TEXT, industry TEXT, company_nature TEXT, batch TEXT,
  jiebie_years  TEXT, requirements TEXT, apply_url TEXT, notice_url TEXT,
  deadline_at   TEXT, deadline_raw TEXT, recruit_status TEXT, apply_instruction TEXT,
  first_seen_at TEXT, last_seen_at TEXT,
  raw_json      TEXT,                            -- 该来源原始字段 JSON(审计用)
  PRIMARY KEY (source_id, job_id)
);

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
  updated_at    TEXT NOT NULL,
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
  worker_pid       INTEGER,
  updated_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_source_auth_sessions_provider
  ON source_authorization_sessions(provider, created_at);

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
