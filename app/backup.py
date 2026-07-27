# -*- coding: utf-8 -*-
"""job-radar-beta v4 · SQLite 兼容/迁移环境在线备份。

采用 SQLite 原生 VACUUM INTO(在线一致快照), 不会在数据库写入期间直接 cp 造成不一致。
备份: src --VACUUM INTO--> backup
恢复校验: backup --VACUUM INTO--> restored, 比对关键表行数。

仅在显式配置 DATABASE_BACKEND=sqlite 时可用。正式 PostgreSQL 运行环境应使用
PostgreSQL 原生备份与恢复工具。

入口:
  python job_radar.py backup --out /opt/job-radar-beta/backups/job-radar-beta-<ts>.sqlite3
  python job_radar.py backup --verify /path/to/backup.sqlite3   # 备份→恢复→行数校验
"""
import os, sqlite3, datetime

import config

TABLES = ["users","user_profiles","jobs","user_job_matches","applications",
          "job_diff_log","daily_runs","sessions","invites","audit_logs","system_meta"]


def _require_sqlite_backend():
    if config.DATABASE_BACKEND not in ("sqlite",):
        raise RuntimeError(
            "the built-in backup command is SQLite-only; use PostgreSQL backup tooling"
        )

def _vacuum_into(src, dst):
    """在线一致快照: VACUUM INTO 要求目标文件不存在。"""
    if os.path.exists(dst):
        os.remove(dst)
    c = sqlite3.connect(src, timeout=30)
    try:
        c.execute(f"VACUUM INTO '{dst}'")
    finally:
        c.close()

def backup(src=None, out=None):
    _require_sqlite_backend()
    src = src or config.DB_PATH
    if not out:
        ts = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).strftime("%Y%m%d-%H%M%S")
        os.makedirs("/opt/job-radar-beta/backups", exist_ok=True) if False else None
        out = os.path.join(os.path.dirname(src), f"backup-{ts}.sqlite3")
    _vacuum_into(src, out)
    return out

def _counts(db_path):
    c = sqlite3.connect(db_path, timeout=30); c.row_factory = sqlite3.Row
    try:
        return {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABLES}
    finally:
        c.close()

def verify(backup_path, restored_path=None):
    """备份 → 恢复 → 行数校验。返回 (ok, src_counts, restored_counts)。"""
    _require_sqlite_backend()
    src = config.DB_PATH
    if restored_path is None:
        restored_path = backup_path + ".restored"
    # 备份(若传入的不是从当前库生成的, 也允许直接校验已有备份)
    if not os.path.exists(backup_path):
        _vacuum_into(src, backup_path)
    _vacuum_into(backup_path, restored_path)
    src_counts = _counts(src)
    res_counts = _counts(restored_path)
    ok = all(src_counts[t] == res_counts[t] for t in TABLES)
    return ok, src_counts, res_counts
