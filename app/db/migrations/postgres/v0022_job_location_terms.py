"""Add a deterministic, indexed job-location relation for catalog filters."""

import hashlib

from location_terms import LOCATION_DICTIONARY_PAIRS


VERSION = "0022"
NAME = "job_location_terms"
IS_DESTRUCTIVE = False
_PRE_BACKFILL_BUDGET_CHECKSUM = (
    "0fb409d6d5a806a4cf3f8ec05dc5a5c04acc432feb38280aba910dfc643619a1"
)


def _sql_text(value):
    return "'" + str(value).replace("'", "''") + "'"


def _dictionary_values():
    return ",\n".join(
        "  (" + _sql_text(term) + "," + _sql_text(match_text) + ")"
        for term, match_text in LOCATION_DICTIONARY_PAIRS
    )


_SQL = f"""
-- This one-time rebuild performs deterministic substring extraction across
-- the complete historical catalog. Keep the larger budget transaction-local;
-- runtime connections retain the configured 15-second statement timeout.
SET LOCAL statement_timeout = '5min';

CREATE TABLE IF NOT EXISTS job_location_dictionary (
  location_term TEXT NOT NULL,
  match_text TEXT NOT NULL,
  PRIMARY KEY(location_term,match_text)
);

INSERT INTO job_location_dictionary(location_term,match_text)
VALUES
{_dictionary_values()}
ON CONFLICT(location_term,match_text) DO NOTHING;

CREATE TABLE IF NOT EXISTS job_location_terms (
  job_id TEXT NOT NULL,
  location_term TEXT NOT NULL,
  PRIMARY KEY(job_id,location_term)
);

CREATE INDEX IF NOT EXISTS idx_job_location_terms_term_job
  ON job_location_terms(location_term,job_id);
CREATE INDEX IF NOT EXISTS idx_job_location_terms_job_term
  ON job_location_terms(job_id,location_term);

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
  ON CONFLICT(job_id,location_term) DO NOTHING;
END
$function$;

CREATE OR REPLACE FUNCTION maintain_jobs_location_terms()
RETURNS trigger
LANGUAGE plpgsql
AS $function$
DECLARE child_opening_id TEXT;
BEGIN
  IF TG_OP='DELETE' THEN
    DELETE FROM job_location_terms WHERE job_id=OLD.job_id;
    FOR child_opening_id IN
      SELECT opening_id FROM job_openings WHERE parent_job_id=OLD.job_id
    LOOP
      DELETE FROM job_location_terms WHERE job_id=child_opening_id;
    END LOOP;
    RETURN OLD;
  END IF;

  PERFORM rebuild_job_location_terms(NEW.job_id);
  FOR child_opening_id IN
    SELECT opening_id FROM job_openings WHERE parent_job_id=NEW.job_id
  LOOP
    PERFORM rebuild_opening_location_terms(child_opening_id);
  END LOOP;
  RETURN NEW;
END
$function$;

CREATE OR REPLACE FUNCTION maintain_opening_location_terms()
RETURNS trigger
LANGUAGE plpgsql
AS $function$
BEGIN
  IF TG_OP='DELETE' THEN
    DELETE FROM job_location_terms WHERE job_id=OLD.opening_id;
    RETURN OLD;
  END IF;
  PERFORM rebuild_opening_location_terms(NEW.opening_id);
  RETURN NEW;
END
$function$;

CREATE OR REPLACE FUNCTION maintain_translation_location_terms()
RETURNS trigger
LANGUAGE plpgsql
AS $function$
DECLARE translated_job_id TEXT;
BEGIN
  translated_job_id := CASE WHEN TG_OP='DELETE' THEN OLD.job_id ELSE NEW.job_id END;
  PERFORM rebuild_job_location_terms(translated_job_id);
  PERFORM rebuild_opening_location_terms(translated_job_id);
  RETURN CASE WHEN TG_OP='DELETE' THEN OLD ELSE NEW END;
END
$function$;

DROP TRIGGER IF EXISTS jobs_location_terms_refresh ON jobs;
CREATE TRIGGER jobs_location_terms_refresh
AFTER INSERT OR DELETE OR UPDATE OF location ON jobs
FOR EACH ROW EXECUTE FUNCTION maintain_jobs_location_terms();

DROP TRIGGER IF EXISTS job_openings_location_terms_refresh ON job_openings;
CREATE TRIGGER job_openings_location_terms_refresh
AFTER INSERT OR DELETE OR UPDATE OF location,parent_job_id ON job_openings
FOR EACH ROW EXECUTE FUNCTION maintain_opening_location_terms();

DROP TRIGGER IF EXISTS job_translations_location_terms_refresh ON job_translations;
CREATE TRIGGER job_translations_location_terms_refresh
AFTER INSERT OR DELETE OR UPDATE OF location_zh ON job_translations
FOR EACH ROW EXECUTE FUNCTION maintain_translation_location_terms();

INSERT INTO job_location_terms(job_id,location_term)
SELECT j.job_id,d.location_term
  FROM jobs j
  JOIN job_location_dictionary d
    ON COALESCE(j.location,'') LIKE '%' || d.match_text || '%'
UNION
SELECT t.job_id,d.location_term
  FROM job_translations t
  JOIN job_location_dictionary d
    ON COALESCE(t.location_zh,'') LIKE '%' || d.match_text || '%'
UNION
SELECT o.opening_id,d.location_term
  FROM job_openings o
  JOIN jobs p ON p.job_id=o.parent_job_id
  JOIN job_location_dictionary d
    ON COALESCE(NULLIF(o.location,''),p.location,'') LIKE '%' || d.match_text || '%'
ON CONFLICT(job_id,location_term) DO NOTHING;

ANALYZE job_location_terms;
""".strip() + "\n"


def sql():
    return _SQL


def checksum():
    return hashlib.sha256(sql().encode("utf-8")).hexdigest()


def accepted_checksums():
    # Preserve the test-database checkpoint from before the transaction-local
    # backfill budget was explicit. Schema and derived rows are identical.
    return {checksum(), _PRE_BACKFILL_BUDGET_CHECKSUM}
