"""Add the minimal canonical-subject and recruiting-organization model."""

import hashlib


VERSION = "0026"
NAME = "company_organization_nature"
IS_DESTRUCTIVE = False


_SQL = r"""
CREATE TABLE IF NOT EXISTS company_organization_review_batches (
  review_batch_id TEXT PRIMARY KEY,
  batch_type TEXT NOT NULL,
  batch_status TEXT NOT NULL DEFAULT 'DRAFT',
  input_manifest TEXT NOT NULL,
  input_manifest_sha256 TEXT NOT NULL,
  expected_entity_count INTEGER NOT NULL DEFAULT 0,
  expected_job_count INTEGER NOT NULL DEFAULT 0,
  approved_by TEXT,
  approved_at TEXT,
  backup_path TEXT,
  backup_sha256 TEXT,
  rollback_status TEXT NOT NULL DEFAULT 'NOT_REQUIRED',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  CONSTRAINT company_org_batch_status_check CHECK (
    batch_status IN ('DRAFT','APPROVED','APPLYING','APPLIED','ROLLED_BACK','FAILED')
  ),
  CONSTRAINT company_org_batch_rollback_check CHECK (
    rollback_status IN ('NOT_REQUIRED','READY','RUNNING','COMPLETE','FAILED')
  )
);

ALTER TABLE employer_entities
  ADD COLUMN IF NOT EXISTS enterprise_nature TEXT;
ALTER TABLE employer_entities
  ADD COLUMN IF NOT EXISTS enterprise_nature_status TEXT NOT NULL DEFAULT 'PENDING_REVIEW';
ALTER TABLE employer_entities
  ADD COLUMN IF NOT EXISTS enterprise_nature_source_type TEXT;
ALTER TABLE employer_entities
  ADD COLUMN IF NOT EXISTS enterprise_nature_evidence_id TEXT;
ALTER TABLE employer_entities
  ADD COLUMN IF NOT EXISTS enterprise_nature_review_batch_id TEXT;
ALTER TABLE employer_entities
  ADD COLUMN IF NOT EXISTS enterprise_nature_conflict_reason TEXT;

CREATE TABLE IF NOT EXISTS recruiting_organizations (
  recruiting_organization_id TEXT PRIMARY KEY,
  canonical_employer_id TEXT NOT NULL REFERENCES employer_entities(employer_id),
  full_name TEXT NOT NULL,
  organization_type TEXT NOT NULL DEFAULT 'OTHER',
  job_display_name TEXT NOT NULL,
  manual_confirmation_status TEXT NOT NULL DEFAULT 'PENDING_REVIEW',
  raw_source_name TEXT NOT NULL,
  source_evidence_id TEXT,
  review_id TEXT,
  review_batch_id TEXT NOT NULL REFERENCES company_organization_review_batches(review_batch_id),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE(canonical_employer_id,full_name)
);

CREATE TABLE IF NOT EXISTS job_subject_assignments (
  assignment_id TEXT PRIMARY KEY,
  canonical_employer_id TEXT NOT NULL REFERENCES employer_entities(employer_id),
  recruiting_organization_id TEXT REFERENCES recruiting_organizations(recruiting_organization_id),
  job_display_subject TEXT NOT NULL,
  raw_source_name TEXT NOT NULL,
  raw_record_id TEXT REFERENCES raw_job_source_record(raw_record_id),
  source_record_id TEXT REFERENCES fusion_source_job_record(source_record_id),
  fusion_canonical_job_id TEXT REFERENCES fusion_canonical_jobs(canonical_job_id),
  canonical_job_id TEXT NOT NULL,
  root_job_id TEXT NOT NULL,
  review_id TEXT NOT NULL,
  review_batch_id TEXT NOT NULL REFERENCES company_organization_review_batches(review_batch_id),
  assignment_status TEXT NOT NULL DEFAULT 'CONFIRMED',
  idempotency_key TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  CONSTRAINT job_subject_assignment_status_check CHECK (
    assignment_status IN ('CONFIRMED','PENDING_REVIEW','REVOKED')
  )
);

CREATE TABLE IF NOT EXISTS company_organization_change_history (
  change_id TEXT PRIMARY KEY,
  change_order BIGSERIAL NOT NULL UNIQUE,
  review_batch_id TEXT NOT NULL REFERENCES company_organization_review_batches(review_batch_id),
  table_name TEXT NOT NULL,
  record_key TEXT NOT NULL,
  operation TEXT NOT NULL,
  before_json TEXT NOT NULL DEFAULT '{}',
  after_json TEXT NOT NULL DEFAULT '{}',
  idempotency_key TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL,
  CONSTRAINT company_org_change_operation_check CHECK (
    operation IN ('INSERT','UPDATE','DELETE','PROJECTION_REBUILD')
  )
);

CREATE INDEX IF NOT EXISTS idx_employer_enterprise_nature_explicit
  ON employer_entities(enterprise_nature,canonical_name,employer_id)
  WHERE enterprise_nature_status IN (
    'MANUAL_CONFIRMED','SAFE_NORMALIZED','CONDITIONAL_NORMALIZED'
  );
CREATE INDEX IF NOT EXISTS idx_employer_enterprise_nature_pending
  ON employer_entities(enterprise_nature_status,employer_id)
  WHERE enterprise_nature_status IN (
    'PENDING_REVIEW','BLOCKED_CONFLICT','INVALID_SOURCE_ONLY'
  );
CREATE INDEX IF NOT EXISTS idx_recruiting_org_canonical
  ON recruiting_organizations(canonical_employer_id,full_name);
CREATE INDEX IF NOT EXISTS idx_job_subject_assignment_canonical
  ON job_subject_assignments(canonical_employer_id,root_job_id,canonical_job_id);
CREATE INDEX IF NOT EXISTS idx_job_subject_assignment_org
  ON job_subject_assignments(recruiting_organization_id,root_job_id)
  WHERE recruiting_organization_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_company_org_change_batch
  ON company_organization_change_history(review_batch_id,change_order,table_name,record_key);

DO $migration$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname='employer_enterprise_nature_check'
  ) THEN
    ALTER TABLE employer_entities ADD CONSTRAINT employer_enterprise_nature_check
      CHECK (enterprise_nature IS NULL OR enterprise_nature IN (
        '央企','地方国企','其他国有企业','民营企业','外商独资','中外合资',
        '其他外资企业','事业单位','政府或公共机构','集体企业','其他'
      ));
  END IF;
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname='employer_enterprise_nature_status_check'
  ) THEN
    ALTER TABLE employer_entities ADD CONSTRAINT employer_enterprise_nature_status_check
      CHECK (enterprise_nature_status IN (
        'MANUAL_CONFIRMED','SAFE_NORMALIZED','CONDITIONAL_NORMALIZED',
        'PENDING_REVIEW','BLOCKED_CONFLICT','INVALID_SOURCE_ONLY'
      ));
  END IF;
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname='employer_enterprise_nature_state_value_check'
  ) THEN
    ALTER TABLE employer_entities ADD CONSTRAINT employer_enterprise_nature_state_value_check
      CHECK (
        (enterprise_nature_status IN (
          'MANUAL_CONFIRMED','SAFE_NORMALIZED','CONDITIONAL_NORMALIZED'
        ) AND enterprise_nature IS NOT NULL)
        OR
        (enterprise_nature_status IN (
          'PENDING_REVIEW','BLOCKED_CONFLICT','INVALID_SOURCE_ONLY'
        ) AND enterprise_nature IS NULL)
      );
  END IF;
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname='employer_enterprise_nature_evidence_fk'
  ) THEN
    ALTER TABLE employer_entities ADD CONSTRAINT employer_enterprise_nature_evidence_fk
      FOREIGN KEY (enterprise_nature_evidence_id)
      REFERENCES company_field_evidence(evidence_id);
  END IF;
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname='employer_enterprise_nature_batch_fk'
  ) THEN
    ALTER TABLE employer_entities ADD CONSTRAINT employer_enterprise_nature_batch_fk
      FOREIGN KEY (enterprise_nature_review_batch_id)
      REFERENCES company_organization_review_batches(review_batch_id);
  END IF;
END
$migration$;
"""


