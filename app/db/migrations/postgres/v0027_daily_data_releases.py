"""Add the control-plane ledger for immutable daily data releases."""

import hashlib


VERSION = "0027"
NAME = "daily_data_releases"
IS_DESTRUCTIVE = False


_SQL = r"""
CREATE TABLE IF NOT EXISTS data_release_ledger (
  release_id TEXT PRIMARY KEY,
  previous_release_id TEXT,
  snapshot_id TEXT NOT NULL,
  manifest_checksum TEXT NOT NULL,
  delta_checksum TEXT NOT NULL,
  schema_version TEXT NOT NULL,
  applied_at TEXT NOT NULL,
  applied_by TEXT NOT NULL,
  rows_inserted BIGINT NOT NULL DEFAULT 0,
  rows_updated BIGINT NOT NULL DEFAULT 0,
  rows_closed BIGINT NOT NULL DEFAULT 0,
  rows_reopened BIGINT NOT NULL DEFAULT 0,
  matches_updated BIGINT NOT NULL DEFAULT 0,
  affected_jobs BIGINT NOT NULL DEFAULT 0,
  affected_companies BIGINT NOT NULL DEFAULT 0,
  duration_ms BIGINT NOT NULL DEFAULT 0,
  manifest_json TEXT NOT NULL,
  CONSTRAINT data_release_previous_unique UNIQUE(previous_release_id),
  CONSTRAINT data_release_previous_fk FOREIGN KEY(previous_release_id)
    REFERENCES data_release_ledger(release_id) DEFERRABLE INITIALLY DEFERRED
);
CREATE INDEX IF NOT EXISTS idx_data_release_ledger_applied
  ON data_release_ledger(applied_at,release_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_data_release_ledger_parent
  ON data_release_ledger((COALESCE(previous_release_id,'')));

CREATE TABLE IF NOT EXISTS data_release_apply_runs (
  run_id TEXT PRIMARY KEY,
  release_id TEXT,
  previous_release_id TEXT,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  apply_mode TEXT NOT NULL,
  status TEXT NOT NULL,
  rows_inserted BIGINT NOT NULL DEFAULT 0,
  rows_updated BIGINT NOT NULL DEFAULT 0,
  rows_closed BIGINT NOT NULL DEFAULT 0,
  rows_reopened BIGINT NOT NULL DEFAULT 0,
  matches_updated BIGINT NOT NULL DEFAULT 0,
  duration_ms BIGINT NOT NULL DEFAULT 0,
  error_code TEXT,
  error_detail TEXT
);
CREATE INDEX IF NOT EXISTS idx_data_release_apply_runs_release
  ON data_release_apply_runs(release_id,started_at);

CREATE TABLE IF NOT EXISTS data_release_review_items (
  review_id TEXT PRIMARY KEY,
  release_id TEXT NOT NULL REFERENCES data_release_ledger(release_id)
    DEFERRABLE INITIALLY DEFERRED,
  source_id TEXT NOT NULL,
  source_identity TEXT NOT NULL,
  job_id TEXT,
  reason_code TEXT NOT NULL,
  evidence_json TEXT NOT NULL DEFAULT '{}',
  review_status TEXT NOT NULL DEFAULT 'PENDING',
  created_at TEXT NOT NULL,
  CONSTRAINT data_release_review_unique
    UNIQUE(release_id,source_id,source_identity,reason_code),
  CONSTRAINT data_release_review_status_check
    CHECK (review_status IN ('PENDING','RESOLVED','DISMISSED'))
);
CREATE INDEX IF NOT EXISTS idx_data_release_review_pending
  ON data_release_review_items(review_status,created_at);
"""


def sql():
    return _SQL.strip() + "\n"


def checksum():
    return hashlib.sha256(sql().encode("utf-8")).hexdigest()


def rollback_sql():
    return """DROP TABLE IF EXISTS data_release_review_items;
DROP TABLE IF EXISTS data_release_apply_runs;
DROP TABLE IF EXISTS data_release_ledger;
"""
