"""Cache evidence-backed public company summaries without changing v0001."""

import hashlib


VERSION = "0015"
NAME = "company_public_summaries"
IS_DESTRUCTIVE = False


_SQL = r"""
CREATE TABLE IF NOT EXISTS company_public_summaries (
  company_key TEXT PRIMARY KEY REFERENCES employer_entities(employer_id),
  summary_text TEXT NOT NULL,
  summary_source TEXT NOT NULL,
  source_url TEXT,
  source_record TEXT,
  generated_at TIMESTAMPTZ NOT NULL,
  confidence NUMERIC NOT NULL DEFAULT 0,
  generated_by_ai BOOLEAN NOT NULL DEFAULT FALSE,
  verification_status TEXT NOT NULL DEFAULT 'SOURCE_BACKED',
  last_verified_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_company_public_summaries_source
  ON company_public_summaries(summary_source,generated_at DESC,company_key);
"""


def sql():
    return _SQL.strip() + "\n"


def checksum():
    return hashlib.sha256(sql().encode("utf-8")).hexdigest()
