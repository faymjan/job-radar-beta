#!/usr/bin/env bash
# ============================================================
# job-radar-beta v4.1 · Compose 统一入口
# 验收要求 #19: 所有 compose 命令必须显式带 --env-file deploy/.env,
# 避免误读其他目录的 .env、不污染共享服务器上的其他服务。
# 用法: bash deploy/compose.sh up -d
#       bash deploy/compose.sh down
#       bash deploy/compose.sh logs -f
# 本脚本仅包装命令, 不自动 up/不申请证书/不改动 Nginx。
# ============================================================
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
cd "$HERE"
if [ ! -f .env ]; then
  echo "缺少 deploy/.env; 请先: cp env.template .env 并填入三个 ≥16 位随机密钥" >&2
  exit 1
fi
exec docker compose --env-file .env -f docker-compose.yml "$@"
