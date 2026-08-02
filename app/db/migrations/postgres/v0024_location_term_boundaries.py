"""Remove the documented Anshan/Maanshan substring collision."""

import hashlib


VERSION = "0024"
NAME = "location_term_boundaries"
IS_DESTRUCTIVE = False


_SQL = r"""
CREATE OR REPLACE FUNCTION rebuild_job_location_terms(target_job_id TEXT)
RETURNS VOID
LANGUAGE plpgsql
AS $function$
BEGIN
  DELETE FROM job_location_terms WHERE job_id=target_job_id;
  INSERT INTO job_location_terms(job_id,location_term)
  SELECT target_job_id,d.location_term
    FROM (
      SELECT j.location AS location_value
        FROM jobs j WHERE j.job_id=target_job_id
      UNION ALL
      SELECT t.location_zh AS location_value
        FROM job_translations t WHERE t.job_id=target_job_id
    ) values_source
    JOIN job_location_dictionary d
      ON COALESCE(values_source.location_value,'') LIKE '%' || d.match_text || '%'
     AND (d.match_text<>'鞍山'
          OR COALESCE(values_source.location_value,'') ~ '(^|[^马])鞍山')
  ON CONFLICT(job_id,location_term) DO NOTHING;
END
$function$;

CREATE OR REPLACE FUNCTION rebuild_opening_location_terms(target_opening_id TEXT)
RETURNS VOID
LANGUAGE plpgsql
AS $function$
BEGIN
  DELETE FROM job_location_terms WHERE job_id=target_opening_id;
  INSERT INTO job_location_terms(job_id,location_term)
  SELECT target_opening_id,d.location_term
    FROM (
      SELECT COALESCE(NULLIF(o.location,''),p.location) AS location_value
        FROM job_openings o
        JOIN jobs p ON p.job_id=o.parent_job_id
       WHERE o.opening_id=target_opening_id
      UNION ALL
      SELECT t.location_zh AS location_value
        FROM job_translations t WHERE t.job_id=target_opening_id
    ) values_source
    JOIN job_location_dictionary d
      ON COALESCE(values_source.location_value,'') LIKE '%' || d.match_text || '%'
     AND (d.match_text<>'鞍山'
          OR COALESCE(values_source.location_value,'') ~ '(^|[^马])鞍山')
  ON CONFLICT(job_id,location_term) DO NOTHING;
END
$function$;

DELETE FROM job_location_terms indexed
 WHERE indexed.location_term='鞍山'
   AND NOT EXISTS (
     SELECT 1 FROM jobs j
      WHERE j.job_id=indexed.job_id
        AND COALESCE(j.location,'') ~ '(^|[^马])鞍山'
   )
   AND NOT EXISTS (
     SELECT 1 FROM job_translations t
      WHERE t.job_id=indexed.job_id
        AND COALESCE(t.location_zh,'') ~ '(^|[^马])鞍山'
   )
   AND NOT EXISTS (
     SELECT 1 FROM job_openings o
     JOIN jobs p ON p.job_id=o.parent_job_id
       WHERE o.opening_id=indexed.job_id
         AND COALESCE(NULLIF(o.location,''),p.location,'') ~ '(^|[^马])鞍山'
   );

ANALYZE job_location_terms;
""".strip() + "\n"


def sql():
    return _SQL


def checksum():
    return hashlib.sha256(sql().encode("utf-8")).hexdigest()
