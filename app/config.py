# -*- coding: utf-8 -*-
"""job-radar-beta v4 · 运行配置(无 Mac/绝对路径依赖, 全部相对或 /app/data)。

硬性安全纪律(对应验收要求):
- 删除演示/占位密钥兜底; SESSION_SECRET / SIGN_SECRET / CSRF_SECRET 缺失/为空/
  仍为演示值/过短(<16)时, 应用必须拒绝启动(进程退出码非 0)。
- 域名与 CORS 统一为 https://jobradar.rice.vin。
- PostgreSQL 是正式运行后端；SQLite 仅用于兼容测试和历史迁移。
- 不引用任何本地开发机绝对路径。
"""
import os
import sys
import json
import hashlib

APP_DIR = os.path.dirname(os.path.abspath(__file__))          # .../app
PROJECT_DIR = os.path.dirname(APP_DIR)                         # .../job-radar-beta (包根)

# ---------- 数据目录与数据库文件(持久化) ----------
# 容器内默认 /app/data; 宿主机通过卷挂载 /opt/job-radar-beta/data -> /app/data
DATA_DIR = os.environ.get("JOBRADAR_DATA_DIR", "/app/data")
DB_PATH = os.environ.get(
    "SQLITE_DATABASE_PATH", os.path.join(DATA_DIR, "job-radar-beta.sqlite3"))

# Database backend selection is consumed centrally by app/db. Missing
# PostgreSQL configuration fails startup and never creates a fallback SQLite
# database. Compatibility tests must select SQLite explicitly.
DATABASE_BACKEND = os.environ.get("DATABASE_BACKEND", "postgresql").strip().lower()
DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
DB_POOL_MIN_SIZE = int(os.environ.get("DB_POOL_MIN_SIZE", "1"))
DB_POOL_MAX_SIZE = int(os.environ.get("DB_POOL_MAX_SIZE", "10"))
DB_CONNECT_TIMEOUT = float(os.environ.get("DB_CONNECT_TIMEOUT", "10"))
DB_STATEMENT_TIMEOUT = int(os.environ.get("DB_STATEMENT_TIMEOUT", "15000"))
CATALOG_AGGREGATE_CACHE_TTL_SECONDS = max(
    5, min(int(os.environ.get("CATALOG_AGGREGATE_CACHE_TTL_SECONDS", "60")), 300))
# 真实基线岗位池（历史四来源合并去重结果）；新增文档源通过客户端导出增量进入。
# 正式岗位数据只允许来自此真实池, 绝不使用合成岗位。
BASELINE_PATH = os.environ.get("JOBRADAR_BASELINE_PATH", os.path.join(APP_DIR, "baseline_jobs.json"))
# 真实池原始文件(服务器运维可用 import-baseline --path 指定); 不随包发布。
BASELINE_POOL_PATH = os.environ.get("JOBRADAR_BASELINE_POOL_PATH", "")

# 运行时子目录(全部落在 /app/data 下, 由卷挂载到宿主机 /opt/job-radar-beta/data)
BACKUP_DIR = os.path.join(DATA_DIR, "backups")
UPLOAD_DIR = os.path.join(DATA_DIR, "uploads")
REPORTS_DIR = os.path.join(DATA_DIR, "reports")
LOGS_DIR = os.path.join(DATA_DIR, "logs")

# ---------- 域名与 CORS(统一) ----------
DOMAIN = os.environ.get("JOBRADAR_DOMAIN", "https://jobradar.rice.vin").rstrip("/")
ALLOWED_ORIGIN = DOMAIN
SITE_DOMAIN = DOMAIN.split("://", 1)[-1]   # jobradar.rice.vin

# ---------- 端口 ----------
APP_PORT = int(os.environ.get("JOBRADAR_PORT", "38080"))

