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
  job_collection  INTEGER DEFAULT 0              -- 1=岗位合集/招聘项目(宽泛职位), 0=具体岗位
);

-- 来源级原始字段记录(验收 #一.3): 每个来源对该岗位的原始字段快照, 支撑 sources 合并、
-- 字段冲突审计(不无审计「最后写入者覆盖」)、来源消失不删已有来源证据。
CREATE TABLE IF NOT EXISTS job_source_records (
  source_id     TEXT NOT NULL,
  job_id        TEXT NOT NULL,
  company       TEXT, position TEXT, location TEXT, industry TEXT, batch TEXT,
  jiebie_years  TEXT, requirements TEXT, apply_url TEXT, notice_url TEXT,
  deadline_at   TEXT, deadline_raw TEXT, recruit_status TEXT, apply_instruction TEXT,
  first_seen_at TEXT, last_seen_at TEXT,
  raw_json      TEXT,                            -- 该来源原始字段 JSON(审计用)
  PRIMARY KEY (source_id, job_id)
);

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
