"""Replace an unbounded-text B-tree key with a fixed-width digest key."""

import hashlib


VERSION = "0004"
NAME = "long_text_unique_key_compatibility"
IS_DESTRUCTIVE = False


_SQL = r"""
ALTER TABLE job_field_enrichment
  DROP CONSTRAINT IF EXISTS
  job_field_enrichment_job_id_field_name_source_new_value_key;

CREATE UNIQUE INDEX IF NOT EXISTS uq_job_field_enrichment_value_digest
  ON job_field_enrichment(
    job_id,
    field_name,
    source,
    (CASE WHEN new_value IS NULL THEN NULL
          ELSE digest(new_value, 'sha256') END)
  );
"""


def sql():
    return _SQL.strip() + "\n"


def checksum():
    return hashlib.sha256(sql().encode("utf-8")).hexdigest()