# ---------- 监听地址 ----------
# 容器内监听 0.0.0.0:38080; 由 compose 仅映射到宿主机 127.0.0.1:38080(回环)。
APP_BIND_HOST = os.environ.get("JOBRADAR_BIND", "0.0.0.0")
ENABLE_JOBS_NEXT = os.environ.get("JOBRADAR_ENABLE_JOBS_NEXT", "1").strip() == "1"

# Local browser acceptance may involve several accounts sharing 127.0.0.1.
# The opt-in stays fail-closed unless all three gates are present.
JOBRADAR_ENVIRONMENT = os.environ.get("JOBRADAR_ENVIRONMENT", "production").strip().lower()
LOCAL_LOGIN_TEST_EMAILS = frozenset(
    value.strip().lower() for value in
    os.environ.get("LOCAL_LOGIN_TEST_EMAILS", "").split(",") if value.strip())
_LOCAL_BIND_HOSTS = frozenset(("127.0.0.1", "localhost", "::1"))
ALLOW_LOCAL_LOGIN_TESTING = bool(
    os.environ.get("ALLOW_LOCAL_LOGIN_TESTING", "0").strip() == "1"
    and JOBRADAR_ENVIRONMENT == "development"
    and APP_BIND_HOST.strip().lower() in _LOCAL_BIND_HOSTS
    and LOCAL_LOGIN_TEST_EMAILS)
PERFORMANCE_METRICS_ENABLED = bool(
    os.environ.get("JOBRADAR_PERFORMANCE_METRICS", "0").strip() == "1"
    and JOBRADAR_ENVIRONMENT == "development"
    and APP_BIND_HOST.strip().lower() in _LOCAL_BIND_HOSTS
)


def login_rate_key(ip, email):
    """Return an account-scoped failure key without exposing the email."""
    normalized_ip = str(ip or "").strip().lower()
    normalized_email = str(email or "").strip().lower()
    if not normalized_email:
        return normalized_ip
    digest = hashlib.sha256(normalized_email.encode("utf-8")).hexdigest()[:20]
    prefix = "local-login" if (
        ALLOW_LOCAL_LOGIN_TESTING
        and normalized_ip in _LOCAL_BIND_HOSTS
        and normalized_email in LOCAL_LOGIN_TEST_EMAILS
    ) else "login"
    return prefix + ":" + normalized_ip + ":" + digest

# ---------- 毕业生就业数据自主化 Feature Flags ----------
# 分类与来源发现先写旁路证据；任何用户可见筛选、来源切换均默认关闭。
ENABLE_EMPLOYER_ENTITY_MAPPING = os.environ.get(
    "ENABLE_EMPLOYER_ENTITY_MAPPING", "1").strip() == "1"
ENABLE_GRADUATE_ELIGIBILITY_CLASSIFICATION = os.environ.get(
    "ENABLE_GRADUATE_ELIGIBILITY_CLASSIFICATION", "1").strip() == "1"
ENABLE_FRESH_GRADUATE_VIEW = os.environ.get(
    "ENABLE_FRESH_GRADUATE_VIEW", "0").strip() == "1"
ENABLE_PREVIOUS_GRADUATE_VIEW = os.environ.get(
    "ENABLE_PREVIOUS_GRADUATE_VIEW", "0").strip() == "1"
ENABLE_AUDIENCE_FILTERING = os.environ.get(
    "ENABLE_AUDIENCE_FILTERING", "0").strip() == "1"
ENABLE_SOURCE_DISCOVERY = os.environ.get(
    "ENABLE_SOURCE_DISCOVERY", "1").strip() == "1"
ENABLE_SHADOW_SYNC = os.environ.get(
    "ENABLE_SHADOW_SYNC", "0").strip() == "1"
ENABLE_OFFICIAL_PRIMARY_SWITCH = os.environ.get(
    "ENABLE_OFFICIAL_PRIMARY_SWITCH", "0").strip() == "1"
