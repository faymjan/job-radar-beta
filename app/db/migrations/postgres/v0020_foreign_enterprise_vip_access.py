"""Add evidence-gated foreign-enterprise job access fields."""

import hashlib


VERSION = "0020"
NAME = "foreign_enterprise_vip_access"
IS_DESTRUCTIVE = False


_SQL = r"""
ALTER TABLE jobs
  ADD COLUMN IF NOT EXISTS enterprise_nature TEXT NOT NULL DEFAULT 'UNKNOWN';
ALTER TABLE jobs
  ADD COLUMN IF NOT EXISTS enterprise_nature_evidence_type TEXT;
ALTER TABLE jobs
  ADD COLUMN IF NOT EXISTS enterprise_nature_evidence_url TEXT;
ALTER TABLE jobs
  ADD COLUMN IF NOT EXISTS enterprise_nature_evidence_detail TEXT;
ALTER TABLE jobs
  ADD COLUMN IF NOT EXISTS enterprise_nature_evidence_captured_at TEXT;
ALTER TABLE jobs
  ADD COLUMN IF NOT EXISTS enterprise_nature_evidence_confidence NUMERIC NOT NULL DEFAULT 0;
ALTER TABLE jobs
  ADD COLUMN IF NOT EXISTS enterprise_nature_rule_version TEXT NOT NULL DEFAULT 'enterprise-nature-v1';

CREATE INDEX IF NOT EXISTS idx_jobs_enterprise_nature
  ON jobs(enterprise_nature,enterprise_nature_evidence_type,
          enterprise_nature_evidence_confidence);

DO $migration$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname='jobs_enterprise_nature_check'
  ) THEN
    ALTER TABLE jobs ADD CONSTRAINT jobs_enterprise_nature_check CHECK (
      enterprise_nature IN (
        'FOREIGN_ENTERPRISE','STATE_OWNED_ENTERPRISE','PRIVATE_ENTERPRISE',
        'JOINT_VENTURE','GOVERNMENT_OR_PUBLIC_INSTITUTION',
        'NONPROFIT_OR_SOCIAL_ORGANIZATION','OTHER','UNKNOWN'
      )
    );
  END IF;
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname='jobs_enterprise_nature_evidence_type_check'
  ) THEN
    ALTER TABLE jobs ADD CONSTRAINT jobs_enterprise_nature_evidence_type_check CHECK (
      enterprise_nature_evidence_type IS NULL OR
      enterprise_nature_evidence_type IN (
        'SOURCE_EXPLICIT','OFFICIAL_WEBSITE','OFFICIAL_CAREERS_SITE','VERIFIED_REGISTRY'
      )
    );
  END IF;
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname='jobs_enterprise_nature_confidence_check'
  ) THEN
    ALTER TABLE jobs ADD CONSTRAINT jobs_enterprise_nature_confidence_check CHECK (
      enterprise_nature_evidence_confidence BETWEEN 0 AND 1
    );
  END IF;
END
$migration$;
"""


def sql():
    return _SQL.strip() + "\n"


def checksum():
    return hashlib.sha256(sql().encode("utf-8")).hexdigest()

