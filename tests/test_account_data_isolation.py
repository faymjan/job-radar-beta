# -*- coding: utf-8 -*-
"""Account-owned data remains isolated between two users."""
import base64
import os
import shutil
import sys
import tempfile


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
TEMP_DIR = tempfile.mkdtemp(prefix="jrb-account-isolation-")
os.environ.update({
    "DATABASE_BACKEND": "sqlite",
    "DATABASE_URL": "",
    "JOBRADAR_DATA_DIR": TEMP_DIR,
    "SESSION_SECRET": "account-isolation-session",
    "SIGN_SECRET": "account-isolation-sign",
    "CSRF_SECRET": "account-isolation-csrf",
    "SYNC_SECRET": "account-isolation-sync",
})
sys.path.insert(0, APP)

import auth
import store


def main():
    try:
        store.init_db()
        password_hash, password_salt = auth.hash_password("IsolationPass!1")
        user_a = store.create_user(
            "a@isolation.test", "Account A", password_hash, password_salt,
            membership_tier="vip")
        user_b = store.create_user(
            "b@isolation.test", "Account B", password_hash, password_salt,
            membership_tier="vip")

        store.upsert_profile(user_a, {
            "degree": "硕士",
            "intent_positions": ["产品经理"],
            "self_intro": "A-only profile",
        })
        store.upsert_job({
            "job_id": "isolation-job",
            "company": "隔离测试公司",
            "position": "产品经理",
            "location": "上海",
            "industry": "软件",
            "batch": "秋招",
            "jiebie_years": [2027],
            "requirements": "产品设计和数据分析",
            "apply_url": "https://example.test/apply",
            "deadline_raw": "招满即止",
            "sources": ["test"],
        })
        store.upsert_match(user_a, "isolation-job", {
            "eligible": 1,
            "eligibility": "eligible",
            "eligibility_basis": "test",
            "overall_score": 88,
            "career_score": 88,
            "bg_score": 88,
            "pref_score": 88,
            "capability_fit": "strong",
            "capability_evidence": {"owner": "A"},
            "preference_fit": "strong",
            "preference_evidence": {"owner": "A"},
            "action_suggestion": "A-only recommendation",
            "info_confidence": "high",
            "rec_level": "A",
            "reasons": ["A-only reason"],
            "gaps": [],
            "scored_at": store.now_iso(),
        }, 1, 1, 1)
        store.add_application(
            user_a, "isolation-job", status="intended", note="A-only saved job")
        store.set_company_watch(
            user_a, "isolation-company", "隔离测试公司", enabled=True,
            email_enabled=True)
        store.save_notification_preferences(
            user_a, True, "weekly", 91, "21:30", "07:30", False)
        store.save_recommendation_preferences(
            user_a, "A-only preference", {"location": "上海"})
        store.add_recommendation_message(
            user_a, "user", "A-only chat", {"location": "上海"})
        resume_text = base64.b64encode(b"A-only resume").decode("ascii")
        resume_status, resume = store.create_resume(
            user_a, "A Resume", "resume.txt", resume_text)
        assert resume_status == "ok" and resume

        assert store.get_profile(user_a)["self_intro"] == "A-only profile"
        assert store.get_profile(user_b) is None
        assert store.get_user_match(user_a, "isolation-job") is not None
        assert store.get_user_match(user_b, "isolation-job") is None
        assert store.get_application(user_a, "isolation-job")["note"] == "A-only saved job"
        assert store.get_application(user_b, "isolation-job") is None
        assert store.get_notification_preferences(user_a)["frequency"] == "weekly"
        assert store.get_notification_preferences(user_b)["frequency"] == "daily"
        assert store.get_recommendation_preferences(user_a)["preferenceText"] == "A-only preference"
        assert store.get_recommendation_preferences(user_b)["preferenceText"] == ""
        assert [item["content"] for item in store.list_recommendation_messages(user_a)] == ["A-only chat"]
        assert store.list_recommendation_messages(user_b) == []
        assert len(store.list_resumes(user_a)) == 1
        assert store.list_resumes(user_b) == []
        assert store.get_resume(user_b, resume["resume_id"], include_text=True) is None

        export_a = store.export_user_data(user_a)
        export_b = store.export_user_data(user_b)
        assert len(export_a["companyWatches"]) == 1
        assert export_b["companyWatches"] == []
        for key in (
            "applications", "resumes", "recommendationPreferences",
            "recommendationMessages", "notificationPreferences",
        ):
            assert export_a[key], key
            assert export_b[key] == [], key

        print("account A/B data isolation tests: PASS")
        return 0
    finally:
        shutil.rmtree(TEMP_DIR, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