def sql():
    return _SQL.strip() + "\n"


def checksum():
    return hashlib.sha256(sql().encode("utf-8")).hexdigest()


_ROLLBACK_SQL = r"""
DROP TABLE IF EXISTS company_organization_change_history;
DROP TABLE IF EXISTS job_subject_assignments;
DROP TABLE IF EXISTS recruiting_organizations;

ALTER TABLE employer_entities
  DROP CONSTRAINT IF EXISTS employer_enterprise_nature_evidence_fk;
ALTER TABLE employer_entities
  DROP CONSTRAINT IF EXISTS employer_enterprise_nature_batch_fk;
ALTER TABLE employer_entities
  DROP CONSTRAINT IF EXISTS employer_enterprise_nature_state_value_check;
ALTER TABLE employer_entities
  DROP CONSTRAINT IF EXISTS employer_enterprise_nature_status_check;
ALTER TABLE employer_entities
  DROP CONSTRAINT IF EXISTS employer_enterprise_nature_check;

DROP INDEX IF EXISTS idx_employer_enterprise_nature_explicit;
DROP INDEX IF EXISTS idx_employer_enterprise_nature_pending;

ALTER TABLE employer_entities
  DROP COLUMN IF EXISTS enterprise_nature_conflict_reason;
ALTER TABLE employer_entities
  DROP COLUMN IF EXISTS enterprise_nature_review_batch_id;
ALTER TABLE employer_entities
  DROP COLUMN IF EXISTS enterprise_nature_evidence_id;
ALTER TABLE employer_entities
  DROP COLUMN IF EXISTS enterprise_nature_source_type;
ALTER TABLE employer_entities
  DROP COLUMN IF EXISTS enterprise_nature_status;
ALTER TABLE employer_entities
  DROP COLUMN IF EXISTS enterprise_nature;

DROP TABLE IF EXISTS company_organization_review_batches;
"""


def rollback_sql():
    """Return schema rollback SQL after batch data has been rolled back."""
    return _ROLLBACK_SQL.strip() + "\n"