ENABLE_AUTO_SOURCE_FALLBACK = os.environ.get(
    "ENABLE_AUTO_SOURCE_FALLBACK", "1").strip() == "1"
# Beta 收口阶段的旁路读取开关。默认关闭，避免未完成融合影响普通用户。
ENABLE_HYBRID_JOB_READ = os.environ.get(
    "ENABLE_HYBRID_JOB_READ", "1").strip() == "1"
# Company identity quality is backfilled independently from canonical identity.
# The Beta public scope always applies the location-or-recruitment-region rule;
# this flag remains only as a compatibility/reporting signal for old callers.
ENFORCE_COMPANY_PUBLIC_QUALITY = os.environ.get(
    "ENFORCE_COMPANY_PUBLIC_QUALITY", "0").strip() == "1"
HYBRID_READ_TEST_EMAILS = tuple(
    value.strip().lower()
    for value in os.environ.get("HYBRID_READ_TEST_EMAILS", "").split(",")
    if value.strip()
)

# ---------- 密钥(强制) ----------
# 验收 #一.4: 在原有三密钥基础上新增 SYNC_SECRET(客户端→服务端安全上传签名密钥)。
# 四密钥任一缺失/为空/演示值/过短(<16) → 应用拒绝启动。
REQUIRED_SECRETS = ("SESSION_SECRET", "SIGN_SECRET", "CSRF_SECRET", "SYNC_SECRET")
# 这些值与“演示/占位”同义, 一律视为非法。
DEMO_SECRET_VALUES = {
    "", "demo", "changeme", "test", "secret", "password",
    "DEMO_BACKUP_SECRET_X_do_not_use", "develop", "123456",
    "0000000000000000", "abcdefghijklmnop",
}

# ---------- 客户端同步上传安全参数(验收 #一.4) ----------
SYNC_MAX_BODY_MB = int(os.environ.get("SYNC_MAX_BODY_MB", "20"))   # 单次上传体上限(MB)
SYNC_TS_TOLERANCE = int(os.environ.get("SYNC_TS_TOLERANCE", "300"))  # 时间戳新鲜度容差(秒)
SYNC_NONCE_TTL = int(os.environ.get("SYNC_NONCE_TTL", "86400"))      # nonce 防重放窗口(秒)
SYNC_CLIENT_ID = os.environ.get("SYNC_CLIENT_ID", "default-client")  # 客户端标识(可多机)
SYNC_CLIENT_SECRETS_JSON = (os.environ.get("SYNC_CLIENT_SECRETS_JSON") or "").strip()


def sync_client_credential(client_id):
    """Return one configured client credential without persisting its secret.

    Production can configure a JSON object such as
    ``{"FAYMEG_MAC":{"secret":"...","operator_name":"Faymeg"}}``.  When the
    object is absent, the legacy shared ``SYNC_SECRET`` path remains available
    for one-client installations and existing local tests.
    """
    client_id = str(client_id or "").strip()
    if SYNC_CLIENT_SECRETS_JSON:
        try:
            configured = json.loads(SYNC_CLIENT_SECRETS_JSON)
        except (TypeError, ValueError):
            return None
        item = configured.get(client_id) if isinstance(configured, dict) else None
        if isinstance(item, str):
            item = {"secret": item}
        if not isinstance(item, dict):
            return None
        secret = str(item.get("secret") or "").strip()
        if len(secret) < 16:
            return None
        return {
            "client_id": client_id,
            "client_name": str(item.get("client_name") or client_id).strip()[:120],
            "operator_name": str(item.get("operator_name") or client_id).strip()[:120],
            "secret": secret,
        }
    if not SYNC_SECRET or len(SYNC_SECRET) < 16:
        return None
    return {
        "client_id": client_id,
        "client_name": client_id,
        "operator_name": os.environ.get("SYNC_OPERATOR_NAME", client_id).strip()[:120],
        "secret": SYNC_SECRET,
    }

