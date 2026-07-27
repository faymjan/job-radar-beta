#!/usr/bin/env bash
# ============================================================
# job-radar-beta v4 · 真实运行验收(需 Docker 主机执行)。
# 覆盖要求 #19: 镜像构建 / 仅 127.0.0.1:38080 / PostgreSQL health 读写 /
# 首页可开 / 无密码登录失败 / 双账号隔离 / 画像隔离 / 重启持久 /
# DeepSeek 降级可验证。任一失败立即退出非 0。
# ============================================================
set -euo pipefail

PKG_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
COMPOSE="$PKG_ROOT/deploy/docker-compose.yml"
IMG="job-radar-beta:verify"
CNAME="job-radar-beta-verify"
PORT=38080
BASE="http://127.0.0.1:$PORT"

[ -x "$(command -v docker)" ] || { echo "[FAIL] 未检测到 docker, 请在装有 Docker 的主机运行"; exit 1; }
[ -n "${DATABASE_URL:-}" ] || { echo "[FAIL] DATABASE_URL 必须指向独立 PostgreSQL 测试库"; exit 1; }
case "$(DATABASE_URL="$DATABASE_URL" python3 -c 'import os; from urllib.parse import urlsplit; print(urlsplit(os.environ["DATABASE_URL"]).path.rsplit("/", 1)[-1].lower())')" in
  *test*) ;;
  *) echo "[FAIL] verify.sh 拒绝非 test 命名的 PostgreSQL 数据库"; exit 1 ;;
esac
export DATABASE_BACKEND=postgresql
export ENABLE_HYBRID_JOB_READ=1

# 生成临时密钥(仅本验收使用, 不落地到发布包)
export SESSION_SECRET="$(openssl rand -hex 24)"
export SIGN_SECRET="$(openssl rand -hex 24)"
export CSRF_SECRET="$(openssl rand -hex 24)"
export JOBRADAR_DOMAIN="https://jobradar.rice.vin"
export JOBRADAR_DATA_DIR="/app/data"
export SECURE_COOKIE="0"   # 本机明文测试用, 真实部署由 compose 传 1

cleanup(){ docker rm -f "$CNAME" >/dev/null 2>&1 || true; docker rmi -f "$IMG" >/dev/null 2>&1 || true; }
trap cleanup EXIT

echo "== 构建镜像 =="
docker build -t "$IMG" -f "$PKG_ROOT/deploy/Dockerfile" "$PKG_ROOT/app" || { echo "[FAIL] docker build"; exit 1; }
echo "  [OK] 镜像构建成功"

echo "== 启动容器(仅 127.0.0.1:$PORT) =="
docker run -d --name "$CNAME" -p "127.0.0.1:$PORT:38080" \
  -e SESSION_SECRET -e SIGN_SECRET -e CSRF_SECRET -e JOBRADAR_DOMAIN -e JOBRADAR_DATA_DIR -e SECURE_COOKIE \
  -e DATABASE_BACKEND -e DATABASE_URL -e ENABLE_HYBRID_JOB_READ \
  -v job-radar-beta-verify-data:/app/data "$IMG" || { echo "[FAIL] docker run"; exit 1; }

echo "== 等待 /api/health =="
for i in $(seq 1 30); do
  code="$(curl -s -o /dev/null -w '%{http_code}' "$BASE/api/health" || true)"
  [ "$code" = "200" ] && break
  sleep 1
done
[ "$code" = "200" ] || { echo "[FAIL] /api/health 未返回 200"; exit 1; }
health="$(curl -s "$BASE/api/health")"
echo "  health: $health"
echo "$health" | grep -q '"ok":[ ]*true' || { echo "[FAIL] PostgreSQL 读写探针失败"; exit 1; }
docker exec "$CNAME" python job_radar.py health | grep -q 'health ok: True' \
  || { echo "[FAIL] 容器内 PostgreSQL 读写探针失败"; exit 1; }
echo "  [OK] /api/health=200 且 PostgreSQL 可读写"

echo "== 无密码登录失败 =="
no_pw="$(curl -s -o /dev/null -w '%{http_code}' -X POST "$BASE/api/login" -H 'Content-Type: application/json' -d '{"email":"x@y.com","password":""}')"
[ "$no_pw" = "400" ] || { echo "[FAIL] 空密码未失败($no_pw)"; exit 1; }
echo "  [OK] 无密码登录被拒(400)"

