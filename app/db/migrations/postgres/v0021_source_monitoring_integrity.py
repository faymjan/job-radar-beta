"""Harden source monitoring integrity and append-only audit state."""

import hashlib


VERSION = "0021"
NAME = "source_monitoring_integrity"
IS_DESTRUCTIVE = False


_SQL = r"""
CREATE TABLE IF NOT EXISTS source_monitor_idempotency (
  idempotency_key TEXT PRIMARY KEY,
  authority_run_id TEXT NOT NULL UNIQUE,
  state TEXT NOT NULL DEFAULT 'CLAIMED',
  request_hash TEXT NOT NULL DEFAULT '',
  claimed_at TEXT NOT NULL,
  completed_at TEXT,
  metadata_json TEXT NOT NULL DEFAULT '{}',
  CONSTRAINT source_monitor_idempotency_authority_fk
    FOREIGN KEY(authority_run_id) REFERENCES source_monitor_runs(run_id)
    DEFERRABLE INITIALLY DEFERRED
);
CREATE INDEX IF NOT EXISTS idx_source_monitor_idempotency_state
  ON source_monitor_idempotency(state,claimed_at DESC);

CREATE TABLE IF NOT EXISTS source_monitor_stage_events (
  event_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL REFERENCES source_monitor_runs(run_id),
  sheet_run_id TEXT REFERENCES source_sheet_runs(sheet_run_id),
  sheet_key TEXT REFERENCES source_sheets(sheet_key),
  event_ordinal BIGINT NOT NULL,
  stage TEXT NOT NULL,
  event_kind TEXT NOT NULL,
  stage_status TEXT NOT NULL,
  detail_json TEXT NOT NULL DEFAULT '{}',
  occurred_at TEXT NOT NULL,
  UNIQUE(run_id,event_ordinal)
);
CREATE INDEX IF NOT EXISTS idx_source_monitor_stage_events_run
  ON source_monitor_stage_events(run_id,occurred_at,event_ordinal);
CREATE INDEX IF NOT EXISTS idx_source_monitor_stage_events_sheet_run
  ON source_monitor_stage_events(sheet_run_id,occurred_at)
  WHERE sheet_run_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_source_monitor_stage_events_sheet
  ON source_monitor_stage_events(sheet_key,occurred_at)
  WHERE sheet_key IS NOT NULL;

CREATE OR REPLACE FUNCTION reject_source_monitor_stage_event_mutation()
RETURNS trigger
LANGUAGE plpgsql
AS $function$
BEGIN
  RAISE EXCEPTION 'source_monitor_stage_events is append-only'
    USING ERRCODE = '55000';
END
$function$;

CREATE TRIGGER source_monitor_stage_events_append_only
BEFORE UPDATE OR DELETE ON source_monitor_stage_events
FOR EACH ROW EXECUTE FUNCTION reject_source_monitor_stage_event_mutation();

DO $migration$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid='source_sheets'::regclass
      AND conname='source_sheets_last_lkg_snapshot_fk'
  ) THEN
    ALTER TABLE source_sheets
      ADD CONSTRAINT source_sheets_last_lkg_snapshot_fk
      FOREIGN KEY(last_lkg_snapshot_id)
      REFERENCES source_sheet_snapshots(snapshot_id) NOT VALID;
  END IF;
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid='source_sheet_runs'::regclass
      AND conname='source_sheet_runs_snapshot_fk'
  ) THEN
    ALTER TABLE source_sheet_runs
      ADD CONSTRAINT source_sheet_runs_snapshot_fk
      FOREIGN KEY(snapshot_id)
      REFERENCES source_sheet_snapshots(snapshot_id) NOT VALID;
  END IF;
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid='source_monitor_runs'::regclass
      AND conname='source_monitor_runs_duplicate_of_fk'
  ) THEN
    ALTER TABLE source_monitor_runs
      ADD CONSTRAINT source_monitor_runs_duplicate_of_fk
      FOREIGN KEY(duplicate_of_run_id)
      REFERENCES source_monitor_runs(run_id) NOT VALID;
  END IF;
END
$migration$;

DO $migration$
BEGIN
  IF EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid='source_sheets'::regclass
      AND conname='source_sheets_last_lkg_snapshot_fk'
      AND NOT convalidated
  ) AND NOT EXISTS (
    SELECT 1 FROM source_sheets sheet
    LEFT JOIN source_sheet_snapshots snapshot
      ON snapshot.snapshot_id=sheet.last_lkg_snapshot_id
    WHERE sheet.last_lkg_snapshot_id IS NOT NULL
      AND snapshot.snapshot_id IS NULL
  ) THEN
    ALTER TABLE source_sheets
      VALIDATE CONSTRAINT source_sheets_last_lkg_snapshot_fk;
  END IF;
  IF EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid='source_sheet_runs'::regclass
      AND conname='source_sheet_runs_snapshot_fk'
      AND NOT convalidated
  ) AND NOT EXISTS (
    SELECT 1 FROM source_sheet_runs sheet_run
    LEFT JOIN source_sheet_snapshots snapshot
      ON snapshot.snapshot_id=sheet_run.snapshot_id
    WHERE sheet_run.snapshot_id IS NOT NULL
      AND snapshot.snapshot_id IS NULL
  ) THEN
    ALTER TABLE source_sheet_runs
      VALIDATE CONSTRAINT source_sheet_runs_snapshot_fk;
  END IF;
  IF EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid='source_monitor_runs'::regclass
      AND conname='source_monitor_runs_duplicate_of_fk'
      AND NOT convalidated
  ) AND NOT EXISTS (
    SELECT 1 FROM source_monitor_runs duplicate_run
    LEFT JOIN source_monitor_runs authority_run
      ON authority_run.run_id=duplicate_run.duplicate_of_run_id
    WHERE duplicate_run.duplicate_of_run_id IS NOT NULL
      AND authority_run.run_id IS NULL
  ) THEN
    ALTER TABLE source_monitor_runs
      VALIDATE CONSTRAINT source_monitor_runs_duplicate_of_fk;
  END IF;
END
$migration$;

CREATE INDEX IF NOT EXISTS idx_source_sheets_last_lkg_snapshot
  ON source_sheets(last_lkg_snapshot_id)
  WHERE last_lkg_snapshot_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_source_sheet_runs_snapshot
  ON source_sheet_runs(snapshot_id)
  WHERE snapshot_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_source_monitor_runs_duplicate_of
  ON source_monitor_runs(duplicate_of_run_id)
  WHERE duplicate_of_run_id IS NOT NULL;
"""


def sql():
    return _SQL.strip() + "\n"


def checksum():
    return hashlib.sha256(sql().encode("utf-8")).hexdigest()
