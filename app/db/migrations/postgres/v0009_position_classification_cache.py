"""Precompute position classifiers used by the public opportunity read path."""

import hashlib


VERSION = "0009"
NAME = "position_classification_cache"
IS_DESTRUCTIVE = False


_SQL = r"""
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS position_is_single SMALLINT;
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS position_is_multi_scope SMALLINT;
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS position_classification_version TEXT;
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS position_classified_at TEXT;

UPDATE jobs
   SET position_is_single=is_single_position(position),
       position_is_multi_scope=is_explicit_multi_position_scope(position),
       position_classification_version='position-class-v1',
       position_classified_at=CURRENT_TIMESTAMP::TEXT
 WHERE position_is_single IS NULL
    OR position_is_multi_scope IS NULL
    OR COALESCE(position_classification_version,'')<>'position-class-v1';

ALTER TABLE jobs ALTER COLUMN position_is_single SET DEFAULT 0;
ALTER TABLE jobs ALTER COLUMN position_is_multi_scope SET DEFAULT 0;
ALTER TABLE jobs ALTER COLUMN position_classification_version SET DEFAULT 'position-class-v1';
ALTER TABLE jobs ALTER COLUMN position_is_single SET NOT NULL;
ALTER TABLE jobs ALTER COLUMN position_is_multi_scope SET NOT NULL;
ALTER TABLE jobs ALTER COLUMN position_classification_version SET NOT NULL;

DO $migration$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname='jobs_position_is_single_check'
  ) THEN
    ALTER TABLE jobs ADD CONSTRAINT jobs_position_is_single_check
      CHECK (position_is_single IN (0,1));
  END IF;
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname='jobs_position_is_multi_scope_check'
  ) THEN
    ALTER TABLE jobs ADD CONSTRAINT jobs_position_is_multi_scope_check
      CHECK (position_is_multi_scope IN (0,1));
  END IF;
END
$migration$;
"""


def sql():
    return _SQL.strip() + "\n"


def checksum():
    return hashlib.sha256(sql().encode("utf-8")).hexdigest()