class FatalConfig(Exception):
    """配置致命错误: 应用必须拒绝启动。"""


REGISTRATION_MODES = frozenset(("closed", "invite", "open"))
REGISTRATION_MODE = os.environ.get("REGISTRATION_MODE", "closed").strip().lower()
if REGISTRATION_MODE not in REGISTRATION_MODES:
    raise FatalConfig(
        "REGISTRATION_MODE must be one of: closed, invite, open")

def load_secrets():
    """读取并严格校验三个必需密钥。任一不满足即抛 FatalConfig。"""
    out = {}
    for name in REQUIRED_SECRETS:
        val = (os.environ.get(name) or "").strip()
        if not val:
            raise FatalConfig(f"缺少必需密钥 {name}: 请在环境中设置(≥16位随机值)。")
        if val in DEMO_SECRET_VALUES:
            raise FatalConfig(f"密钥 {name} 仍为演示/占位值, 禁止使用。请替换为随机密钥。")
        if len(val) < 16:
            raise FatalConfig(f"密钥 {name} 过短(长度 {len(val)} < 16), 存在暴力风险。请使用 ≥16 位随机值。")
        out[name] = val
    return out

# 模块加载时即校验(确保 import 阶段就失败, 不留“半启动”窗口)
try:
    SECRETS = load_secrets()
except FatalConfig as e:
    # 允许 import 成功(便于部分离线工具), 但 serve/collect 等真正入口会再次校验并退出。
    SECRETS = None
    _FATAL = e
else:
    _FATAL = None

# 便于运行时直接取用(服务端上传校验/客户端签名)。缺失时为空字符串(校验必然失败)。
SYNC_SECRET = (os.environ.get("SYNC_SECRET") or "").strip()

def require_secrets():
    """在真正启动服务/任务前调用; 不通过则直接 sys.exit(2)。"""
    if _FATAL is not None or SECRETS is None:
        msg = f"[FATAL] 密钥校验失败: {_FATAL or '未知'}\n" \
              f"        必须在环境中设置 SESSION_SECRET / SIGN_SECRET / CSRF_SECRET / SYNC_SECRET(各 ≥16 位随机值)。\n" \
              f"        禁止使用任何演示/占位值兜底。"
        sys.stderr.write(msg + "\n")
        sys.exit(2)
    if globals().get("SOURCE_AUTH_ENABLED") and len(globals().get("SOURCE_AUTH_KEY", "")) < 32:
        sys.stderr.write("[FATAL] SOURCE_AUTH_ENABLED=1 时必须设置独立的 SOURCE_AUTH_KEY（至少 32 位）。\n")
        sys.exit(2)
    return SECRETS

# ---------- DeepSeek(可选; 缺失则规则降级) ----------
DEEPSEEK_API_KEY = (os.environ.get("DEEPSEEK_API_KEY") or "").strip()
DEEPSEEK_BASE = os.environ.get("DEEPSEEK_BASE", "https://api.deepseek.com").rstrip("/")
# 2026-07-23 官方价格页：v4-flash 适合高频结构化/短建议，v4-pro 只处理模糊边界。
# 旧别名 deepseek-chat/reasoner 官方将于 2026-07-24 废弃，因此默认不再使用旧名。
DEEPSEEK_MODEL_FAST = os.environ.get("DEEPSEEK_MODEL_FAST", "deepseek-v4-flash")
DEEPSEEK_MODEL_QUALITY = os.environ.get("DEEPSEEK_MODEL_QUALITY", "deepseek-v4-pro")
DEEPSEEK_MODEL = os.environ.get("DEEPSEEK_MODEL", DEEPSEEK_MODEL_FAST)

# 评分模型版本(变更触发全量重评)
MODEL_VERSION = "score-v4.5-personality-phase1"

