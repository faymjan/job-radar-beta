#!/usr/bin/env python3
"""Confirmed profile graduation dates, cohort derivation and validation."""

import datetime
import os
import shutil
import sys
import tempfile


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="jobradar-profile-graduation-")
os.environ.update({
    "DATABASE_BACKEND": "sqlite", "DATABASE_URL": "",
    "JOBRADAR_DATA_DIR": TMP,
    "SESSION_SECRET": "profile-session-secret",
    "SIGN_SECRET": "profile-sign-secret",
    "CSRF_SECRET": "profile-csrf-secret",
    "SYNC_SECRET": "profile-sync-secret",
})
sys.path.insert(0, os.path.join(ROOT, "app"))

import graduate_eligibility
import store


def expect_error(payload, code):
    try:
        store.normalize_profile_graduation(payload, strict=True,
                                           reference_date=datetime.date(2026, 7, 31))
    except store.ProfileValidationError as exc:
        assert exc.code == code, (exc.code, code)
    else:
        raise AssertionError("expected " + code)


def main():
    try:
        store.init_db()
        graduated = store.normalize_profile_graduation({
            "graduation_status": "graduated",
            "actual_graduation_date": "2026-07-01",
            "expected_graduation_date": "2026-06-30",
        }, strict=True, reference_date=datetime.date(2026, 7, 31))
        assert graduated["graduation_cohort_year"] == 2026
        assert graduated["grad_year"] == 2026
        assert graduated["months_since_graduation"] == 0
        assert graduated["graduation_date_source"] == "user_confirmed"
        assert graduated["graduation_date_confidence"] == 1.0

        student = store.normalize_profile_graduation({
            "graduation_status": "studying",
            "expected_graduation_date": "2027-12-15",
        }, strict=True, reference_date=datetime.date(2026, 7, 31))
        assert student["graduation_status"] == "CURRENT_STUDENT"
        assert student["graduation_cohort_year"] == 2027
        assert student["months_since_graduation"] is None

        version = store.upsert_profile("profile-user", student)
        profile = store.get_profile("profile-user")
        assert version == 1 and profile["expected_graduation_date"] == "2027-12-15"
        assert profile["graduation_cohort_year"] == 2027
        changed = store.normalize_profile_graduation({
            "graduation_status": "studying",
            "expected_graduation_date": "2028-06-30",
        }, current=profile, strict=True, reference_date=datetime.date(2026, 7, 31))
        store.upsert_profile("profile-user", changed)
        assert store.get_profile("profile-user")["graduation_cohort_year"] == 2028

        expect_error({"graduation_status": "graduated"},
                     "actual_graduation_date_required")
        expect_error({"graduation_status": "studying"},
                     "expected_graduation_date_required")
        expect_error({"graduation_status": "unknown",
                      "expected_graduation_date": "2027-06-30"},
                     "graduation_status_conflict")
        expect_error({"graduation_status": "graduated",
                      "actual_graduation_date": "2026-02-30"}, "invalid_date")
        expect_error({"graduation_status": "graduated",
                      "actual_graduation_date": ""}, "empty_date")
        expect_error({"graduation_status": "graduated",
                      "actual_graduation_date": "2026-07-31T00:00:00+08:00"},
                     "invalid_date_format")

        cases = {
            "2026届": [2026], "26届": [2026], "2026/2027届": [2026, 2027],
            "26/27届": [2026, 2027], "2026、2027届": [2026, 2027],
            "2026-2027届": [2026, 2027], "2026 至 2028 届": [2026, 2027, 2028],
            "2026年及以后毕业": [2026],
            "2026年1月至2027年12月毕业": [2026, 2027],
        }
        for text, years in cases.items():
            result = graduate_eligibility.classify({"requirements": text})
            assert result["eligible_graduation_years"] == years, (text, result)
        window = graduate_eligibility.classify({
            "requirements": "2026年1月至2027年12月毕业"})
        assert window["accepted_graduation_date_from"] == "2026-01-01"
        assert window["accepted_graduation_date_to"] == "2027-12-31"
        assert graduate_eligibility.classify({"requirements": "毕业五年内"})["audience_type"] == "PREVIOUS_GRADUATE_ONLY"
        assert graduate_eligibility.classify({"requirements": "不限届别"})["audience_type"] == "FRESH_AND_PREVIOUS"
        assert graduate_eligibility.classify({
            "requirements": "公司成立于2026年，月薪2027元，编号2028"})[
                "eligible_graduation_years"] == []
        print("profile graduation tests: PASS")
        return 0
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
