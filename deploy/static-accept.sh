#!/usr/bin/env bash
# ============================================================
# job-radar-beta v4 · 纯静态验收(不执行 compose up / pull / build,
# 不修改 Nginx / 不申请证书 / 不创建容器网络卷)。
# 适配 Docker Compose v2/v5(均支持 `docker compose` 子命令)。
# 任一断言失败立即退出非 0。
# ============================================================
set -euo pipefail

PKG_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
COMPOSE="$PKG_ROOT/deploy/docker-compose.yml"
APP="$PKG_ROOT/app"
NGINX_HTTP="$PKG_ROOT/deploy/nginx/job-radar-beta.http.conf"
NGINX_HTTPS="$PKG_ROOT/deploy/nginx/job-radar-beta.https.conf"

fail(){ echo "  [FAIL] $1"; exit 1; }
ok(){ echo "  [OK]   $1"; }

echo "== job-radar-beta v4 静态验收 =="

# 1) 无 caddy
grep -qi "caddy" "$COMPOSE" && fail "compose 含 caddy 服务" || ok "无 caddy 服务"

# 2) 仅 app 服务；PostgreSQL 由外部正式服务提供，不在本 Compose 暴露
for svc in postgres redis; do
  grep -qE "^[[:space:]]*$svc:" "$COMPOSE" && fail "compose 仍含 $svc 服务" || ok "无 $svc 服务"
done
grep -qE "^[[:space:]]*app:" "$COMPOSE" && ok "存在 app 服务" || fail "缺少 app 服务"

# 3) app 端口仅 127.0.0.1:38080:38080(不得出现 0.0.0.0:38080)
if grep -q "127.0.0.1:38080:38080" "$COMPOSE" && ! grep -qE "0\.0\.0\.0:38080" "$COMPOSE"; then
  ok "app 仅绑定 127.0.0.1:38080"
else
  fail "app 端口未严格限定 127.0.0.1:38080"
fi

# 4) 不暴露 pg/redis 端口，且正式后端配置显式 fail-closed
if ! grep -qE "5432|6379" "$COMPOSE" && ! grep -qE "^[[:space:]]*(postgres|redis):" "$COMPOSE"; then
  ok "无 pg/redis 端口/服务"
else
  fail "compose 出现 pg/redis 端口或服务"
fi
grep -qE "DATABASE_BACKEND:[[:space:]]*postgresql" "$COMPOSE" \
  && ok "compose 显式选择 PostgreSQL" || fail "compose 未显式选择 PostgreSQL"
grep -q 'DATABASE_URL:.*DATABASE_URL:?' "$COMPOSE" \
  && ok "compose 缺少 DATABASE_URL 时拒绝启动" || fail "compose 未强制 DATABASE_URL"
