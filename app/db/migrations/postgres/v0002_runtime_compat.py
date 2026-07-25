"""Runtime SQL compatibility helpers required by existing read reports."""

import hashlib


VERSION = "0002"
NAME = "runtime_sql_compatibility"
IS_DESTRUCTIVE = False


_SQL = r"""
CREATE OR REPLACE FUNCTION jobradar_group_concat_step(state TEXT, value TEXT)
RETURNS TEXT
LANGUAGE SQL
IMMUTABLE
PARALLEL SAFE
AS $function$
  SELECT CASE
    WHEN value IS NULL THEN state
    WHEN state IS NULL OR state = '' THEN value
    ELSE state || ',' || value
  END
$function$;

CREATE AGGREGATE group_concat(TEXT) (
  SFUNC = jobradar_group_concat_step,
  STYPE = TEXT
);

CREATE OR REPLACE FUNCTION json_extract(value TEXT, path TEXT)
RETURNS TEXT
LANGUAGE plpgsql
IMMUTABLE
PARALLEL SAFE
AS $function$
BEGIN
  IF value IS NULL OR path IS NULL OR path !~ '^\$\.[A-Za-z0-9_]+$' THEN
    RETURN NULL;
  END IF;
  RETURN value::jsonb ->> substring(path from 3);
EXCEPTION WHEN invalid_text_representation THEN
  RETURN NULL;
END
$function$;
"""


def sql():
    return _SQL.strip() + "\n"


def checksum():
    return hashlib.sha256(sql().encode("utf-8")).hexdigest()