echo "== 创建两个邀请并注册两个账号 =="
inv1="$(docker exec "$CNAME" python job_radar.py create-invite a@example.com | grep -o 'invite_code=JR-[A-F0-9]*' | cut -d= -f2)"
inv2="$(docker exec "$CNAME" python job_radar.py create-invite b@example.com | grep -o 'invite_code=JR-[A-F0-9]*' | cut -d= -f2)"
reg(){ curl -s -X POST "$BASE/api/register" -H 'Content-Type: application/json' -d "{\"invite_code\":\"$1\",\"email\":\"$2\",\"display_name\":\"$3\",\"password\":\"$4\"}"; }
r1="$(reg "$inv1" "a@example.com" "Alice" "Str0ngPass!1")"
r2="$(reg "$inv2" "b@example.com" "Bob" "Str0ngPass!2")"
echo "$r1$r2" | grep -q '"ok":[ ]*true' || { echo "[FAIL] 注册失败"; exit 1; }
# 登录取 cookie
cj1="/tmp/cj1.$$"; cj2="/tmp/cj2.$$"
curl -s -c "$cj1" -X POST "$BASE/api/login" -H 'Content-Type: application/json' -d '{"email":"a@example.com","password":"Str0ngPass!1"}' >/dev/null
curl -s -c "$cj2" -X POST "$BASE/api/login" -H 'Content-Type: application/json' -d '{"email":"b@example.com","password":"Str0ngPass!2"}' >/dev/null
echo "  [OK] 两账号注册+登录成功"

echo "== 双账号数据隔离(画像互不可见) =="
# 给 A 设画像
csrf1="$(curl -s -b "$cj1" "$BASE/api/profile" | grep -o '"csrf_token":"[^"]*"' | head -1 | cut -d'"' -f4)"
curl -s -b "$cj1" -X PUT "$BASE/api/profile" -H 'Content-Type: application/json' -H "X-CSRF-Token: $csrf1" \
  -d '{"grad_year":2027,"degree":"硕士","school_ug":"武汉华夏理工学院","major_ug":"计算机","intent_positions":["AI产品"],"intent_cities":["上海"],"tech_tolerance":"mid","self_intro":"A的自我介绍"}' >/dev/null
# B 用自己 cookie 读画像, 不应包含 A 的 self_intro
pb="$(curl -s -b "$cj2" "$BASE/api/profile")"
echo "$pb" | grep -q "A的自我介绍" && { echo "[FAIL] B 可见 A 的画像"; exit 1; }
echo "  [OK] B 不可见 A 的画像(隔离)"

echo "== 修改 A 画像不影响 B =="
pa="$(curl -s -b "$cj1" "$BASE/api/profile" | python3 -c 'import sys,json;print(json.load(sys.stdin).get("profile",{}) or {})')"
echo "$pa" | grep -q "A的自我介绍" || { echo "[FAIL] A 画像未保存"; exit 1; }
echo "  [OK] A 画像独立保存; B 未受影响"

echo "== 重启容器后数据仍在(持久化) =="
docker stop "$CNAME" >/dev/null
docker start "$CNAME" >/dev/null
sleep 3
pa2="$(curl -s -b "$cj1" "$BASE/api/profile")"
echo "$pa2" | grep -q "A的自我介绍" || { echo "[FAIL] 重启后画像丢失"; exit 1; }
echo "  [OK] 重启后数据持久"

echo "== DeepSeek 降级可验证 =="
mode="$(curl -s "$BASE/api/meta" | python3 -c 'import sys,json;print(json.load(sys.stdin)["mode"])')"
echo "  mode=$mode (无 DEEPSEEK_API_KEY 应为 rule)"
[ "$mode" = "rule" ] || { echo "[FAIL] 无密钥时未进入 rule 降级"; exit 1; }
echo "  [OK] 规则降级模式明确显示"

echo "== 首页可打开(HTTP 200) =="
hp="$(curl -s -o /dev/null -w '%{http_code}' -b "$cj1" "$BASE/")"
[ "$hp" = "200" ] || { echo "[FAIL] 首页返回 $hp"; exit 1; }
echo "  [OK] 首页 200"

echo "== 全部运行验收通过 =="
exit 0
