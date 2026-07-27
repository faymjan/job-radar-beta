"""Additive Graduate Eligibility V2 evidence and date fields."""

import hashlib


VERSION = "0012"
NAME = "graduate_eligibility_v2"
IS_DESTRUCTIVE = False


_SQL = r"""
ALTER TABLE job_graduate_eligibility ADD COLUMN IF NOT EXISTS actual_graduation_date DATE;
ALTER TABLE job_graduate_eligibility ADD COLUMN IF NOT EXISTS expected_graduation_date DATE;
ALTER TABLE job_graduate_eligibility ADD COLUMN IF NOT EXISTS graduation_status TEXT NOT NULL DEFAULT 'UNKNOWN';
ALTER TABLE job_graduate_eligibility ADD COLUMN IF NOT EXISTS graduation_date_source TEXT;
ALTER TABLE job_graduate_eligibility ADD COLUMN IF NOT EXISTS graduation_date_confidence NUMERIC(5,4) NOT NULL DEFAULT 0;
ALTER TABLE job_graduate_eligibility ADD COLUMN IF NOT EXISTS graduation_cohort_year INTEGER;
ALTER TABLE job_graduate_eligibility ADD COLUMN IF NOT EXISTS months_since_graduation INTEGER;
ALTER TABLE job_graduate_eligibility ADD COLUMN IF NOT EXISTS accepted_graduation_date_from DATE;
ALTER TABLE job_graduate_eligibility ADD COLUMN IF NOT EXISTS accepted_graduation_date_to DATE;
ALTER TABLE job_graduate_eligibility ADD COLUMN IF NOT EXISTS recruitment_cohort_labels TEXT NOT NULL DEFAULT '[]';
ALTER TABLE job_graduate_eligibility ADD COLUMN IF NOT EXISTS min_experience_months INTEGER;
ALTER TABLE job_graduate_eligibility ADD COLUMN IF NOT EXISTS max_experience_months INTEGER;
ALTER TABLE job_graduate_eligibility ADD COLUMN IF NOT EXISTS accepts_current_students BOOLEAN;
ALTER TABLE job_graduate_eligibility ADD COLUMN IF NOT EXISTS accepts_fresh_graduates BOOLEAN;
ALTER TABLE job_graduate_eligibility ADD COLUMN IF NOT EXISTS accepts_past_graduates BOOLEAN;
ALTER TABLE job_graduate_eligibility ADD COLUMN IF NOT EXISTS eligibility_evidence TEXT NOT NULL DEFAULT '{}';
ALTER TABLE job_graduate_eligibility ADD COLUMN IF NOT EXISTS eligibility_result TEXT NOT NULL DEFAULT 'UNKNOWN';
ALTER TABLE job_graduate_eligibility ADD COLUMN IF NOT EXISTS eligibility_reason TEXT NOT NULL DEFAULT '';

CREATE INDEX IF NOT EXISTS idx_job_graduate_v2_dates
  ON job_graduate_eligibility(graduation_status,graduation_cohort_year,job_id);
CREATE INDEX IF NOT EXISTS idx_job_graduate_v2_acceptance
  ON job_graduate_eligibility(accepts_fresh_graduates,accepts_past_graduates,
                              accepts_current_students,job_id);

DO $migration$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='job_graduate_v2_graduation_status_check') THEN
    ALTER TABLE job_graduate_eligibility ADD CONSTRAINT job_graduate_v2_graduation_status_check
      CHECK (graduation_status IN ('CURRENT_STUDENT','EXPECTED','GRADUATED','UNKNOWN'));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='job_graduate_v2_result_check') THEN
    ALTER TABLE job_graduate_eligibility ADD CONSTRAINT job_graduate_v2_result_check
      CHECK (eligibility_result IN ('ELIGIBLE','NOT_ELIGIBLE','UNKNOWN'));
  END IF;
END
$migration$;
"""


def sql():
    return _SQL.strip() + "\n"


def checksum():
    return hashlib.sha256(sql().encode("utf-8")).hexdigest()
