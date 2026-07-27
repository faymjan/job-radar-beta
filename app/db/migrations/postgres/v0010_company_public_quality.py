"""Add auditable public-quality state to canonical employer entities."""

import hashlib


VERSION = "0010"
NAME = "company_public_quality"
IS_DESTRUCTIVE = False


_SQL = r"""
ALTER TABLE employer_entities
  ADD COLUMN IF NOT EXISTS public_quality_status TEXT NOT NULL DEFAULT 'NAME_AND_LOCATION_PENDING';
ALTER TABLE employer_entities
  ADD COLUMN IF NOT EXISTS public_quality_reasons TEXT NOT NULL DEFAULT '["NAME_UNSUPPORTED","LOCATION_UNVERIFIED"]';
ALTER TABLE employer_entities
  ADD COLUMN IF NOT EXISTS public_quality_rule_version TEXT NOT NULL DEFAULT 'unassessed';
ALTER TABLE employer_entities
  ADD COLUMN IF NOT EXISTS public_quality_evidence TEXT NOT NULL DEFAULT '{}';
ALTER TABLE employer_entities
  ADD COLUMN IF NOT EXISTS public_quality_updated_at TEXT;

CREATE INDEX IF NOT EXISTS idx_employer_public_quality
  ON employer_entities(public_quality_status,public_quality_rule_version,canonical_name,employer_id);

CREATE TABLE IF NOT EXISTS employer_public_quality_audit (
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
CREATE INDEX IF NOT EXISTS idx_employer_public_quality_audit_entity
  ON employer_public_quality_audit(employer_id,created_at DESC);

DO $migration$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname='employer_public_quality_status_check'
  ) THEN
    ALTER TABLE employer_entities ADD CONSTRAINT employer_public_quality_status_check
      CHECK (public_quality_status IN (
        'PUBLIC_READY','NAME_PENDING','LOCATION_PENDING','NAME_AND_LOCATION_PENDING',
        'INVALID_PLACEHOLDER','IDENTITY_CONFLICT','DISABLED'
      ));
  END IF;
END
$migration$;
"""


def sql():
    return _SQL.strip() + "\n"


def checksum():
    return hashlib.sha256(sql().encode("utf-8")).hexdigest()
