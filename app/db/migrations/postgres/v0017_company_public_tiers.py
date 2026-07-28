"""Add evidence-backed public tiers, field lineage, and brand priority."""

import hashlib


VERSION = "0017"
NAME = "company_public_tiers"
IS_DESTRUCTIVE = False


_SQL = r"""
ALTER TABLE employer_entities
  ADD COLUMN IF NOT EXISTS public_tier TEXT NOT NULL DEFAULT 'Q';
ALTER TABLE employer_entities
  ADD COLUMN IF NOT EXISTS public_tier_reasons TEXT NOT NULL DEFAULT '[]';
ALTER TABLE employer_entities
  ADD COLUMN IF NOT EXISTS public_tier_evidence TEXT NOT NULL DEFAULT '{}';
ALTER TABLE employer_entities
  ADD COLUMN IF NOT EXISTS public_tier_rule_version TEXT NOT NULL DEFAULT 'unassessed';
ALTER TABLE employer_entities
  ADD COLUMN IF NOT EXISTS public_tier_updated_at TEXT;
ALTER TABLE employer_entities
  ADD COLUMN IF NOT EXISTS profile_completeness_score NUMERIC NOT NULL DEFAULT 0;
ALTER TABLE employer_entities
  ADD COLUMN IF NOT EXISTS source_reliability_score NUMERIC NOT NULL DEFAULT 0;

CREATE INDEX IF NOT EXISTS idx_employer_public_tier
  ON employer_entities(public_tier,source_reliability_score DESC,
                       profile_completeness_score DESC,canonical_name,employer_id);

CREATE TABLE IF NOT EXISTS company_public_tier_audit (
  audit_id TEXT PRIMARY KEY,
  employer_id TEXT NOT NULL REFERENCES employer_entities(employer_id),
  action TEXT NOT NULL,
  before_json TEXT NOT NULL,
  after_json TEXT NOT NULL,
  reason_codes TEXT NOT NULL DEFAULT '[]',
  rule_version TEXT NOT NULL,
  actor TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_company_public_tier_audit_entity
  ON company_public_tier_audit(employer_id,created_at DESC,audit_id);

CREATE TABLE IF NOT EXISTS company_field_evidence (
  evidence_id TEXT PRIMARY KEY,
  company_key TEXT NOT NULL REFERENCES employer_entities(employer_id),
  field_name TEXT NOT NULL,
  field_value TEXT NOT NULL,
  source_type TEXT NOT NULL,
  source_ref TEXT NOT NULL,
  confidence NUMERIC NOT NULL,
  verification_status TEXT NOT NULL,
  verified_at TEXT NOT NULL,
  rule_version TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE(company_key,field_name,rule_version)
);
CREATE INDEX IF NOT EXISTS idx_company_field_evidence_lookup
  ON company_field_evidence(company_key,field_name,verified_at DESC);

CREATE TABLE IF NOT EXISTS company_brand_priorities (
  company_key TEXT PRIMARY KEY REFERENCES employer_entities(employer_id),
  priority INTEGER NOT NULL DEFAULT 0,
  rationale TEXT NOT NULL,
  source TEXT NOT NULL,
  verified_by TEXT NOT NULL,
  verified_at TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_company_brand_priority
  ON company_brand_priorities(priority DESC,company_key);

DO $migration$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname='employer_public_tier_check'
  ) THEN
    ALTER TABLE employer_entities ADD CONSTRAINT employer_public_tier_check
      CHECK (public_tier IN ('A','B','C','Q'));
  END IF;
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname='company_brand_priority_range_check'
  ) THEN
    ALTER TABLE company_brand_priorities ADD CONSTRAINT company_brand_priority_range_check
      CHECK (priority BETWEEN 0 AND 100);
  END IF;
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname='company_field_evidence_confidence_check'
  ) THEN
    ALTER TABLE company_field_evidence ADD CONSTRAINT company_field_evidence_confidence_check
      CHECK (confidence BETWEEN 0 AND 1);
  END IF;
END
$migration$;
"""


def sql():
    return _SQL.strip() + "\n"


def checksum():
    return hashlib.sha256(sql().encode("utf-8")).hexdigest()
