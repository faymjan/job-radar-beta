#!/usr/bin/env python3
"""Focused date/cohort and experience-month checks for Graduate Eligibility V2."""

import os
import shutil
import sys
import tempfile


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="jobradar-graduate-v2-")
os.environ.update({
    "DATABASE_BACKEND": "sqlite",
    "DATABASE_URL": "",
    "JOBRADAR_DATA_DIR": TMP,
    "SESSION_SECRET": "graduate-v2-session-secret",
    "SIGN_SECRET": "graduate-v2-sign-secret",
    "CSRF_SECRET": "graduate-v2-csrf-secret",
    "SYNC_SECRET": "graduate-v2-sync-secret",
    "SECURE_COOKIE": "0",
})
sys.path.insert(0, os.path.join(ROOT, "app"))

import beta_readiness_backfill
import graduate_eligibility
import server
import store


def main():
    try:
        store.init_db()
        job = {
            "job_id": "graduate-v2-job",
            "company": "Graduate V2 Co.",
            "position": "数据分析师",
            "location": "上海",
            "requirements": "应往届均可，1-3年工作经验",
            "apply_url": "https://example.test/apply",
            "deadline_status": "OPEN",
            "deadline_at": "2027-12-31T23:59:59+08:00",
            "actual_graduation_date": "2021-06-30",
            "as_of_date": "2026-07-27",
            "graduation_date_source": "candidate_profile",
            "graduation_date_confidence": 0.99,
        }
        result = graduate_eligibility.classify(job)
        assert result["actual_graduation_date"] == "2021-06-30"
        assert result["graduation_status"] == "GRADUATED"
        assert result["graduation_cohort_year"] == 2021
        assert result["months_since_graduation"] == 60
        assert result["min_experience_months"] == 12
        assert result["max_experience_months"] == 36
        assert result["accepts_current_students"] is False
        assert result["accepts_fresh_graduates"] is True
        assert result["accepts_past_graduates"] is True
        assert "GRADUATED_0_5_YEARS" in result["recruitment_cohort_labels"]
        assert result["eligibility_result"] == "ELIGIBLE"
        assert result["eligibility_evidence"]["graduation"]["source"] == "candidate_profile"

        actual_over_expected = graduate_eligibility.classify({
            "requirements": "应往届均可",
            "actual_graduation_date": "2025-07-31",
            "expected_graduation_date": "2026-11-30",
            "graduation_status": "UNKNOWN",
            "as_of_date": "2026-07-31",
        })
        assert actual_over_expected["graduation_status"] == "GRADUATED"
        assert actual_over_expected["graduation_cohort_year"] == 2025
        assert actual_over_expected["months_since_graduation"] == 12

        current_student = graduate_eligibility.classify({
            "requirements": "在校生可申请，class of 2027",
            "expected_graduation_date": "2027-11-30",
            "graduation_status": "CURRENT_STUDENT",
            "as_of_date": "2026-07-31",
        })
        assert current_student["graduation_status"] == "CURRENT_STUDENT"
        assert current_student["graduation_cohort_year"] == 2027
        assert current_student["months_since_graduation"] is None

        boundary = graduate_eligibility.classify({
            "requirements": "往届可报，毕业五年内，7年以上工作经验",
            "actual_graduation_date": "2021-07-31",
            "as_of_date": "2026-07-31",
        })
        assert boundary["months_since_graduation"] == 60
        assert boundary["previous_graduate_status"] == "ELIGIBLE"
        assert boundary["min_experience_months"] == 84
        outside_boundary = graduate_eligibility.classify({
            "requirements": "往届可报，毕业五年内，7年以上工作经验",
            "actual_graduation_date": "2021-07-30",
            "as_of_date": "2026-07-31",
        })
        assert outside_boundary["months_since_graduation"] == 60
        # Month precision intentionally keeps the complete 60th month in the
        # accepted window; the next calendar month is outside it.
        next_month = graduate_eligibility.classify({
            "requirements": "往届可报，毕业五年内",
            "actual_graduation_date": "2021-06-30",
            "as_of_date": "2026-07-31",
        })
        assert next_month["months_since_graduation"] == 61
        assert next_month["previous_graduate_status"] == "NOT_ELIGIBLE"

        unknown = graduate_eligibility.classify({
            "requirements": "申请截止日期为2027年6月，工作经验不限",
            "as_of_date": "2026-07-31",
        })
        assert unknown["eligible_graduation_years"] == []
        assert unknown["eligibility_result"] == "UNKNOWN"
        assert unknown["fresh_graduate_status"] == "UNKNOWN"

        cohort_range = graduate_eligibility.classify({
            "requirements": "面向2024—2027届毕业生",
            "as_of_date": "2026-07-31",
        })
        assert cohort_range["eligible_graduation_years"] == [2024, 2025, 2026, 2027]
        assert cohort_range["audience_type"] == "GRADUATE_YEAR_RANGE"
        assert cohort_range["accepted_graduation_date_from"] == "2024-01-01"
        assert cohort_range["accepted_graduation_date_to"] == "2027-12-31"

        store.upsert_job(job, source_records={"v2": job})
        graduate_eligibility.classify_job(job)
        row = store.conn().execute(
            "SELECT actual_graduation_date,months_since_graduation,"
            "min_experience_months,max_experience_months,eligibility_result "
            "FROM job_graduate_eligibility WHERE job_id=?", (job["job_id"],)
        ).fetchone()
        assert row["actual_graduation_date"] == "2021-06-30"
        assert row["months_since_graduation"] == 60
        assert row["min_experience_months"] == 12
        assert row["max_experience_months"] == 36
        assert row["eligibility_result"] == "ELIGIBLE"
        graduate_eligibility.classify_all()
        preserved = store.conn().execute(
            "SELECT actual_graduation_date,graduation_status "
            "FROM job_graduate_eligibility WHERE job_id=?", (job["job_id"],)
        ).fetchone()
        assert preserved["actual_graduation_date"] == "2021-06-30"
        assert preserved["graduation_status"] == "GRADUATED"

        items, total, _, _ = store.search_job_opportunities({}, 1, 10)
        assert total == 1
        public = server._job_public(items[0])
        assert public["user_display_status"] == "OPEN"
        assert public["eligibility_result"] == "ELIGIBLE"
        assert public["recruitment_cohort_labels"]

        connection = store.conn()
        first = beta_readiness_backfill.backfill(connection, execute=False, now="2026-07-27T00:00:00Z")
        assert first["eligibilityChanged"] == 0
        connection.close()
        print("graduate eligibility v2: PASS")
        return 0
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
