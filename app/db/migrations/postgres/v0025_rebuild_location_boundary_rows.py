"""Rebuild rows affected by the Anshan/Maanshan boundary correction."""

import hashlib


VERSION = "0025"
NAME = "rebuild_location_boundary_rows"
IS_DESTRUCTIVE = False


_SQL = r"""
SELECT rebuild_job_location_terms(j.job_id)
  FROM jobs j
 WHERE COALESCE(j.location,'') LIKE '%马鞍山%'
    OR EXISTS (
      SELECT 1 FROM job_translations t
       WHERE t.job_id=j.job_id
         AND COALESCE(t.location_zh,'') LIKE '%马鞍山%'
    );

SELECT rebuild_opening_location_terms(o.opening_id)
  FROM job_openings o
  JOIN jobs p ON p.job_id=o.parent_job_id
 WHERE COALESCE(NULLIF(o.location,''),p.location,'') LIKE '%马鞍山%'
    OR EXISTS (
      SELECT 1 FROM job_translations t
       WHERE t.job_id=o.opening_id
         AND COALESCE(t.location_zh,'') LIKE '%马鞍山%'
    );

ANALYZE job_location_terms;
""".strip() + "\n"


def sql():
    return _SQL


def checksum():
    return hashlib.sha256(sql().encode("utf-8")).hexdigest()
