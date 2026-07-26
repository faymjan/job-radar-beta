"""Stable current identity for every uploaded source record."""

import hashlib


VERSION = "0006"
NAME = "source_record_current_identity"
IS_DESTRUCTIVE = False


_SQL = r"""
CREATE TABLE IF NOT EXISTS source_record_current_identities (
  source_id TEXT NOT NULL,
  source_record_key TEXT NOT NULL,
  incoming_job_id TEXT NOT NULL,
  canonical_job_id TEXT NOT NULL,
  content_hash TEXT NOT NULL,
  source_updated_at TEXT,
  raw_json TEXT NOT NULL DEFAULT '{}',
  match_type TEXT NOT NULL DEFAULT 'NO_MATCH',
  match_confidence DOUBLE PRECISION NOT NULL DEFAULT 0,
  first_seen_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  last_uploaded_by TEXT,
  revision_number BIGINT NOT NULL DEFAULT 1,
  PRIMARY KEY(source_id,source_record_key)
);

CREATE INDEX IF NOT EXISTS idx_source_record_identity_canonical
  ON source_record_current_identities(canonical_job_id,source_id);

CREATE OR REPLACE FUNCTION company_key(company TEXT)
RETURNS TEXT
LANGUAGE SQL
IMMUTABLE
PARALLEL SAFE
AS $function$
  SELECT 'co_' || substr(
    encode(digest(convert_to(
      lower(regexp_replace(
        normalize(COALESCE(company, ''), NFKC),
        '[[:space:]（）()·•_—-]+', '', 'g')),
      'UTF8'), 'sha1'), 'hex'), 1, 18)
$function$;
"""


def sql():
    return _SQL.strip() + "\n"


def checksum():
    return hashlib.sha256(sql().encode("utf-8")).hexdigest()