# 测试模式(仅单元测试/本地闭环验证时置 1)。生产环境必须为 0/未设置,
# 此时服务端拒绝任何携带 demo 标记的快照数据进入生产库(验收 #六)。
TEST_MODE = os.environ.get("JOBRADAR_TEST_MODE", "0").strip() == "1"

# 首次真实快照 reconcile/establish-live-baseline 模式(验收 #一.2, v4.2)。
# 默认开启(生产): 首次真实快照只对齐+审计, 不写今日新增/不通知(push_new=0),
# 分类新增(真正新增/字段解析改善/canonical ID漂移/历史/重复), 连续稳定后才开启新增推送。
# 闭环验证测试可置 JOBRADAR_RECONCILE_MODE=0 绕过(直接走 processed)。
RECONCILE_MODE = os.environ.get("JOBRADAR_RECONCILE_MODE", "1").strip() == "1"
# 开启新增推送前所需的连续稳定(new=0/changed=0)真实快照次数
STABLE_SNAPSHOTS_BEFORE_PUSH = int(os.environ.get("JOBRADAR_STABLE_BEFORE_PUSH", "1"))

# ---------- 公司级来源自有化迁移保护 ----------
# 所有官方来源先进入影子轨道。阈值只影响新增的 company migration 模型，
# 不改变 10 个文档来源的现有生产读取与导入行为。
SOURCE_MIGRATION_BATCH_SIZE = max(
    1, min(int(os.environ.get("JOBRADAR_SOURCE_MIGRATION_BATCH_SIZE", "20")), 1000))
SOURCE_MIN_COMPLETE_SUCCESSES = max(
    2, min(int(os.environ.get("JOBRADAR_SOURCE_MIN_COMPLETE_SUCCESSES", "3")), 10))
SOURCE_CLOSE_MISSING_SUCCESSES = max(
    2, min(int(os.environ.get("JOBRADAR_SOURCE_CLOSE_MISSING_SUCCESSES", "3")), 10))
SOURCE_DROP_REVIEW_RATIO = max(
    0.05, min(float(os.environ.get("JOBRADAR_SOURCE_DROP_REVIEW_RATIO", "0.30")), 0.95))
# Server-owned allow-list. A signed client may report completeness, but cannot
# unilaterally decide that a missing spreadsheet row means the job is offline.
SOURCE_ABSENCE_MEANS_INACTIVE = frozenset(
    value.strip()
    for value in os.environ.get("JOBRADAR_SOURCE_ABSENCE_MEANS_INACTIVE", "").split(",")
    if value.strip()
)
SOURCE_MIN_FIELD_COMPLETENESS = max(
    0.0, min(float(os.environ.get("JOBRADAR_SOURCE_MIN_FIELD_COMPLETENESS", "0.75")), 1.0))
SOURCE_MIN_MATCH_RATE = max(
    0.0, min(float(os.environ.get("JOBRADAR_SOURCE_MIN_MATCH_RATE", "0.60")), 1.0))
SOURCE_LAST_GOOD_MAX_AGE_HOURS = max(
    1, min(int(os.environ.get("JOBRADAR_SOURCE_LAST_GOOD_MAX_AGE_HOURS", "72")), 24 * 30))

# 正式运行使用外部 PostgreSQL；该值仅写入内部系统元数据。
DEPLOY_KIND = "postgresql-external"

# ---------- 登录型文档的云端授权代理 ----------
# 默认关闭；部署时必须同时配置 SOURCE_AUTH_KEY 并安装 auth runtime。
# SOURCE_AUTH_KEY 只用于加密隔离浏览器档案，不得与 SESSION/SIGN/SYNC 密钥复用。
SOURCE_AUTH_ENABLED = os.environ.get("SOURCE_AUTH_ENABLED", "0").strip() == "1"
SOURCE_AUTH_KEY = os.environ.get("SOURCE_AUTH_KEY", "").strip()
SOURCE_AUTH_HEADLESS = os.environ.get("SOURCE_AUTH_HEADLESS", "1").strip() != "0"
SOURCE_AUTH_TTL_MINUTES = max(3, min(int(os.environ.get("SOURCE_AUTH_TTL_MINUTES", "10")), 20))
SOURCE_BROWSER_EXECUTABLE = os.environ.get("SOURCE_BROWSER_EXECUTABLE", "").strip()

