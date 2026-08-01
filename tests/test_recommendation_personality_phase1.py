#!/usr/bin/env python3
"""Focused regression for phase-one recommendation personality preferences."""
import os
import shutil
import sys
import tempfile


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="jrb-recommendation-personality-")
DB_PATH = os.path.join(TMP, "recommendation_personality_test.db")
os.environ.update({
    "DATABASE_BACKEND": "sqlite",
    "DATABASE_URL": "",
    "JOBRADAR_DATA_DIR": TMP,
    "SQLITE_DATABASE_PATH": DB_PATH,
    "SESSION_SECRET": "x" * 24,
    "SIGN_SECRET": "y" * 24,
    "CSRF_SECRET": "z" * 24,
    "SYNC_SECRET": "s" * 24,
})
sys.path.insert(0, os.path.join(ROOT, "app"))

import scoring
import store


DIMENSIONS = {"careerSuitability", "userIntent", "feasibility", "jobMatch", "confidence"}


def check(value, message):
    if not value:
        raise AssertionError(message)
    print("[OK]", message)


def profile(**changes):
    result = {
        "grad_year": 2027,
        "graduation_status": "CURRENT_STUDENT",
        "degree": "硕士",
        "school_ug": "测试大学",
        "major_ug": "计算机科学与技术",
        "school_grad": "测试农业大学",
        "major_grad": "农业工程与信息技术",
        "experiences": ["JobRadar 项目", "水稻智慧种植智能体项目"],
        "languages": {"英语": "较弱"},
        "intent_positions": ["AI产品经理"],
        "intent_industries": [],
        "intent_cities": [],
        "excluded_positions": [],
        "career_direction": "",
        "accept_sales": False,
        "accept_travel": True,
        "accept_onsite": True,
        "accept_shift": False,
        "communication_preference": None,
        "work_style_preference": None,
        "value_priorities": None,
        "risk_appetite": None,
    }
    result.update(changes)
    return result


def job(job_id, position, requirements="岗位职责和任职要求完整", **changes):
    result = {
        "job_id": job_id,
        "company": "测试公司",
        "position": position,
        "industry": "人工智能",
        "location": "上海",
        "batch": "秋招",
        "jiebie_years": "2027",
        "requirements": requirements,
        "deadline_status": "OPEN",
        "apply_url": "https://example.com/" + job_id,
        "record_kind": "atomic",
    }
    result.update(changes)
    return result


def expect_invalid(payload, code):
    try:
        store.normalize_profile_preferences(payload)
    except store.ProfileValidationError as exc:
        check(exc.code == code, f"非法画像偏好返回 {code}")
        return
    raise AssertionError(f"expected {code}: {payload!r}")


