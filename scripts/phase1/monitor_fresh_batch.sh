#!/usr/bin/env bash
# Phase1 · 监控 fresh 批次目录, 等待 FRESH_10_WORKBOOK_ALL_SHEETS_BATCH_READY
# 只有同时出现 workbooks.json + sheets.json + manifest.json + 逐Sheet数据文件 才继续
set -uo pipefail

WATCH_DIR="/Users/faymeg/JobRadarData/releases/phase1-release-20260729-fresh/"
LOG_FILE="/Users/faymeg/Projects/job-radar-beta-phase1-data/logs/fresh_monitor.log"
MAX_WAIT=86400   # 24小时
INTERVAL=60      # 60秒

mkdir -p "$(dirname "$LOG_FILE")"
echo "[$(date '+%Y-%m-%d %H:%M:%S')] monitor started, watching: $WATCH_DIR" > "$LOG_FILE"

start=$(date +%s)
while true; do
  now=$(date +%s)
  elapsed=$((now - start))
  if [ "$elapsed" -gt "$MAX_WAIT" ]; then
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] TIMEOUT: fresh batch not arrived within 24h → FRESH_SOURCE_BATCH_BLOCKED" >> "$LOG_FILE"
    echo "FRESH_SOURCE_BATCH_BLOCKED" >> "$LOG_FILE"
    exit 1
  fi

  has_workbooks=0; has_sheets=0; has_manifest=0
  [ -f "$WATCH_DIR/workbooks.json" ] && has_workbooks=1
  [ -f "$WATCH_DIR/sheets.json" ] && has_sheets=1
  [ -f "$WATCH_DIR/manifest.json" ] && has_manifest=1

  # 逐Sheet数据文件 = 目录中除3个json外的其他文件
  sheet_files=0
  if [ -d "$WATCH_DIR" ]; then
    sheet_files=$(find "$WATCH_DIR" -maxdepth 1 -type f ! -name 'workbooks.json' ! -name 'sheets.json' ! -name 'manifest.json' ! -name 'manifest.md' 2>/dev/null | wc -l | tr -d ' ')
  fi

  if [ "$has_workbooks" -eq 1 ] && [ "$has_sheets" -eq 1 ] && [ "$has_manifest" -eq 1 ] && [ "$sheet_files" -gt 0 ]; then
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] FRESH_10_WORKBOOK_ALL_SHEETS_BATCH_READY detected" >> "$LOG_FILE"
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] workbooks.json: OK" >> "$LOG_FILE"
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] sheets.json: OK" >> "$LOG_FILE"
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] manifest.json: OK" >> "$LOG_FILE"
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] sheet data files: $sheet_files" >> "$LOG_FILE"
    ls -la "$WATCH_DIR" >> "$LOG_FILE" 2>&1
    echo "FRESH_10_WORKBOOK_ALL_SHEETS_BATCH_READY" >> "$LOG_FILE"
    exit 0
  fi

  # 每10分钟打印一次状态 (避免日志过大)
  if [ $((elapsed % 600)) -lt "$INTERVAL" ]; then
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] waiting... elapsed=${elapsed}s workbooks=$has_workbooks sheets=$has_sheets manifest=$has_manifest sheet_files=$sheet_files" >> "$LOG_FILE"
  fi
  sleep "$INTERVAL"
done
