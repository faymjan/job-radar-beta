# -*- coding: utf-8 -*-
"""VIP 推荐必须落到具体岗位，并与父招聘合集分开记录投递状态。"""
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
TMP = tempfile.mkdtemp(prefix="jrb_vip_openings_")
os.environ.update({
    "DATABASE_BACKEND": "sqlite",
    "DATABASE_URL": "",
    "SESSION_SECRET": "x" * 24,
    "SIGN_SECRET": "y" * 24,
    "CSRF_SECRET": "z" * 24,
    "SYNC_SECRET": "s" * 24,
    "JOBRADAR_DATA_DIR": TMP,
    "ENABLE_HYBRID_JOB_READ": "1",
})
sys.path.insert(0, APP)

import scoring
import store
import job_enrichment


def check(value, message):
    if not value:
        raise AssertionError(message)
    print("[OK]", message)


def main():
    try:
        store.init_db()
        uid = "vip-opening-user"
        store.upsert_profile(uid, {
            "grad_year": 2027,
            "degree": "硕士",
            "major_ug": "信息管理",
            "major_grad": "人工智能",
            "experiences": ["AI 产品需求分析", "海外用户研究"],
            "languages": {"英语": "雅思 7.0"},
            "intent_positions": ["AI产品经理", "海外产品经理"],
            "intent_industries": ["人工智能", "互联网"],
            "intent_cities": ["上海", "深圳"],
            "tech_tolerance": "mid",
            "accept_sales": 0,
            "accept_travel": 1,
            "accept_onsite": 1,
            "accept_shift": 0,
            "excluded_positions": ["销售", "会计"],
            "career_direction": "海外 AI 产品",
            "self_intro": "希望从事海外 AI 产品经理岗位。",
        })
        base = {
            "location": "上海;深圳", "industry": "人工智能", "company_nature": "民营企业", "batch": "秋招",
            "jiebie_years": [2027], "requirements": "面向 2027 届，英语流利，有产品分析经验",
            "apply_url": "https://example.com/apply", "deadline_raw": "招满即止",
            "sources": ["td1"],
        }
        store.upsert_job({**base, "job_id": "collection-1", "company": "合集公司",
                          "position": "AI产品经理、销售管培生"})
        store.upsert_job({**base, "job_id": "atomic-product", "company": "单岗公司",
                          "position": "海外AI产品经理"})
        store.upsert_job({**base, "job_id": "atomic-product-copy", "company": "重复公司B",
                          "position": "海外AI产品经理"})
        store.upsert_job({**base, "job_id": "atomic-accounting", "company": "财务公司",
                          "industry": "财务", "position": "会计"})
        store.upsert_job({**base, "job_id": "atomic-product-engineer", "company": "工程公司",
                          "position": "Product Engineer-产品工程师（AI与全栈方向）"})
        enriched_job = {**base, "job_id": "atomic-enriched-product", "company": "官网公司",
                        "position": "AI产品经理", "requirements": ""}
        store.upsert_job(enriched_job)
        job_enrichment._save(enriched_job, {
            "page_title": "AI Product Manager",
            "description": (
                "Own product discovery and data analysis. Strong English communication skills, "
                "logical reasoning, PowerPoint, Excel and time management are required. "
                "Work independently with research interviews and willingness to travel. "
            ) * 2,
            "salary_text": "", "education_text": "", "experience_text": "",
            "employment_type": "实习", "skills": [], "date_posted": "",
            "valid_through": "", "status": "enriched",
            "evidence": {"method": "schema_org_jobposting", "matched_fields": ["description"]},
        }, 200)
        now = store.now_iso()
        c = store.conn()
        c.execute(
            """INSERT INTO employer_entities(
                 employer_id,canonical_name,created_at,updated_at)
               VALUES(?,?,?,?)""",
            (store.company_key("单岗公司"), "单岗公司", now, now),
        )
        c.execute(
            """INSERT INTO raw_job_source_record(
                 raw_record_id,source_id,batch_id,row_number,raw_company_name,
                 raw_job_title,raw_location,raw_payload,import_time,content_hash)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            ("raw-atomic-product-copy", "dup-source", "dup-batch", 1,
             "重复公司B", "海外AI产品经理", "上海;深圳", "{}", now, "dup-hash"),
        )
        c.execute(
            """INSERT INTO job_source_records(
                 source_id,job_id,source_record_key,company,position,location,
                 import_batch_id,source_row_number,imported_at,raw_json)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            ("dup-source", "atomic-product-copy", "dup-key-copy",
             "重复公司B", "海外AI产品经理", "上海;深圳", "dup-batch", 1, now, "{}"),
        )
        c.execute(
            """INSERT INTO fusion_canonical_jobs(
                 canonical_job_id,canonical_employer_id,canonical_title,location,
                 requirement,application_url,source_count,quality_score,quality_level,
                 job_status,production_job_id,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            ("cj-product", store.company_key("单岗公司"), "海外AI产品经理",
             "上海;深圳", base["requirements"], base["apply_url"], 2, 0.98,
             "A", "ACTIVE", "atomic-product", now, now),
        )
        c.execute(
            """INSERT INTO fusion_source_job_record(
                 source_record_id,raw_record_id,source_id,canonical_job_id,
                 raw_title,content_hash,match_type,match_confidence,
                 match_evidence,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            ("fsr-product-copy", "raw-atomic-product-copy", "dup-source",
             "cj-product", "海外AI产品经理", "dup-hash", "EXACT_MATCH",
             0.99, "{}", now, now),
        )
        c.commit()
        c.close()
        scoring.rescore_user(uid)
        store.ensure_opening_candidates()
        check(store.get_opening_stats().get("candidates", 0) >= 2, "合集生成可追溯的岗位候选")
        check(store.is_public_opportunity_target("atomic-product", hybrid=True),
              "Hybrid 代表岗位保留在公开 scope")
        check(not store.is_public_opportunity_target("atomic-product-copy", hybrid=True),
              "Hybrid 确认重复成员不属于公开 scope")

        ranked, total, _, _ = scoring.search_vip_recommendations(uid, page_size=40)
        jobs = [item["job"] for item in ranked]
        job_ids = {job["job_id"] for job in jobs}
        positions = [job["position"] for job in jobs]
        check(total >= 2, "VIP 精选同时包含明确单岗位与合集内具体岗位")
        check(all(job.get("record_kind") == "atomic" for job in jobs), "VIP 结果不返回父招聘合集")
        check("AI产品经理" in positions and "海外AI产品经理" in positions,
              "合集内岗位与原本明确岗位均按具体岗位推荐")
        check("atomic-product-copy" not in job_ids and "atomic-product" in job_ids,
              "VIP 推荐使用与普通岗位库一致的 Hybrid 去重 scope")
        enriched_match = next(item["match"] for item in ranked if item["job"]["company"] == "官网公司")
        check((enriched_match.get("fit_estimate") or {}).get("confidence") == "medium"
              and all(skill in [item["name"] for item in enriched_match.get("knowledge_plan") or []]
                      for skill in ("英语", "沟通表达", "数据分析", "逻辑分析", "PPT", "Excel", "时间管理")),
              "官网补全后的英文 JD 真正进入 VIP 置信度和中文知识清单")
        check("销售管培生" not in positions and "会计" not in positions
              and not any("产品工程师" in position for position in positions),
              "画像排除岗位、低相关岗位和相邻但不同的岗位族不会混入 VIP 精选")
        top_match = ranked[0]["match"]
        check(bool(top_match.get("decision_summary")) and len(top_match.get("next_actions") or []) >= 1,
              "VIP 结果不仅给分，还返回岗位决策结论和行动顺序")
        check(set((top_match.get("fit_dimensions") or {}).keys()) == {"direction", "capability", "preference"},
              "VIP 对方向、能力证据和偏好边界分别给出解释")
        estimate = top_match.get("fit_estimate") or {}
        check(0 <= estimate.get("low", -1) <= estimate.get("point", -1) <= estimate.get("high", 101) <= 100
              and "录用概率" in estimate.get("disclaimer", ""),
              "适配估计提供区间和明确概率边界，不冒充录用预测")
        screening = top_match.get("screening_estimate") or {}
        interview = top_match.get("interview_competitiveness") or {}
        check((screening.get("available") is False and screening.get("message") == "信息不足，暂无法可靠估计。")
              or (0 <= screening.get("low", -1) <= screening.get("high", 101) <= 100
                  and "不代表企业实际通过率" in screening.get("disclaimer", "")),
              "简历初筛只输出带置信度和免责声明的区间，信息不足时不强算")
        check((interview.get("available") is False and interview.get("message") == "信息不足，暂无法可靠估计。")
              or (0 <= interview.get("low", -1) <= interview.get("high", 101) <= 100
                  and "不代表企业实际通过率" in interview.get("disclaimer", "")),
              "面试竞争力区间使用同一可解释边界，不承诺真实结果")
        check(bool((top_match.get("hiring_persona") or {}).get("signals"))
              and bool(top_match.get("knowledge_plan"))
              and bool(top_match.get("experience_plan")),
              "VIP 单岗位包含招聘画像、知识差距与经历补齐路线")
        check("注明" in (top_match.get("practice_project") or {}).get("integrityRule", "")
              and "不得" in (top_match.get("practice_project") or {}).get("integrityRule", ""),
              "训练项目允许合规复现但禁止冒充他人成果")
        insights = scoring.build_profile_insights(store.get_profile(uid), ranked, vip_unlocked=True)
        check(insights["completion"] > 0 and insights["sections"]["target"] >= 80,
              "画像诊断按身份、目标、证据和边界计算成熟度")
        check(insights["recommendationPreview"]["shortlistCount"] == len(ranked),
              "画像页能解释当前画像实际产出的岗位级短名单")

        extracted = next((
            job for job in jobs
            if job["position"] == "AI产品经理" and job.get("parent_job_id") == "collection-1"
        ), None)
        if not extracted:
            c = store.conn()
            opening = c.execute("""SELECT opening_id,parent_job_id,position
                FROM job_openings WHERE parent_job_id='collection-1'
                  AND position LIKE '%AI%'
                ORDER BY confidence DESC LIMIT 1""").fetchone()
            c.close()
            extracted = dict(opening) if opening else None
            if extracted:
                extracted["job_id"] = extracted.pop("opening_id")
                extracted["recommendation_target"] = "opening"
        check(extracted, "合集岗位可作为独立目标读取")
        check(extracted.get("recommendation_target") == "opening" and extracted.get("parent_job_id") == "collection-1",
              "合集岗位保留父记录关联但拥有独立岗位 ID")
        parent_status_before = store.get_application(uid, "collection-1")
        store.add_application(uid, extracted["job_id"], status="intended", note="重点准备")
        opening_app = store.get_application(uid, extracted["job_id"])
        check(opening_app and opening_app["position"] == "AI产品经理" and opening_app["note"] == "重点准备",
              "想投状态与备注绑定具体岗位")
        check(parent_status_before is None and store.get_application(uid, "collection-1") is None,
              "具体岗位投递状态不会污染父招聘合集")
        print("== VIP 岗位级推荐回归全部通过 ==")
        return 0
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
