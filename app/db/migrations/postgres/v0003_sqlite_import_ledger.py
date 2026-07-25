"""Ledger for resumable, table-atomic SQLite snapshot imports."""

import hashlib


VERSION = "0003"
NAME = "sqlite_snapshot_import_ledger"
IS_DESTRUCTIVE = False


_SQL = r"""
CREATE TABLE IF NOT EXISTS sqlite_import_runs (
  import_id TEXT PRIMARY KEY,
  source_fingerprint TEXT NOT NULL,
  source_path_hash TEXT NOT NULL,
  source_size BIGINT NOT NULL,
  source_mtime_ns BIGINT NOT NULL,
  status TEXT NOT NULL,
  started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  completed_at TEXT,
  report_json TEXT NOT NULL DEFAULT '{}',
  UNIQUE(source_fingerprint)
);

CREATE TABLE IF NOT EXISTS sqlite_import_tables (
  import_id TEXT NOT NULL,
  table_name TEXT NOT NULL,
  source_count BIGINT NOT NULL,
  migrated_count BIGINT NOT NULL DEFAULT 0,
  status TEXT NOT NULL,
  started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  completed_at TEXT,
  error_detail TEXT,
  PRIMARY KEY(import_id, table_name),
  FOREIGN KEY(import_id) REFERENCES sqlite_import_runs(import_id)
);

CREATE INDEX IF NOT EXISTS idx_sqlite_import_tables_status
  ON sqlite_import_tables(import_id, status, table_name);
"""


def sql():
    return _SQL.strip() + "\n"


def checksum():
    return hashlib.sha256(sql().encode("utf-8")).hexdigest()
