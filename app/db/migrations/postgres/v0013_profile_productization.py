"""Add confirmed graduation dates and asynchronous profile analysis state."""

import hashlib


VERSION = "0013"
NAME = "profile_productization"
IS_DESTRUCTIVE = False


_SQL = r"""
ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS actual_graduation_date DATE;
ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS expected_graduation_date DATE;
ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS graduation_date_source TEXT;
ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS graduation_date_confidence NUMERIC(5,4) NOT NULL DEFAULT 0;
ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS graduation_cohort_year INTEGER;
ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS months_since_graduation INTEGER;

CREATE TABLE IF NOT EXISTS profile_analysis_jobs (
  user_id TEXT PRIMARY KEY,
  profile_version INTEGER NOT NULL,
  status TEXT NOT NULL,
  steps_json TEXT NOT NULL DEFAULT '[]',
  error_code TEXT,
  queued_at TEXT NOT NULL,
  started_at TEXT,
  completed_at TEXT,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(user_id) REFERENCES users(user_id)
);
CREATE INDEX IF NOT EXISTS idx_profile_analysis_status
  ON profile_analysis_jobs(status,updated_at,user_id);
"""


def sql():
    return _SQL.strip() + "\n"


def checksum():
    return hashlib.sha256(sql().encode("utf-8")).hexdigest()
