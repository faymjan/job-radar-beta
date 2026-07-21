# -*- coding: utf-8 -*-
"""job-radar-beta v4 · 运行配置(无 Mac/绝对路径依赖, 全部相对或 /app/data)。

硬性安全纪律(对应验收要求):
- 删除演示/占位密钥兜底; SESSION_SECRET / SIGN_SECRET / CSRF_SECRET 缺失/为空/
  仍为演示值/过短(<16)时, 应用必须拒绝启动(进程退出码非 0)。
- 域名与 CORS 统一为 https://jobradar.rice.vin。
- SQLite 固定 /app/data/job-radar-beta.sqlite3, 宿主机绑定 /opt/job-radar-beta/data。
- 不引用任何本地开发机绝对路径。
"""
import os
import sys

APP_DIR = os.path.dirname(os.path.abspath(__file__))          # .../app
PROJECT_DIR = os.path.dirname(APP_DIR)                         # .../job-radar-beta (包根)

# ---------- 数据目录与数据库文件(持久化) ----------
# 容器内默认 /app/data; 宿主机通过卷挂载 /opt/job-radar-beta/data -> /app/data
DATA_DIR = os.environ.get("JOBRADAR_DATA_DIR", "/app/data")
DB_PATH = os.path.join(DATA_DIR, "job-radar-beta.sqlite3")
# 真实基线岗位池(已验收的四来源合并去重结果); 取代旧的合成种子样本。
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

class FatalConfig(Exception):
    """配置致命错误: 应用必须拒绝启动。"""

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
    return SECRETS

# ---------- DeepSeek(可选; 缺失则规则降级) ----------
DEEPSEEK_API_KEY = (os.environ.get("DEEPSEEK_API_KEY") or "").strip()
DEEPSEEK_BASE = os.environ.get("DEEPSEEK_BASE", "https://api.deepseek.com").rstrip("/")
DEEPSEEK_MODEL = os.environ.get("DEEPSEEK_MODEL", "deepseek-chat")

# 评分模型版本(变更触发全量重评)
MODEL_VERSION = "score-v4.1"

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

# 单容器离线运行模式标记(便于健康/状态接口展示)
DEPLOY_KIND = "sqlite-single-container"

# ---------- 真实来源(四来源; 均需登录态, 服务器端不可直读) ----------
# requires_login=True 的来源在服务器无登录态时, collect 必须明确记录 unavailable 状态,
# 绝不回填合成数据、绝不伪造成功。
SOURCES = [
    {"id": "td1",     "name": "腾讯文档·2027届校招信息汇总表", "requires_login": True, "kind": "tencent_doc"},
    {"id": "td4",     "name": "腾讯文档·2027秋招提前批+正式批", "requires_login": True, "kind": "tencent_doc"},
    {"id": "fs24",    "name": "飞书·24–26届校招",              "requires_login": True, "kind": "feishu"},
    {"id": "xiaolin", "name": "飞书·小林多附表",                "requires_login": True, "kind": "feishu"},
]

# ---------- 限流 / 冻结(基于 SQLite 计数, 无 Redis) ----------
# bucket: 动作; max: 窗口内最大次数; window: 滑动窗口秒数
# 验收 #六: 列表/详情/今日/来源分页与读取分别限流; 降低每分钟可读条数; 限制连续翻页与详情遍历。
RATE_LIMITS = {
    "login":         {"max": 12,  "window": 300},    # 每 IP 每 5 分钟
    "register":      {"max": 5,   "window": 3600},   # 每 IP 每小时
    "invite_redeem": {"max": 5,   "window": 3600},   # 每 IP 每小时
    "api_write":     {"max": 40,  "window": 60},     # 每用户每分钟(写操作)
    "api_jobs":      {"max": 40,  "window": 60},     # 每用户每分钟(岗位列表/为我推荐/即将截止 读取)
    "api_job_detail": {"max": 60, "window": 60},     # 每用户每分钟(岗位详情; 单独计, 便于探测连续读取)
    "api_today":     {"max": 30,  "window": 60},     # 每用户每分钟(今日更新)
    "api_sources":   {"max": 30,  "window": 60},     # 每用户每分钟(来源状态)
    "sync_upload":   {"max": 20,  "window": 3600},   # 每 IP 每小时(客户端同步上传; 防滥用)
}
# 连续失败达到该次数 → 冻结该 bucket 一段时间(防止爆破/异常批量)
FREEZE_THRESHOLD = 5
FREEZE_SECONDS = 1800
# 异常分页/批量读取判定: 单次请求 page_size 触顶且短时间内高频翻页
ABUSE_PAGE_SIZE = 50        # 单次最大页
DEFAULT_PAGE_SIZE = 20      # 默认每页

def schema_path():
    return os.path.join(APP_DIR, "schema.sql")
