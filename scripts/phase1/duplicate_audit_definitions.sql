-- Run only on an explicitly named *_test database (port 55441).
-- Canonical machine entrypoint: python app/job_radar.py duplicate-audit --output PATH

-- Group-level duplicate metric: one group per normalized combination.
SELECT company_id, normalized_job_title, normalized_location,
       normalized_recruitment_type, normalized_graduation_cohort,
       COUNT(*) AS record_count, COUNT(*) - 1 AS extra_records
FROM hybrid_public_jobs
GROUP BY 1,2,3,4,5 HAVING COUNT(*) > 1;

-- Source-level uniqueness: a stable source record key must never repeat.
SELECT source_id, source_record_key, COUNT(*) AS record_count
FROM job_source_records
WHERE COALESCE(source_record_key,'') <> ''
GROUP BY 1,2 HAVING COUNT(*) > 1;

-- Confirmed cross-source canonical groups (group count, not row count).
SELECT canonical_job_id, COUNT(DISTINCT source_id) AS source_count,
       COUNT(*) AS link_count
FROM canonical_job_source_links
WHERE match_type IN ('EXACT_MATCH','HIGH_CONFIDENCE')
GROUP BY canonical_job_id HAVING COUNT(DISTINCT source_id) > 1;

-- POSSIBLE_MATCH is a link/record count and is intentionally not merged.
SELECT COUNT(*) FROM canonical_job_source_links
WHERE match_type = 'POSSIBLE_MATCH';
