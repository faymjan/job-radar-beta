"""Match PostgreSQL company identifiers to the persisted Python/SQLite rule."""

import hashlib


VERSION = "0007"
NAME = "company_key_unicode_parity"
IS_DESTRUCTIVE = False


_SQL = r"""
CREATE COLLATION IF NOT EXISTS jobradar_unicode (
  provider = icu,
  locale = 'und',
  deterministic = true
);

CREATE OR REPLACE FUNCTION company_key(company TEXT)
RETURNS TEXT
LANGUAGE SQL
IMMUTABLE
PARALLEL SAFE
AS $function$
  SELECT 'co_' || substr(
    encode(digest(convert_to(
      lower(regexp_replace(
        COALESCE(company, '') COLLATE jobradar_unicode,
        '[[:space:]（）()·•_—-]+', '', 'g')),
      'UTF8'), 'sha1'), 'hex'), 1, 18)
$function$;
"""


def sql():
    return _SQL.strip() + "\n"


def checksum():
    return hashlib.sha256(sql().encode("utf-8")).hexdigest()