def main():
    try:
        store.init_db()
        normalized = store.normalize_profile_preferences({
            "communication_preference": "高频沟通",
            "work_style_preference": "混合",
            "value_priorities": ["成长", "收入", "自由", "稳定"],
            "risk_appetite": "平衡",
        })
        check(normalized["communication_preference"] == "高频沟通"
              and normalized["work_style_preference"] == "混合"
              and normalized["risk_appetite"] == "平衡",
              "四类结构化偏好接受合法人工选择")
        expect_invalid({"communication_preference": "随缘"}, "invalid_profile_preference")
        expect_invalid({"work_style_preference": "单打独斗"}, "invalid_profile_preference")
        expect_invalid({"risk_appetite": "平衡偏进取"}, "invalid_profile_preference")
        expect_invalid({"value_priorities": ["成长", "成长", "自由", "稳定"]},
                       "invalid_value_priorities")
        expect_invalid({"value_priorities": ["成长", "收入", "自由"]},
                       "invalid_value_priorities")

        product = job("product", "AI产品经理", "跨部门协作、客户沟通、产品规划和 AI 项目经验")
        people_fit = scoring.score_vip_target(product, profile(
            communication_preference="高频沟通", work_style_preference="跨部门协调"))
        independent = scoring.score_vip_target(product, profile(
            communication_preference="偏独立", work_style_preference="独立推进"))
        check(people_fit is not None and independent is not None
              and people_fit["career_score"] > independent["career_score"],
              "沟通和工作方式只改变职业适合度与排序，不硬过滤岗位")
        unrelated = scoring.score_vip_target(
            job("legal", "法务专员", "合同审核、诉讼与法律研究"),
            profile(), recommendation_mode="AI_DISCOVERY")
        check(unrelated is None, "缺少方向和能力证据的宽泛职业不会进入探索召回")

        income_first = scoring._value_alignment(
            job("income", "薪酬分析师", salary_text="月薪 30k"),
            profile(value_priorities=["收入", "成长", "自由", "稳定"]))[0]
        income_last = scoring._value_alignment(
            job("income-2", "薪酬分析师", salary_text="月薪 30k"),
            profile(value_priorities=["稳定", "自由", "成长", "收入"]))[0]
        check(income_first > income_last, "价值优先级动态调整收入、成长、自由、稳定权重")

        algorithm = scoring.score_vip_target(
            job("algorithm", "算法研究员", "机器学习、深度学习、数学和科研能力"),
            profile(), recommendation_mode="AI_DISCOVERY")
        quant = scoring.score_vip_target(
            job("quant", "量化研究员", "数学、统计、Python、因子研究和交易模型"),
            profile(), recommendation_mode="AI_DISCOVERY")
        wealth = scoring.score_vip_target(
            job("wealth", "财富顾问", "高频客户沟通、销售目标和高压业绩要求"),
            profile(), recommendation_mode="AI_DISCOVERY",
            confirmed_preferences={})
        low_evidence = (algorithm, quant, wealth)
        check(all(item and item["evidence_gate"] == "insufficient"
                  and item["overall_score"] <= 59
                  and item["rec_level"] == "信息不足但可能适合"
                  for item in low_evidence),
              "算法研究、量化与财富顾问在证据不足时统一降级并限制得分")

        algorithm_supported = scoring.score_vip_target(
            job("algorithm-supported", "算法研究员", "机器学习、深度学习、数学和科研能力"),
            profile(experiences=["机器学习算法研究、模型训练和科研论文"]),
            recommendation_mode="AI_DISCOVERY")
        quant_supported = scoring.score_vip_target(
            job("quant-supported", "量化研究员", "数学、统计、Python、因子研究和交易模型"),
            profile(major_grad="应用数学", experiences=["Python 时间序列与量化因子研究"]),
            recommendation_mode="AI_DISCOVERY")
        wealth_supported = scoring.score_vip_target(
            job("wealth-supported", "财富顾问", "高频客户沟通、销售目标和高压业绩要求"),
            profile(communication_preference="高频沟通", accept_sales=True),
            recommendation_mode="AI_DISCOVERY",
            confirmed_preferences={"avoid_overtime": False})
        check(all(item["evidence_gate"] == "supported" for item in (
            algorithm_supported, quant_supported, wealth_supported)),
            "专项证据完整后允许算法研究、量化与财富顾问进入正常排序")

        overseas = scoring.score_vip_target(
            job("overseas", "海外解决方案顾问", "国际客户、英语沟通和海外出差"),
            profile(), recommendation_mode="AI_DISCOVERY")
        check(overseas is not None
              and "英语当前较弱" in overseas["decision_dimensions"]["feasibility"]["explanation"],
              "英语较弱只进入现实可行性提升项，不淘汰海外岗位")
        overseas_legacy_languages = scoring.score_vip_target(
            job("overseas-legacy", "海外解决方案顾问", "国际客户、英语沟通和海外出差"),
            profile(languages=["英语：较弱"]), recommendation_mode="AI_DISCOVERY")
        check(overseas_legacy_languages is not None
              and "英语当前较弱" in overseas_legacy_languages[
                  "decision_dimensions"]["feasibility"]["explanation"],
              "历史列表型语言画像与当前字典型画像使用同一只读评分语义")

        exploratory_job = job("developer", "软件开发工程师", "Python、系统设计与团队协作")
        conservative = scoring.score_vip_target(
            exploratory_job, profile(risk_appetite="保守"), recommendation_mode="HYBRID")
        aggressive = scoring.score_vip_target(
            exploratory_job, profile(risk_appetite="进取"), recommendation_mode="HYBRID")
        check(conservative["decision_dimensions"]["feasibility"]["score"]
              < aggressive["decision_dimensions"]["feasibility"]["score"]
              and conservative["exploration_scope"] == "谨慎探索"
              and aggressive["exploration_scope"] == "证据充分时扩展",
              "风险偏好调整探索范围和现实可行性解释")

        for mode in ("AI_DISCOVERY", "HYBRID", "USER_INTENT"):
            match = scoring.score_vip_target(product, profile(), recommendation_mode=mode)
            check(match is not None and match["recommendation_mode"] == mode
                  and set(match["decision_dimensions"]) == DIMENSIONS
                  and all(item.get("explanation") for item in match["decision_dimensions"].values()),
                  f"{mode} 保持可用并正式输出五维评分与解释")

        print("recommendation personality phase-one tests: PASS")
        return 0
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
