#!/usr/bin/env python3
"""Regression coverage for minimum recommendation readiness and discovery modes."""
import os
import shutil
import sys
import tempfile


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="jrb-recommendation-discovery-")
DB_PATH = os.path.join(TMP, "recommendation_discovery_test.db")
os.environ.update({
    "DATABASE_BACKEND": "sqlite", "DATABASE_URL": "", "JOBRADAR_DATA_DIR": TMP,
    "SQLITE_DATABASE_PATH": DB_PATH,
    "SESSION_SECRET": "x" * 24, "SIGN_SECRET": "y" * 24,
    "CSRF_SECRET": "z" * 24, "SYNC_SECRET": "s" * 24,
})
sys.path.insert(0, os.path.join(ROOT, "app"))

import scoring
import store
import auth


def check(value, message):
    if not value:
        raise AssertionError(message)
    print("[OK]", message)


def job(job_id, position, industry="人工智能"):
    return {
        "job_id": job_id, "company": "测试公司" + job_id, "position": position,
        "industry": industry, "location": "上海", "batch": "秋招", "jiebie_years": [2027],
        "requirements": "人工智能、项目沟通和英语能力可优先考虑", "apply_url": "https://example.com/" + job_id,
        "deadline_raw": "招满即止", "sources": ["test"],
    }


def main():
    try:
        store.init_db()
        password_hash, salt = auth.hash_password("Discovery2026!")
        uid = store.create_user("discovery@example.test", "探索测试", password_hash, salt,
                                membership_tier="vip")
        store.upsert_profile(uid, {
            "school_ug": "测试大学", "major_ug": "人工智能", "degree": "本科", "grad_year": 2027,
            "experiences": [], "languages": {}, "intent_positions": [], "excluded_positions": ["销售"],
        })
        for item in (
            job("product", "AI产品经理"), job("solution", "AI售前工程师"),
            job("consulting", "数字化咨询顾问"), job("overseas", "海外解决方案顾问"),
            job("agritech", "农业科技算法工程师", "农业科技"), job("sales", "销售顾问"),
        ):
            store.upsert_job(item)
        scoring.rescore_user(uid)

        profile = store.get_profile(uid)
        insights = scoring.build_profile_insights(profile)
        check(insights["completion"] < 100 and insights["recommendationReadiness"] == 100,
              "资料丰富度独立于完整推荐准备度")
        no_date_profile = {"school_ug": "测试大学", "major_ug": "人工智能", "degree": "本科"}
        check(scoring.build_profile_insights(no_date_profile)["recommendationReadiness"] == 80,
              "学校、专业和学历具备但缺届别时准备度为 80%")

        ranked, total, _, _ = scoring.search_vip_recommendations(uid, page_size=40)
        check(total >= 4 and all(item["match"]["exploration_candidate"] for item in ranked),
              "目标岗位为空时仍返回探索性推荐")
        check(any(item["match"]["recommendation_group"] == "worth_trying" for item in ranked),
              "探索方向在教育基线完整时仍可进入值得尝试层级")
        check(all(item["job"]["position"] != "销售顾问" for item in ranked),
              "只有用户明确排除的岗位被过滤")
        labels = {item["match"]["career_direction"] for item in ranked}
        check(len(labels) >= 3 and ranked[0]["match"]["career_direction"] != ranked[1]["match"]["career_direction"],
              "真实岗位按多个探索方向交替排序")
        check(all(set(item["match"]["decision_dimensions"]) == {
            "careerSuitability", "userIntent", "feasibility", "jobMatch", "confidence"}
            for item in ranked), "每个岗位输出五个可解释维度")
        directions = scoring.build_career_exploration(profile, ranked)
        check(3 <= len(directions) <= 6
              and [item["priority"] for item in directions] == list(range(1, len(directions) + 1)),
              "职业探索方向限制为 3—6 个并输出明确优先级")
        check(store.get_profile(uid)["intent_positions"] == [], "探索方向没有写入正式意向岗位")

        no_date_uid = store.create_user("no-date@example.test", "缺日期测试", password_hash, salt,
                                        membership_tier="vip")
        store.upsert_profile(no_date_uid, no_date_profile)
        scoring.rescore_user(no_date_uid)
        no_date_rows, no_date_total, _, _ = scoring.search_vip_recommendations(no_date_uid, page_size=40)
        check(no_date_total >= 4 and all(item["match"]["eligibility"] == "needs_verification" for item in no_date_rows),
              "缺毕业日期只标记待核验，不阻塞推荐")

        education_only_uid = store.create_user("education-only@example.test", "教育测试", password_hash, salt,
                                               membership_tier="vip")
        store.upsert_profile(education_only_uid, {"school_ug": "测试大学", "major_ug": "人工智能"})
        only_school_major = scoring.build_profile_insights(store.get_profile(education_only_uid))
        check(only_school_major["completion"] < 100 and only_school_major["recommendationReadiness"] == 50
              and only_school_major["readiness"] == "exploring", "仅学校和专业仍开启低置信探索")
        scoring.rescore_user(education_only_uid)
        exploratory, exploratory_total, _, _ = scoring.search_vip_recommendations(education_only_uid, page_size=40)
        check(exploratory_total >= 4 and all(item["match"]["info_confidence"] in ("中", "低", "低（仅初步匹配）")
              for item in exploratory), "缺毕业日期、经历和语言均作为未知而非零分过滤")
        print("recommendation discovery tests: PASS")
        return 0
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
