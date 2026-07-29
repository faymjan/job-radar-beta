"""Add staging-first document and sheet monitoring state."""

import hashlib


VERSION = "0018"
NAME = "source_monitoring_pipeline"
IS_DESTRUCTIVE = False


_SQL = r"""
CREATE TABLE IF NOT EXISTS source_documents (
  document_key TEXT PRIMARY KEY,
  source_id TEXT NOT NULL,
  provider TEXT NOT NULL,
  provider_document_id TEXT NOT NULL,
  canonical_url TEXT NOT NULL DEFAULT '',
  title TEXT NOT NULL DEFAULT '',
  requires_authorization BOOLEAN NOT NULL DEFAULT FALSE,
  enabled BOOLEAN NOT NULL DEFAULT TRUE,
  health_state TEXT NOT NULL DEFAULT 'DISCOVERED',
  last_discovered_at TEXT,
  last_complete_discovery_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(provider,provider_document_id)
);
CREATE INDEX IF NOT EXISTS idx_source_documents_source
  ON source_documents(source_id,enabled,health_state);

CREATE TABLE IF NOT EXISTS source_sheets (
  sheet_key TEXT PRIMARY KEY,
  document_key TEXT NOT NULL REFERENCES source_documents(document_key),
  provider_sheet_id TEXT NOT NULL,
  sheet_name TEXT NOT NULL DEFAULT '',
  sheet_kind TEXT NOT NULL DEFAULT 'jobs',
  enabled BOOLEAN NOT NULL DEFAULT TRUE,
  health_state TEXT NOT NULL DEFAULT 'DISCOVERED',
  current_schema_hash TEXT,
  last_lkg_snapshot_id TEXT,
  last_discovered_at TEXT,
  last_success_at TEXT,
  metadata_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(document_key,provider_sheet_id)
);
CREATE INDEX IF NOT EXISTS idx_source_sheets_document
  ON source_sheets(document_key,enabled,health_state);

CREATE TABLE IF NOT EXISTS source_monitor_runs (
  run_id TEXT PRIMARY KEY,
  idempotency_key TEXT NOT NULL,
  trigger_kind TEXT NOT NULL,
  actor_user_id TEXT,
  pipeline_version TEXT NOT NULL,
  status TEXT NOT NULL,
  current_stage TEXT NOT NULL,
  discovered_documents INTEGER NOT NULL DEFAULT 0,
  discovered_sheets INTEGER NOT NULL DEFAULT 0,
  published_sheets INTEGER NOT NULL DEFAULT 0,
  quarantined_sheets INTEGER NOT NULL DEFAULT 0,
  alert_count INTEGER NOT NULL DEFAULT 0,
  duplicate_of_run_id TEXT,
  summary_json TEXT NOT NULL DEFAULT '{}',
  error_code TEXT,
  started_at TEXT NOT NULL,
  completed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_source_monitor_runs_started
  ON source_monitor_runs(started_at DESC,run_id);
CREATE INDEX IF NOT EXISTS idx_source_monitor_runs_idempotency
  ON source_monitor_runs(idempotency_key,status);

CREATE TABLE IF NOT EXISTS source_sheet_runs (
  sheet_run_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL REFERENCES source_monitor_runs(run_id),
  sheet_key TEXT NOT NULL REFERENCES source_sheets(sheet_key),
  stage TEXT NOT NULL,
  status TEXT NOT NULL,
  fetch_status TEXT NOT NULL,
  physical_row_count INTEGER NOT NULL DEFAULT 0,
  structured_record_count INTEGER NOT NULL DEFAULT 0,
  schema_hash TEXT,
  content_hash TEXT,
  validation_code TEXT,
  quarantine_reason TEXT,
  added_count INTEGER NOT NULL DEFAULT 0,
  changed_count INTEGER NOT NULL DEFAULT 0,
  removed_count INTEGER NOT NULL DEFAULT 0,
  publish_allowed BOOLEAN NOT NULL DEFAULT FALSE,
  absence_eligible BOOLEAN NOT NULL DEFAULT FALSE,
  lkg_preserved BOOLEAN NOT NULL DEFAULT TRUE,
  snapshot_id TEXT,
  started_at TEXT NOT NULL,
  completed_at TEXT,
  UNIQUE(run_id,sheet_key)
);
CREATE INDEX IF NOT EXISTS idx_source_sheet_runs_sheet
  ON source_sheet_runs(sheet_key,started_at DESC);

CREATE TABLE IF NOT EXISTS source_sheet_snapshots (
  snapshot_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL REFERENCES source_monitor_runs(run_id),
  sheet_key TEXT NOT NULL REFERENCES source_sheets(sheet_key),
  state TEXT NOT NULL,
  fetch_complete BOOLEAN NOT NULL DEFAULT FALSE,
  discovery_complete BOOLEAN NOT NULL DEFAULT FALSE,
  schema_hash TEXT NOT NULL DEFAULT '',
  content_hash TEXT NOT NULL DEFAULT '',
  physical_row_count INTEGER NOT NULL DEFAULT 0,
  structured_record_count INTEGER NOT NULL DEFAULT 0,
  record_count INTEGER NOT NULL DEFAULT 0,
  source_file_hash TEXT NOT NULL DEFAULT '',
  captured_at TEXT NOT NULL,
  published_at TEXT,
  UNIQUE(run_id,sheet_key)
);
CREATE INDEX IF NOT EXISTS idx_source_sheet_snapshots_lkg
  ON source_sheet_snapshots(sheet_key,state,captured_at DESC);

CREATE TABLE IF NOT EXISTS source_sheet_snapshot_records (
  snapshot_id TEXT NOT NULL REFERENCES source_sheet_snapshots(snapshot_id),
  stable_record_key TEXT NOT NULL,
  provider_record_id TEXT,
  content_hash TEXT NOT NULL,
  canonical_job_id TEXT,
  row_coordinate TEXT,
  payload_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY(snapshot_id,stable_record_key)
);
CREATE INDEX IF NOT EXISTS idx_source_sheet_snapshot_records_identity
  ON source_sheet_snapshot_records(stable_record_key,snapshot_id);

CREATE TABLE IF NOT EXISTS source_monitor_alerts (
  alert_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL REFERENCES source_monitor_runs(run_id),
  document_key TEXT REFERENCES source_documents(document_key),
  sheet_key TEXT REFERENCES source_sheets(sheet_key),
  alert_code TEXT NOT NULL,
  severity TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT 'OPEN',
  detail TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  resolved_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_source_monitor_alerts_open
  ON source_monitor_alerts(state,severity,created_at DESC);
"""


def sql():
    return _SQL.strip() + "\n"


def checksum():
    return hashlib.sha256(sql().encode("utf-8")).hexdigest()
