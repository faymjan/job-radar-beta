"""Additive beta public API, location and display-status contract."""

import hashlib


VERSION = "0011"
NAME = "beta_readiness_contract"
IS_DESTRUCTIVE = False


_SQL = r"""
ALTER TABLE employer_entities ADD COLUMN IF NOT EXISTS company_location TEXT;
ALTER TABLE employer_entities ADD COLUMN IF NOT EXISTS company_location_type TEXT;
ALTER TABLE employer_entities ADD COLUMN IF NOT EXISTS company_location_source TEXT;
ALTER TABLE employer_entities ADD COLUMN IF NOT EXISTS company_location_verified_at TEXT;
ALTER TABLE employer_entities ADD COLUMN IF NOT EXISTS recruitment_regions TEXT NOT NULL DEFAULT '[]';

ALTER TABLE jobs ADD COLUMN IF NOT EXISTS user_display_status TEXT NOT NULL DEFAULT 'STATUS_UNKNOWN';
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS user_display_status_version TEXT NOT NULL DEFAULT 'job-display-v1';
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS user_display_status_updated_at TEXT;

ALTER TABLE job_graduate_eligibility ADD COLUMN IF NOT EXISTS eligibility_status TEXT NOT NULL DEFAULT 'UNKNOWN';
ALTER TABLE job_graduate_eligibility ADD COLUMN IF NOT EXISTS fresh_graduate_status TEXT NOT NULL DEFAULT 'UNKNOWN';
ALTER TABLE job_graduate_eligibility ADD COLUMN IF NOT EXISTS previous_graduate_status TEXT NOT NULL DEFAULT 'UNKNOWN';
ALTER TABLE job_graduate_eligibility ADD COLUMN IF NOT EXISTS current_student_status TEXT NOT NULL DEFAULT 'UNKNOWN';
ALTER TABLE job_graduate_eligibility ADD COLUMN IF NOT EXISTS eligibility_rule_version TEXT NOT NULL DEFAULT 'graduate-eligibility-v2';

CREATE INDEX IF NOT EXISTS idx_employer_public_location
  ON employer_entities(public_quality_status,company_location_type,employer_id);
CREATE INDEX IF NOT EXISTS idx_jobs_user_display_status
  ON jobs(user_display_status,user_display_status_version,job_id);
CREATE INDEX IF NOT EXISTS idx_job_graduate_v2_status
  ON job_graduate_eligibility(eligibility_status,eligibility_rule_version,job_id);

DO $migration$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='jobs_user_display_status_check') THEN
    ALTER TABLE jobs ADD CONSTRAINT jobs_user_display_status_check
      CHECK (user_display_status IN ('OPEN','CLOSING_SOON','STATUS_UNKNOWN',
        'NEEDS_INFORMATION','QUALIFICATION_UNKNOWN','EXPIRED','CLOSED'));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='job_graduate_v2_status_check') THEN
    ALTER TABLE job_graduate_eligibility ADD CONSTRAINT job_graduate_v2_status_check
      CHECK (eligibility_status IN ('ELIGIBLE','NOT_ELIGIBLE','UNKNOWN')
        AND fresh_graduate_status IN ('ELIGIBLE','NOT_ELIGIBLE','UNKNOWN')
        AND previous_graduate_status IN ('ELIGIBLE','NOT_ELIGIBLE','UNKNOWN')
        AND current_student_status IN ('ELIGIBLE','NOT_ELIGIBLE','UNKNOWN'));
  END IF;
END
$migration$;
"""


def sql():
    return _SQL.strip() + "\n"


def checksum():
    return hashlib.sha256(sql().encode("utf-8")).hexdigest()
