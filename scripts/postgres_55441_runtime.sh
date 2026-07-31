#!/usr/bin/env bash
# Start/stop the project-local PostgreSQL 18.4 cluster on 127.0.0.1:55441.
# Runtime data, logs, and PIDs stay under .runtime and are never committed.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CLUSTER="$ROOT/.runtime/postgres-55441"
LOG="$ROOT/.runtime/logs/postgres-55441.log"
PG_CTL="${PG_CTL:-$(command -v pg_ctl || printf '%s' /opt/homebrew/bin/pg_ctl)}"

if [[ ! -x "$PG_CTL" ]]; then
  printf 'pg_ctl not found: %s\n' "$PG_CTL" >&2
  exit 2
fi
if [[ ! -f "$CLUSTER/PG_VERSION" ]]; then
  printf 'cluster is not initialized: %s\n' "$CLUSTER" >&2
  exit 2
fi

case "${1:-status}" in
  start)
    mkdir -p "$ROOT/.runtime/logs" "$ROOT/.runtime/pids"
    "$PG_CTL" -D "$CLUSTER" -l "$LOG" start
    ;;
  stop)
    "$PG_CTL" -D "$CLUSTER" -m fast stop
    ;;
  restart)
    "$PG_CTL" -D "$CLUSTER" -m fast restart
    ;;
  status)
    "$PG_CTL" -D "$CLUSTER" status
    ;;
  *)
    printf 'usage: %s {start|stop|restart|status}\n' "$0" >&2
    exit 2
    ;;
esac