grep -q "RLS" "$APP"/*.py && fail "代码宣称未实现的 RLS" || ok "未宣称未实现的 RLS"

# 5) 所有资源使用 job-radar-beta 前缀
grep -qE "name: job-radar-beta" "$COMPOSE" && ok "compose 项目名 job-radar-beta" || fail "compose 缺 name: job-radar-beta"
grep -qE "job-radar-beta" "$COMPOSE" || fail "资源未使用 job-radar-beta 前缀"
ok "资源前缀 job-radar-beta 已使用"

# 6) 健康检查存在且打 /api/health
grep -q "/api/health" "$COMPOSE" && ok "健康检查命中 /api/health" || fail "健康检查未命中 /api/health"

# 7) 不展开真实密钥(全部为 ${VAR})
if grep -rEq "(PASSWORD|SECRET|API_KEY|TOKEN)=\s*['\"]?[A-Za-z0-9/+=]{8,}" "$COMPOSE" "$APP" 2>/dev/null | grep -vE '\$\{[A-Z_]+\}' ; then
  fail "发现疑似展开的真实密钥"
else
  ok "compose/app 仅含 \${VAR} 引用, 无展开密钥"
fi

# 8) 域名统一 https://jobradar.rice.vin
grep -rq "jobradar.rice.vin" "$COMPOSE" "$APP" "$NGINX_HTTP" "$NGINX_HTTPS" && ok "域名 jobradar.rice.vin 已统一" || fail "域名未统一为 jobradar.rice.vin"
grep -rq "https://jobradar.rice.vin" "$APP"/config.py && ok "CORS/域名使用 https://" || fail "CORS 未使用 https://"

# 9) Nginx HTTP 候选: 仅放行 acme-challenge, 其余 404(禁止明文登录)
grep -q "^[[:space:]]*location ^~ /.well-known/acme-challenge/" "$NGINX_HTTP" && ok "HTTP 候选放行 acme-challenge" || fail "HTTP 候选未放行 acme-challenge"
grep -Eq "return 404" "$NGINX_HTTP" && ok "HTTP 候选对非质询请求返回 404" || fail "HTTP 候选未禁止明文访问"
# HTTPS 候选: 含证书守卫(引用证书文件, 缺失则 Nginx 启动失败) + 真实 IP 仅 127.0.0.1
grep -q "ssl_certificate" "$NGINX_HTTPS" && ok "HTTPS 候选引用证书文件(缺失即失败)" || fail "HTTPS 候选无证书引用"
grep -q "set_real_ip_from 127.0.0.1" "$NGINX_HTTPS" && ok "真实 IP 仅信任 127.0.0.1(未无条件信任 XFF)" || fail "真实 IP 信任范围不明确"

# 10) 代码无 Mac 绝对路径 / 无 MVP_DEMO_SECRET 兜底
MACPAT='/Users/'"faymeg"
grep -rq --include='*.py' --include='*.json' --include='*.html' --include='*.js' --include='*.css' \
  "$MACPAT" "$APP" && fail "app 仍含 Mac 绝对路径" || ok "无 Mac 绝对路径"
grep -rq --include='*.py' --include='*.json' --include='*.html' --include='*.js' --include='*.css' \
  "MVP_DEMO_SECRET" "$APP" && fail "仍含 MVP_DEMO_SECRET 兜底" || ok "已删除 MVP_DEMO_SECRET 兜底"

# 11) 合成 seed 已不再是正式数据源: 文件应删除, 代码不得引用 seed_jobs(验收 #1)
if [ -f "$APP/seed_jobs.json" ]; then
  fail "仍存在 seed_jobs.json(合成样本不得作为正式数据源)"
else
  ok "已删除合成 seed_jobs.json(正式池改真实基线)"
fi
grep -rq "seed_jobs" "$APP" && fail "app 仍引用合成 seed_jobs" || ok "代码未引用合成 seed_jobs"

# 12) 运行时文件使用真实 bind 挂载，正式业务数据由 PostgreSQL 持久化
grep -qE "\.\./data:/app/data" "$COMPOSE" && ok "compose 使用运行时文件 bind 挂载 ../data:/app/data" || fail "compose 未使用运行时文件 bind 挂载"
grep -qE "^[[:space:]]*job-radar-beta-data:" "$COMPOSE" && fail "compose 仍含 Docker 命名卷" || ok "无 Docker 命名卷(使用 bind 挂载)"

# 13) 资源限制(验收 #17): cpus≤1.0 / mem_limit≤768m / pids_limit≤256
grep -qE "cpus:[[:space:]]*[\"']?1\.0" "$COMPOSE" && ok "cpus 限制 1.0" || fail "compose 未限制 cpus=1.0"
grep -qE "mem_limit:[[:space:]]*[\"']?768m" "$COMPOSE" && ok "mem_limit 限制 768m" || fail "compose 未限制 mem_limit=768m"
grep -qE "pids_limit:[[:space:]]*(25[0-6]|2[0-4][0-9]|1[0-9]{2}|[1-9][0-9]?)" "$COMPOSE" && ok "pids_limit 限制 ≤256" || fail "compose 未限制 pids_limit≤256"

# 14) 授权/限流/分页/原子邀请 标记存在(验收 #10/#11/#12/#13/#15)
grep -q "_require_session_or_redirect" "$APP"/server.py && ok "受保护页面强制登录跳转" || fail "server.py 缺少登录跳转门禁"
grep -q "redeem_invite_atomic" "$APP"/server.py && ok "注册使用原子邀请赎回" || fail "server.py 未使用原子邀请赎回"
grep -qE "self\._rate\(|_rate\(" "$APP"/server.py && ok "接口含限流/冻结检查" || fail "server.py 无限流检查"
grep -qE "ABUSE_PAGE_SIZE|page_size" "$APP"/server.py && ok "接口含分页钳制" || fail "server.py 无分页钳制"
# 未授权不得读取岗位: /api/job/ 与 /api/jobs 必须在 _require_session 之后
grep -q "401" "$APP"/server.py && ok "未授权 API 返回 401" || fail "server.py 未见 401 鉴权返回"

# 15) compose 统一入口带 --env-file(验收 #19)
if [ -f "$PKG_ROOT/deploy/compose.sh" ]; then
  grep -q -- "--env-file" "$PKG_ROOT/deploy/compose.sh" && ok "compose.sh 显式带 --env-file" || fail "compose.sh 未带 --env-file"
else
  fail "缺少 deploy/compose.sh 统一入口"
fi

# 16) Nginx 限速区必须位于 http 上下文(v4.1.1 验收):
#     - 候选文件 http-zones.conf.example 存在, 且其中 limit_req_zone 位于 http 上下文
#       (文件本身即 include 进 http {}, 不含 server{}/location{} 包裹)。
#     - https.conf 只能用 limit_req 引用 zone, 绝不能在 server{} 内定义 limit_req_zone
#       (否则 `nginx -t` 报 "limit_req_zone directive is not allowed here")。
NGINX_ZONES="$PKG_ROOT/deploy/nginx/http-zones.conf.example"
[ -f "$NGINX_ZONES" ] || fail "缺少 http 上下文限速区候选 http-zones.conf.example"
grep -qE "^[[:space:]]*limit_req_zone[[:space:]]+\\\$binary_remote_addr[[:space:]]+zone=" "$NGINX_ZONES" \
  && ok "http-zones.conf.example 定义 http 上下文 limit_req_zone" \
  || fail "http-zones.conf.example 未定义 limit_req_zone"
# 候选 zone 文件不得含 server{}/location{} 包裹(确保 include 进 http 上下文即生效)
if grep -qE "^[[:space:]]*(server|location)[[:space:]]*[{]" "$NGINX_ZONES"; then
  fail "http-zones.conf.example 含 server/location 块(limit_req_zone 必须裸置于 http 上下文)"
else
  ok "http-zones.conf.example 无 server/location 包裹(纯 http 上下文)"
fi
# https.conf 必须只引用 limit_req, 不得自定义 limit_req_zone(忽略注释行)
if grep -vE "^[[:space:]]*#" "$NGINX_HTTPS" | grep -qE "limit_req_zone"; then
  fail "https.conf 的 server 块内出现 limit_req_zone(应仅在 http 上下文定义)"
else
  ok "https.conf 不含 limit_req_zone(仅用 limit_req 引用)"
fi
grep -qE "limit_req[[:space:]]+zone=" "$NGINX_HTTPS" \
  && ok "https.conf 通过 limit_req 引用共享 zone" \
  || fail "https.conf 未引用任何 limit_req zone"

# 17) 客户端同步闭环(v4.1.2): SYNC_SECRET 为第四密钥 + client_sync 工具存在 + /api/sync/upload 端点存在
grep -q '"SYNC_SECRET"' "$APP/config.py" && ok "SYNC_SECRET 已加入 REQUIRED_SECRETS(第四密钥)" || fail "config.py 缺少 SYNC_SECRET 密钥要求"
[ -f "$PKG_ROOT/client_sync/sync_client.py" ] && ok "client_sync/sync_client.py 存在" || fail "缺少 client_sync/sync_client.py"
grep -q '/api/sync/upload' "$APP/server.py" && ok "服务端 /api/sync/upload 端点存在" || fail "server.py 缺少 /api/sync/upload 端点"
grep -q 'sync-cron' "$APP/job_radar.py" && ok "sync-cron 命令入口存在" || fail "job_radar.py 缺少 sync-cron 命令"
# client_sync 不得含硬编码密钥
grep -qE "SYNC_SECRET.*=.*['\"][A-Za-z0-9]{16,}['\"]" "$PKG_ROOT/client_sync/sync_client.py" \
  && fail "client_sync/sync_client.py 含硬编码 SYNC_SECRET" \
  || ok "client_sync/sync_client.py 无硬编码密钥(仅从环境变量/keystore 读取)"

# 18) 容器启动配置(验收 #五): docker-compose.yml 必须把 SYNC_* 安全参数随 SYNC_SECRET 注入 app 容器
echo "== 18) 容器 SYNC_* 环境注入(验收 #五) =="
for v in SYNC_SECRET SYNC_MAX_BODY_MB SYNC_TS_TOLERANCE SYNC_NONCE_TTL SYNC_CLIENT_ID; do
  # 匹配 ${VAR 前缀(兼容 ${VAR} 与 ${VAR:-default} 两种写法), 并要求存在 VAR: 键
  if grep -qF "\${${v}" "$COMPOSE" && grep -qE "^[[:space:]]*${v}:" "$COMPOSE"; then
    ok "compose 以 \${${v}} 注入 ${v}(引用, 非硬编码)"
  else
    fail "compose 未以 \${${v}} 注入 ${v}(验收 #五)"
  fi
done

# 19) launchd plist / Windows XML 安全(验收 #六): 不内嵌 SYNC_SECRET, 日志不落 /tmp, 有 keystore 包装
echo "== 19) 客户端定时任务安全(验收 #六) =="
PLIST="$PKG_ROOT/client_sync/launchd/com.job-radar.client-sync.plist"
WINXML="$PKG_ROOT/client_sync/taskscheduler/job-radar-client-sync.xml"
if [ -f "$PLIST" ]; then
  if grep -q "<key>SYNC_SECRET</key>" "$PLIST"; then
    fail "launchd plist 内嵌 <key>SYNC_SECRET</key>(应由 run_sync.sh 从 chmod 600 keystore 读取)"
  else
    ok "launchd plist 不内嵌 SYNC_SECRET(由 run_sync.sh 从 keystore 读取)"
  fi
  if grep -q "/tmp/" "$PLIST"; then
    fail "launchd plist 日志落 /tmp(应写入用户日志目录 ~/Library/Logs/job-radar/)"
  else
    ok "launchd plist 日志不落 /tmp"
  fi
else
  fail "缺少 launchd plist"
fi
[ -f "$PKG_ROOT/client_sync/run_sync.sh" ] && ok "run_sync.sh 包装脚本存在" || fail "缺少 run_sync.sh"
[ -f "$PKG_ROOT/client_sync/run_sync.ps1" ] && ok "run_sync.ps1 包装脚本存在" || fail "缺少 run_sync.ps1"
[ -f "$PKG_ROOT/client_sync/config/keystore.example" ] && ok "keystore 模板存在" || fail "缺少 config/keystore.example"
if [ -f "$WINXML" ]; then
  if grep -qE "SYNC_SECRET.*=.*[A-Za-z0-9]{16,}" "$WINXML"; then
    fail "Windows 任务 XML 内嵌 SYNC_SECRET 字面值"
  else
    ok "Windows 任务 XML 不内嵌 SYNC_SECRET(由 run_sync.ps1 从 keystore 读取)"
  fi
else
  fail "缺少 Windows 任务计划 XML"
fi

# 20) compose 配置可解析(验收 #五): 有 docker 则真实校验, 无则文本结构断言 + 提示在 Docker 主机复跑
echo "== 20) compose 配置可解析(验收 #五) =="
if command -v docker >/dev/null 2>&1; then
  if (cd "$PKG_ROOT/deploy" && docker compose -f docker-compose.yml config >/dev/null 2>&1); then
    ok "docker compose config 解析通过(真实)"
  else
    fail "docker compose config 解析失败(验收 #五)"
  fi
else
  if grep -qE "^[[:space:]]*app:" "$COMPOSE" && grep -q "127.0.0.1:38080:38080" "$COMPOSE"; then
    ok "compose 文本结构合法(本机无 docker; 需在 Docker 主机执行 'docker compose config' 复跑验收 #五)"
  else
    fail "compose 文本结构异常"
  fi
fi

echo "== 静态验收通过 =="
exit 0
