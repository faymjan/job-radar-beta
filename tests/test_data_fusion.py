# -*- coding: utf-8 -*-
"""Bounded multi-source fusion regression tests."""
import os
import shutil
import sys
import tempfile


TMP = tempfile.mkdtemp(prefix="jrb_data_fusion_")
os.environ.update({
    "DATABASE_BACKEND": "sqlite",
    "DATABASE_URL": "",
    "SESSION_SECRET": "x" * 24,
    "SIGN_SECRET": "y" * 24,
    "CSRF_SECRET": "z" * 24,
    "SYNC_SECRET": "s" * 24,
    "JOBRADAR_DATA_DIR": TMP,
})
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))

import data_fusion
import store


def main():
    try:
        store.init_db()
        company = "融合测试科技"
        employer_id = store.company_key(company)
        c = store.conn()
        c.execute(
            """INSERT INTO employer_entities(
                 employer_id,canonical_name,entity_type,created_at,updated_at)
               VALUES(?,?,?,?,?)""",
            (employer_id, company, "PRIVATE_COMPANY", store.now_iso(), store.now_iso()),
        )
        c.commit()
        c.close()

        source_a = {
            "company": company, "position": "后端开发工程师",
            "location": "上海", "requirements": "Python、SQL",
            "apply_url": "https://example.com/jobs/backend-a",
            "batch": "校招", "jiebie_years": [27],
            "_import_batch_id": "batch-a",
        }
        source_b = dict(source_a)
        source_b["apply_url"] = "https://example.com/jobs/backend-b"
        source_b["_import_batch_id"] = "batch-b"
        for job_id, source_id, record in (
            ("job-a", "sheet-a", source_a), ("job-b", "sheet-b", source_b)
        ):
            job = dict(record)
            job.update({"job_id": job_id, "sources": [source_id]})
            store.upsert_job(job, source_records={source_id: record})

        before = store.conn()
        production_jobs_before = before.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        source_rows_before = before.execute("SELECT COUNT(*) FROM job_source_records").fetchone()[0]
        before.close()
        report_dir = os.path.join(TMP, "reports")
        result = data_fusion.run_fusion(
            company_limit=100, job_limit=5000, report_dir=report_dir)
        assert result["protectedJobsBefore"] == production_jobs_before
        assert result["protectedJobsAfter"] == production_jobs_before
        assert result["raw"]["rows"] == 2
        assert result["pilot"]["canonicalJobs"] == 1

        c = store.conn()
        assert c.execute("SELECT COUNT(*) FROM raw_job_source_record").fetchone()[0] == 2
        assert c.execute("SELECT COUNT(*) FROM fusion_source_job_record").fetchone()[0] == 2
        assert c.execute("SELECT COUNT(*) FROM fusion_canonical_jobs").fetchone()[0] == 1
        assert c.execute("SELECT COUNT(*) FROM job_field_enrichment").fetchone()[0] >= 0
        assert c.execute("SELECT COUNT(*) FROM job_source_records").fetchone()[0] == source_rows_before
        c.close()

        # Re-running is idempotent and does not duplicate raw or canonical assets.
        data_fusion.run_fusion(
            company_limit=100, job_limit=5000, report_dir=report_dir)
        c = store.conn()
        assert c.execute("SELECT COUNT(*) FROM raw_job_source_record").fetchone()[0] == 2
        assert c.execute("SELECT COUNT(*) FROM fusion_canonical_jobs").fetchone()[0] == 1
        c.close()
        print("data fusion tests: ok")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
