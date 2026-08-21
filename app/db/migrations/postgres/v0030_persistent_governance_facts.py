"""Add the reusable, field-level governance fact layer."""

import hashlib


VERSION = "0030"
NAME = "persistent_governance_facts"
IS_DESTRUCTIVE = False


_SQL = r"""
CREATE TABLE IF NOT EXISTS governance_facts (
  fact_id TEXT PRIMARY KEY,
  subject_type TEXT NOT NULL,
  subject_id TEXT NOT NULL,
  field_name TEXT NOT NULL,
  normalized_value TEXT NOT NULL DEFAULT '',
  display_value TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'PENDING_REVIEW',
  decision TEXT NOT NULL DEFAULT 'NEW_UNRESOLVED_FIELD',
  source_type TEXT NOT NULL DEFAULT 'unknown',
  source_ref TEXT NOT NULL DEFAULT '',
  evidence_hash TEXT NOT NULL DEFAULT '',
  evidence_json TEXT NOT NULL DEFAULT '{}',
  rule_version TEXT NOT NULL DEFAULT 'governance-fact-v1',
  version INTEGER NOT NULL DEFAULT 1,
  last_verified_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(subject_type,subject_id,field_name),
  CONSTRAINT governance_fact_subject_type_check CHECK (subject_type IN ('company','job')),
  CONSTRAINT governance_fact_field_check CHECK (
    field_name IN ('company_name','industry','enterprise_nature','hq_location','job_work_location')
  ),
  CONSTRAINT governance_fact_status_check CHECK (
    status IN ('CONFIRMED','PENDING_REVIEW','CONFLICT','UNRESOLVED')
  )
);

CREATE TABLE IF NOT EXISTS governance_fact_evidence (
  evidence_id TEXT PRIMARY KEY,
  fact_id TEXT NOT NULL REFERENCES governance_facts(fact_id),
  evidence_hash TEXT NOT NULL,
  source_type TEXT NOT NULL,
  source_ref TEXT NOT NULL DEFAULT '',
  evidence_json TEXT NOT NULL DEFAULT '{}',
  material_change BOOLEAN NOT NULL DEFAULT FALSE,
  captured_at TEXT NOT NULL,
  UNIQUE(fact_id,evidence_hash)
);

CREATE TABLE IF NOT EXISTS governance_review_queue (
  review_id TEXT PRIMARY KEY,
  subject_type TEXT NOT NULL,
  subject_id TEXT NOT NULL,
  field_name TEXT NOT NULL,
  reason TEXT NOT NULL,
  payload_json TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL DEFAULT 'OPEN',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  CONSTRAINT governance_review_status_check CHECK (status IN ('OPEN','RESOLVED','SUPERSEDED')),
  UNIQUE(subject_type,subject_id,field_name,reason,status)
);

CREATE INDEX IF NOT EXISTS idx_governance_facts_subject
  ON governance_facts(subject_type,subject_id,field_name);
CREATE INDEX IF NOT EXISTS idx_governance_facts_field_status
  ON governance_facts(field_name,status,updated_at,subject_id);
CREATE INDEX IF NOT EXISTS idx_governance_evidence_fact
  ON governance_fact_evidence(fact_id,captured_at DESC);
CREATE INDEX IF NOT EXISTS idx_governance_review_queue
  ON governance_review_queue(status,field_name,updated_at,subject_id);
"""


def sql():
    return _SQL.strip() + "\n"


def checksum():
    return hashlib.sha256(sql().encode("utf-8")).hexdigest()