# ---------- 文档来源（原 8 个去重来源 + Chrome 新增 2 个） ----------
# requires_login=True 的来源在服务器无登录态时, collect 必须明确记录 unavailable 状态,
# 绝不回填合成数据、绝不伪造成功。
SOURCES = [
    {"id": "wps_summary", "name": "WPS·求职信息汇总表", "requires_login": True, "kind": "wps_sheet"},
    {"id": "td1",     "name": "腾讯文档·2027届校招信息汇总表", "requires_login": True, "kind": "tencent_doc"},
    {"id": "td_spring26", "name": "腾讯文档·2026届春招汇总表", "requires_login": True, "kind": "tencent_doc"},
    {"id": "wps_foreign_june", "name": "WPS·校招外企岗位六月指南", "requires_login": True, "kind": "wps_sheet"},
    {"id": "td4",     "name": "腾讯文档·2027秋招提前批+正式批", "requires_login": True, "kind": "tencent_doc"},
    {"id": "fs24",    "name": "飞书·24–26届校招",              "requires_login": True, "kind": "feishu"},
    {"id": "xiaolin", "name": "飞书·小林多附表",                "requires_login": True, "kind": "feishu"},
    {"id": "wps_foreign_july", "name": "WPS·校招外企岗位7月指南", "requires_login": True, "kind": "wps_sheet"},
    {"id": "fs27_early", "name": "飞书·27届秋招提前批招聘信息汇总表", "requires_login": True, "kind": "feishu"},
    {"id": "td27_delivery", "name": "腾讯文档·2027校招投递表", "requires_login": False, "kind": "tencent_doc"},
    {"id": "td_niuma_delivery", "name": "腾讯文档·牛马学姐2027校招投递表正式版", "requires_login": True, "kind": "tencent_doc"},
]

# 权威公开岗位来源候选清单。状态只表示适配器进度，不把“计划接入”
# 冒充为已采集。普通用户不会获取该目录或内部来源标识。
PUBLIC_SOURCE_CATALOG = [
    {"id": "ncss", "name": "国家大学生就业服务平台", "authority": "教育部",
     "url": "https://www.ncss.cn/", "status": "active", "scope": "高校毕业生单岗位"},
    {"id": "ats:greenhouse:figma", "name": "Figma 官方职位板", "authority": "Greenhouse 公开 API",
     "url": "https://www.figma.com/careers/", "status": "active", "scope": "企业官网单岗位"},
    {"id": "ats:greenhouse:canonical", "name": "Canonical 官方职位板", "authority": "Greenhouse 公开 API",
     "url": "https://canonical.com/careers", "status": "active", "scope": "企业官网单岗位"},
    {"id": "ats:greenhouse:coinbase", "name": "Coinbase 官方职位板", "authority": "Greenhouse 公开 API",
     "url": "https://www.coinbase.com/careers", "status": "active", "scope": "企业官网单岗位"},
    {"id": "ats:greenhouse:dropbox", "name": "Dropbox 官方职位板", "authority": "Greenhouse 公开 API",
     "url": "https://jobs.dropbox.com/", "status": "active", "scope": "企业官网单岗位"},
    {"id": "ats:greenhouse:coreweave", "name": "CoreWeave 官方职位板", "authority": "Greenhouse 公开 API",
     "url": "https://www.coreweave.com/careers", "status": "active", "scope": "企业官网单岗位"},
    {"id": "ats:greenhouse:appian", "name": "Appian 官方职位板", "authority": "Greenhouse 公开 API",
     "url": "https://careers.appian.com/", "status": "active", "scope": "企业官网单岗位"},
    {"id": "ats:lever:shieldai", "name": "Shield AI 官方职位板", "authority": "Lever 公开 API",
     "url": "https://shield.ai/careers/", "status": "active", "scope": "企业官网单岗位"},
    {"id": "ats:ashby:linear", "name": "Linear 官方职位板", "authority": "Ashby 公开 API",
     "url": "https://linear.app/careers", "status": "active", "scope": "企业官网单岗位"},
    {"id": "ats:ashby:ashby", "name": "Ashby 官方职位板", "authority": "Ashby 公开 API",
     "url": "https://www.ashbyhq.com/careers", "status": "active", "scope": "企业官网单岗位"},
    {"id": "mohrss-public", "name": "中国公共招聘网·招聘岗位", "authority": "人力资源社会保障部",
     "url": "https://job.mohrss.gov.cn/cjobs/jobinfolist/listJobinfolistIndex", "status": "adapter_planned", "scope": "社会招聘"},
    {"id": "mohrss-institution", "name": "中国公共招聘网·事业单位公开招聘", "authority": "人力资源社会保障部",
     "url": "https://job.mohrss.gov.cn/cjobs/institution/listInstitution", "status": "adapter_planned", "scope": "事业单位公告"},
    {"id": "newjobs", "name": "中国国家人才网", "authority": "人社部相关公共服务",
     "url": "https://www.newjobs.com.cn/", "status": "research", "scope": "综合招聘"},
    {"id": "jobonline", "name": "就业在线", "authority": "人社部公开就业服务体系",
     "url": "https://www.jobonline.cn/", "status": "research", "scope": "综合招聘"},
]

