#!/usr/bin/env bash
# Phase1 · 刷新流程脚本 (仅在冻结临时库 jobradar_full_refresh_20260730_test 上运行)
# 流程: reconcile → canonical → Hybrid read → 公司摘要 → 公司公开分层 → 排序刷新
# 用法: bash phase1_refresh_flow.sh
# 环境变量:
#   DATABASE_URL=postgresql://faymeg@127.0.0.1:55441/jobradar_full_refresh_20260730_test
#   DATABASE_BACKEND=postgresql

set -euo pipefail

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
export DATABASE_URL="${DATABASE_URL:-postgresql://faymeg@127.0.0.1:55441/jobradar_full_refresh_20260730_test}"
export DATABASE_BACKEND="${DATABASE_BACKEND:-postgresql}"
export PYTHONPATH="$REPO/app:$REPO/client_sync:${PYTHONPATH:-}"
PY="${PY:-python3}"

echo "=== Phase1 刷新流程 ==="
echo "DATABASE_TARGET=127.0.0.1:55441/jobradar_full_refresh_20260730_test"
echo "PYTHON=$PY"
echo "REPO=$REPO"
echo ""

# migration → canonical → deadline/Hybrid → summaries → quality/tier → ranking
$PY "$REPO/scripts/phase1/finalize_fresh_data.py" \
  --database-url "$DATABASE_URL" \
  --fusion-report-dir "$REPO/reports/phase1-fresh-p0" \
  --output "$REPO/reports/phase1_fresh_p0_checkpoint.json"

# 独立完整基线，便于后续监控 checkpoint 比较。
$PY "$REPO/scripts/phase1/phase1_final_baseline.py" \
  --database-url "$DATABASE_URL" \
  --output "$REPO/reports/phase1_fresh_p0_final_baseline.json"

echo ""
echo "=== Phase1 刷新流程完成 ==="
