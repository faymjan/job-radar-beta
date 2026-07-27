# -*- coding: utf-8 -*-
"""Phase-one fresh/previous graduate modeling regression."""
import os
import shutil
import sys
import tempfile


TMP = tempfile.mkdtemp(prefix="jrb_graduate_phase1_")
os.environ.update({
    "DATABASE_BACKEND": "sqlite", "DATABASE_URL": "",
    "SESSION_SECRET": "x" * 24, "SIGN_SECRET": "y" * 24,
    "CSRF_SECRET": "z" * 24, "SYNC_SECRET": "s" * 24,
    "JOBRADAR_DATA_DIR": TMP,
})
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))

import graduate_data
import graduate_eligibility
import store


def main():
    try:
        store.init_db()
        # Legacy clients do not send the new graduation_status field.  The
        # additive column must preserve their profile save path.
        legacy_profile_version = store.upsert_profile(
            "legacy-profile-user", {"grad_year": 2027, "self_intro": "测试"})
        legacy_profile = store.get_profile("legacy-profile-user")
        assert legacy_profile_version == 1
        assert legacy_profile["graduation_status"] == "UNKNOWN"
        cases = {
            "fresh": ("2027届校园招聘，仅限应届毕业生", "FRESH_GRADUATE_ONLY"),
            "previous": ("往届生可报，离校未就业毕业生优先", "PREVIOUS_GRADUATE_ONLY"),
            "both": ("应往届均可，不限毕业年份", "FRESH_AND_PREVIOUS"),
            "range": ("面向2024—2027届毕业生", "GRADUATE_YEAR_RANGE"),
            "student": ("暑期实习，仅限在校生", "CURRENT_STUDENT_ONLY"),
            "early": ("Early Career / Recent Graduate", "PREVIOUS_GRADUATE_ONLY"),
            "social": ("Senior Manager 高级经理，8年以上经验", "NON_TARGET_SOCIAL_RECRUITMENT"),
            "unknown": ("产品运营", "UNCERTAIN"),
        }
        for name, (text, expected) in cases.items():
            result = graduate_eligibility.classify(
                {"title": text, "description": text})
            assert result["audience_type"] == expected, (name, result)
        both = graduate_eligibility.classify({"description": "应往届不限"})
        assert both["fresh_graduate_eligible"] and both["previous_graduate_eligible"]
        unknown = graduate_eligibility.classify({"title": "软件工程师"})
        assert unknown["review_required"] and unknown["audience_type"] == "UNCERTAIN"

        job = {
            "job_id": "job-1", "company": "测试大学", "position": "2026届招聘",
            "requirements": "2024—2026届毕业生均可", "sources": ["td1"],
            "record_kind": "atomic",
        }
        store.upsert_job(job, source_records={"td1": job})
        before = store.conn().execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        result = graduate_eligibility.classify_job(job)
        after = store.conn().execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        assert before == after == 1
        assert result["fresh_graduate_eligible"] and result["previous_graduate_eligible"]

        c = store.conn()
        ts = store.now_iso()
        employer_id = store.company_key("测试大学")
        c.execute(
            """INSERT INTO company_source_assets(
                 company_id,company_name,refreshed_at) VALUES(?,?,?)""",
            (employer_id, "测试大学", ts))
        c.commit()
        c.close()
        graduate_data.seed_employers()
        fresh = graduate_data.enroll_audience(
            employer_id, "FRESH_GRADUATE", state="SHADOW_SYNC")
        previous = graduate_data.enroll_audience(
            employer_id, "PREVIOUS_GRADUATE", state="LEGACY_ONLY")
        assert fresh["migration_state"] == "SHADOW_SYNC"
        assert previous["migration_state"] == "LEGACY_ONLY"
        status, rolled = graduate_data.rollback_audience(
            employer_id, "FRESH_GRADUATE", "test", "drill")
        assert status == "ok" and rolled["migration_state"] == "LEGACY_ONLY"
        assert store.get_job("job-1") is not None
        print("graduate employment phase1 tests: ok")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
