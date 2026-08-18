"""Deduplicate profile analysis jobs by the scoring-input digest."""

import hashlib


VERSION = "0028"
NAME = "profile_analysis_hash"
IS_DESTRUCTIVE = False

_SQL = """
ALTER TABLE profile_analysis_jobs
  ADD COLUMN IF NOT EXISTS profile_hash TEXT NOT NULL DEFAULT '';
"""


def sql():
    return _SQL.strip() + "\n"


def checksum():
    return hashlib.sha256(sql().encode("utf-8")).hexdigest()
