"""Add auditable official company-profile evidence and publish lineage."""

import hashlib


VERSION = "0019"
NAME = "company_profile_evidence"
IS_DESTRUCTIVE = False


_SQL = r"""
CREATE TABLE IF NOT EXISTS company_public_profile_evidence (
  profile_id TEXT PRIMARY KEY,
  company_key TEXT NOT NULL REFERENCES employer_entities(employer_id),
  summary_text TEXT NOT NULL,
  source_type TEXT NOT NULL,
  source_url TEXT NOT NULL,
  source_record TEXT NOT NULL DEFAULT '{}',
  fetched_at TIMESTAMPTZ NOT NULL,
  confidence NUMERIC NOT NULL DEFAULT 0,
  verification_status TEXT NOT NULL DEFAULT 'PENDING',
  published_at TIMESTAMPTZ,
  published_by TEXT,
  content_hash TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL,
  UNIQUE(company_key,source_url,content_hash)
);
CREATE INDEX IF NOT EXISTS idx_company_profile_evidence_company
  ON company_public_profile_evidence(company_key,fetched_at DESC);
DO $migration$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname='company_profile_evidence_confidence_check'
  ) THEN
    ALTER TABLE company_public_profile_evidence ADD CONSTRAINT
      company_profile_evidence_confidence_check CHECK (confidence BETWEEN 0 AND 1);
  END IF;
END
$migration$;
"""


def sql():
    return _SQL.strip() + "\n"


def checksum():
    return hashlib.sha256(sql().encode("utf-8")).hexdigest()
