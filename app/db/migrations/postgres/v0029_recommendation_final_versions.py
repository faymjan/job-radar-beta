"""Persist complete recommendation versions and publish them atomically."""

import hashlib


VERSION = "0029"
NAME = "recommendation_final_versions"
IS_DESTRUCTIVE = False


_SQL = r"""
CREATE TABLE IF NOT EXISTS recommendation_versions (
  user_id TEXT NOT NULL REFERENCES users(user_id),
  recommendation_version TEXT NOT NULL,
  profile_version INTEGER NOT NULL,
  profile_hash TEXT NOT NULL,
  status TEXT NOT NULL,
  item_count BIGINT NOT NULL DEFAULT 0,
  error_code TEXT,
  created_at TEXT NOT NULL,
  completed_at TEXT,
  PRIMARY KEY (user_id,recommendation_version),
  CONSTRAINT recommendation_version_status_check
    CHECK (status IN ('building','completed','failed','superseded'))
);

CREATE TABLE IF NOT EXISTS recommendation_current_versions (
  user_id TEXT PRIMARY KEY REFERENCES users(user_id),
  recommendation_version TEXT NOT NULL,
  profile_version INTEGER NOT NULL,
  profile_hash TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY (user_id,recommendation_version)
    REFERENCES recommendation_versions(user_id,recommendation_version)
);

CREATE TABLE IF NOT EXISTS recommendation_version_items (
  user_id TEXT NOT NULL,
  recommendation_version TEXT NOT NULL,
  target_id TEXT NOT NULL,
  root_job_id TEXT NOT NULL,
  target_kind TEXT NOT NULL,
  final_eligible BOOLEAN NOT NULL DEFAULT TRUE,
  final_score INTEGER NOT NULL,
  rec_level TEXT,
  eligibility TEXT,
  direction_key TEXT NOT NULL,
  direction_precision TEXT,
  evidence_gate TEXT,
  recommendation_group TEXT NOT NULL,
  is_today_new BOOLEAN NOT NULL DEFAULT FALSE,
  daily_tier TEXT NOT NULL DEFAULT 'pool',
  sort_quality INTEGER NOT NULL DEFAULT 0,
  direction_exact BOOLEAN NOT NULL DEFAULT FALSE,
  opening_quality_rank INTEGER NOT NULL DEFAULT 0,
  normalized_company TEXT NOT NULL,
  normalized_position TEXT NOT NULL,
  company TEXT NOT NULL,
  position TEXT NOT NULL,
  location TEXT,
  industry TEXT,
  requirements TEXT,
  deadline_status TEXT,
  rank_position BIGINT,
  job_json TEXT NOT NULL,
  match_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (user_id,recommendation_version,target_id),
  FOREIGN KEY (user_id,recommendation_version)
    REFERENCES recommendation_versions(user_id,recommendation_version)
);

CREATE INDEX IF NOT EXISTS idx_recommendation_versions_status
  ON recommendation_versions(status,created_at,user_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_recommendation_items_rank
  ON recommendation_version_items(user_id,recommendation_version,rank_position)
  WHERE rank_position IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_recommendation_items_page
  ON recommendation_version_items(
    user_id,recommendation_version,final_eligible,rank_position,target_id);
CREATE INDEX IF NOT EXISTS idx_recommendation_items_filters
  ON recommendation_version_items(
    user_id,recommendation_version,rec_level,deadline_status,rank_position);
"""


def sql():
    return _SQL.strip() + "\n"


def checksum():
    return hashlib.sha256(sql().encode("utf-8")).hexdigest()
