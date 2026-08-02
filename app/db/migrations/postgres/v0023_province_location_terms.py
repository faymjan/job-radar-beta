"""Index province labels that appear directly in public job locations."""

import hashlib

from location_terms import LOCATION_GROUPS


VERSION = "0023"
NAME = "province_location_terms"
IS_DESTRUCTIVE = False


def _sql_text(value):
    return "'" + str(value).replace("'", "''") + "'"


def _province_pairs():
    pairs = set()
    for province, _ in LOCATION_GROUPS:
        aliases = {province}
        for suffix in ("省", "市", "自治区"):
            alias = province.removesuffix(suffix)
            if alias:
                aliases.add(alias)
        for term in aliases:
            for match_text in aliases:
                pairs.add((term, match_text))
    return tuple(sorted(pairs))


def _dictionary_values():
    return ",\n".join(
        "  (" + _sql_text(term) + "," + _sql_text(match_text) + ")"
        for term, match_text in _province_pairs()
    )


_SQL = f"""
INSERT INTO job_location_dictionary(location_term,match_text)
VALUES
{_dictionary_values()}
ON CONFLICT(location_term,match_text) DO NOTHING;

WITH province_dictionary(location_term,match_text) AS (
  VALUES
{_dictionary_values()}
)
INSERT INTO job_location_terms(job_id,location_term)
SELECT j.job_id,d.location_term
  FROM jobs j
  JOIN province_dictionary d
    ON COALESCE(j.location,'') LIKE '%' || d.match_text || '%'
UNION
SELECT t.job_id,d.location_term
  FROM job_translations t
  JOIN province_dictionary d
    ON COALESCE(t.location_zh,'') LIKE '%' || d.match_text || '%'
UNION
SELECT o.opening_id,d.location_term
  FROM job_openings o
  JOIN jobs p ON p.job_id=o.parent_job_id
  JOIN province_dictionary d
    ON COALESCE(NULLIF(o.location,''),p.location,'') LIKE '%' || d.match_text || '%'
ON CONFLICT(job_id,location_term) DO NOTHING;

ANALYZE job_location_terms;
""".strip() + "\n"


def sql():
    return _SQL


def checksum():
    return hashlib.sha256(sql().encode("utf-8")).hexdigest()
