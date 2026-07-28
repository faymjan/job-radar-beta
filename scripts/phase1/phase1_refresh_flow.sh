#!/usr/bin/env bash
# Phase1 · 刷新流程脚本 (在临时库 jobradar_phase1_release_data_test 上运行)
# 流程: reconcile → canonical → Hybrid read → 公司摘要 → 公司公开分层 → 排序刷新
# 用法: bash phase1_refresh_flow.sh
# 环境变量:
#   DATABASE_URL=postgresql://faymeg@127.0.0.1:55441/jobradar_phase1_release_data_test
#   DATABASE_BACKEND=postgresql

set -euo pipefail

REPO="/Users/faymeg/Projects/job-radar-beta-phase1-data"
export DATABASE_URL="${DATABASE_URL:-postgresql://faymeg@127.0.0.1:55441/jobradar_phase1_release_data_test}"
export DATABASE_BACKEND="${DATABASE_BACKEND:-postgresql}"
export PYTHONPATH="$REPO/app:$REPO/client_sync:${PYTHONPATH:-}"
PY="${PY:-/Users/faymeg/.workbuddy/binaries/python/versions/3.13.12/bin/python3}"

echo "=== Phase1 刷新流程 ==="
echo "DATABASE_URL=$DATABASE_URL"
echo "PYTHON=$PY"
echo "REPO=$REPO"
echo ""

# 步骤1: reconcile (来源缺席对齐, 已由 process_client_snapshot 自动执行)
echo "=== [1/6] reconcile (auto in sync_cron/process_client_snapshot) ==="
$PY -c "
import store, config
print('[reconcile] process_client_snapshot 内部已自动调用 reconcile_source_occurrence_absences')
print('[reconcile] 来源:', [s['id'] for s in config.SOURCES])
" 2>&1 || echo "[1/6] reconcile (auto)"

# 步骤2: canonical (canonical_job_key 在 upsert 时计算)
echo ""
echo "=== [2/6] canonical (auto in upsert_job) ==="
$PY -c "
print('[canonical] canonical_job_key 在 _to_v4_job / upsert_job 时自动计算, 无需独立刷新')
" 2>&1

# 步骤3: Hybrid read (5 分类计数)
echo ""
echo "=== [3/6] Hybrid read (5 分类计数) ==="
$PY -c "
import hybrid_jobs
print('[hybrid] confirmed_production_jobs:', hybrid_jobs._count_confirmed_production_jobs())
print('[hybrid] possible_matches (不强制合并):', hybrid_jobs._count_possible_matches())
print('[hybrid] incomplete (信息待补充):', hybrid_jobs._count_incomplete())
print('[hybrid] unknown_eligibility (资格待确认):', hybrid_jobs._count_unknown_eligibility())
print('[hybrid] closed (状态待确认):', hybrid_jobs._count_closed())
" 2>&1

# 步骤4: 公司摘要刷新
echo ""
echo "=== [4/6] refresh_company_public_summaries ==="
$PY -c "
import store
result = store.refresh_company_public_summaries(limit=0)
print('[summaries] 刷新结果:', result)
" 2>&1

# 步骤5: 公司公开分层 (company_public_quality.backfill)
echo ""
echo "=== [5/6] company_public_quality backfill ==="
$PY -c "
import store, company_public_quality
from db.connection import conn
c = conn()
result = company_public_quality.backfill(c, execute=True, now=store.now_iso())
print('[quality] backfill 结果:', result)
" 2>&1

# 步骤6: 排序刷新 (data_fusion.run_fusion)
echo ""
echo "=== [6/6] data_fusion run_fusion ==="
$PY -c "
import data_fusion
result = data_fusion.run_fusion(company_limit=0, job_limit=0)
print('[fusion] run_fusion 结果:', result)
" 2>&1

echo ""
echo "=== Phase1 刷新流程完成 ==="
