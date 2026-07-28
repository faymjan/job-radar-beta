#!/usr/bin/env python3
"""Resume extraction remains grounded, confirmable and user isolated."""

import base64
import os
import shutil
import sys
import tempfile


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="jobradar-resume-profile-")
os.environ.update({
    "DATABASE_BACKEND": "sqlite", "DATABASE_URL": "",
    "JOBRADAR_DATA_DIR": TMP,
    "SESSION_SECRET": "resume-profile-session",
    "SIGN_SECRET": "resume-profile-sign",
    "CSRF_SECRET": "resume-profile-csrf",
    "SYNC_SECRET": "resume-profile-sync",
})
sys.path.insert(0, os.path.join(ROOT, "app"))

import auth
import store


def main():
    try:
        store.init_db()
        password_hash, salt = auth.hash_password("ResumeProfile2026!")
        uid = store.create_user("resume-profile@example.test", "Resume", password_hash, salt,
                                membership_tier="vip")
        other = store.create_user("resume-other@example.test", "Other", password_hash, salt,
                                  membership_tier="vip")
        store.upsert_profile(uid, {"degree": "本科", "intent_positions": ["产品经理"]})
        text = """张三
某某大学 硕士 专业：信息管理
预计于2027-12-15毕业
求职意向：AI产品经理、数据分析师
意向城市：上海、杭州
实习经历：主导用户研究与需求分析，推动 2 个项目上线。
项目经历：使用 Python、SQL 搭建数据分析看板，转化率提升 18%。
语言与证书：雅思 6.5，CET-6。"""
        encoded = base64.b64encode(text.encode("utf-8")).decode("ascii")
        status, resume = store.create_resume(uid, "主简历", "resume.txt", encoded)
        assert status == "ok"
        status, proposal = store.extract_resume_profile_proposal(uid, resume["resume_id"])
        assert status == "ok" and proposal["analysisMode"] == "grounded_resume_extraction"
        by_field = {item["field"]: item for item in proposal["items"]}
        assert by_field["expected_graduation_date"]["value"] == "2027-12-15"
        assert by_field["degree"]["conflictsWithExisting"] is True
        assert by_field["degree"]["defaultSelected"] is False
        assert "Python" in by_field["skills"]["value"]
        assert by_field["skills"]["writeField"] is None
        assert all(item["source"] == "resume_extracted" and item["evidence"]
                   for item in proposal["items"])
        assert store.get_profile_draft(proposal["draftId"], other) == "FORBIDDEN"

        confirmed = {
            "graduation_status": "studying",
            "expected_graduation_date": "2027-12-15",
            "intent_cities": ["上海", "杭州"],
        }
        result, _ = store.confirm_profile_draft(proposal["draftId"], uid, confirmed)
        profile = store.get_profile(uid)
        assert result == "ok" and profile["graduation_cohort_year"] == 2027
        assert profile["degree"] == "本科"
        assert profile["intent_cities"] == ["上海", "杭州"]
        assert store.get_profile_draft(proposal["draftId"], other) == "FORBIDDEN"
        print("resume profile extraction tests: PASS")
        return 0
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
