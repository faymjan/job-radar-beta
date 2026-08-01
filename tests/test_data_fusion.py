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
        class EmptyRows:
            @staticmethod
            def fetchall():
                return []

        class FakePostgresConnection:
            backend = "postgresql"

            def __init__(self):
                self.parameter_counts = []

            def execute(self, statement, params=()):
                self.parameter_counts.append(len(params))
                assert statement.count("?") == len(params)
                return EmptyRows()

        large_connection = FakePostgresConnection()
        data_fusion._fetch_rows_for_job_ids(
            large_connection,
            "SELECT job_id FROM jobs WHERE job_id IN ({placeholders})",
            [f"job-{index}" for index in range(70000)],
        )
        assert large_connection.parameter_counts == [50000, 20000]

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

        # Zero limits are the explicit full-refresh mode used by phase1. They
        # must never collapse back to the historical max(1, limit) behavior.
        second_company = "全量刷新边界测试"
        second_employer_id = store.company_key(second_company)
        c = store.conn()
        c.execute(
            """INSERT INTO employer_entities(
                 employer_id,canonical_name,entity_type,created_at,updated_at)
               VALUES(?,?,?,?,?)""",
            (second_employer_id, second_company, "PRIVATE_COMPANY",
             store.now_iso(), store.now_iso()),
        )
        c.commit()
        c.close()
        second_job = {
            "job_id": "job-full-refresh", "company": second_company,
            "position": "数据工程师", "location": "北京",
            "apply_url": "https://example.com/jobs/full-refresh",
            "sources": ["sheet-full-refresh"],
        }
        store.upsert_job(
            second_job, source_records={"sheet-full-refresh": second_job})
        c = store.conn()
        employer_ids, job_ids = data_fusion._pilot_job_ids(c, 0, 0)
        assert employer_ids == {employer_id, second_employer_id}, employer_ids
        assert set(job_ids) == {"job-a", "job-b", "job-full-refresh"}, job_ids
        bounded_employers, bounded_jobs = data_fusion._pilot_job_ids(c, 1, 1)
        assert len(bounded_employers) == 1
        assert len(bounded_jobs) == 1
        canonical_columns = {
            row[1] for row in c.execute(
                "PRAGMA table_info(fusion_canonical_jobs)").fetchall()
        }
        assert {"canonical_job_id", "canonical_employer_id", "canonical_title"} \
            <= canonical_columns
        assert "job_id" not in canonical_columns
        c.close()
        print("data fusion tests: ok")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