# ---------- 限流(存入当前数据库后端, 无 Redis) ----------
# bucket: 动作; max: 窗口内最大次数; window: 滑动窗口秒数
# 验收 #六: 列表/详情/今日/来源分页与读取分别限流; 降低每分钟可读条数; 限制连续翻页与详情遍历。
RATE_LIMITS = {
    "login_request": {"max": 40,  "window": 60},     # 每 IP 每分钟; 防异常机器高频请求
    "login":         {"max": 12,  "window": 300},    # 每账号/IP 错误密码短窗口
    "register":      {"max": 5,   "window": 3600},   # 每 IP 每小时
    "invite_redeem": {"max": 5,   "window": 3600},   # 每 IP 每小时
    "api_write":     {"max": 40,  "window": 60},     # 每用户每分钟(写操作)
    "api_jobs":      {"max": 40,  "window": 60},     # 每用户每分钟(岗位列表/为我推荐/即将截止 读取)
    "api_job_detail": {"max": 60, "window": 60},     # 每用户每分钟(岗位详情; 单独计, 便于探测连续读取)
    "api_today":     {"max": 30,  "window": 60},     # 每用户每分钟(今日更新)
    "api_sources":   {"max": 30,  "window": 60},     # 每用户每分钟(来源状态)
    "sync_upload":   {"max": 20,  "window": 3600},   # 每 IP 每小时(客户端同步上传; 防滥用)
}
# 异常分页/批量读取判定: 单次请求 page_size 触顶且短时间内高频翻页
ABUSE_PAGE_SIZE = 50        # 单次最大页
DEFAULT_PAGE_SIZE = 12      # 首屏默认每页；客户端仍可显式选择更大页
# 连续批量翻页保护。按用户统计“筛选组合 + 页码”的不同读取目标，防止登录后整库遍历。
# 管理员不受此限制；正常查看第一页、重复刷新同一页不会重复占用额度。
JOB_BROWSE_WINDOW_SECONDS = 900
JOB_BROWSE_DISTINCT_LIMIT_FREE = 24
JOB_BROWSE_DISTINCT_LIMIT_VIP = 48

def schema_path():
    return os.path.join(APP_DIR, "schema.sql")
