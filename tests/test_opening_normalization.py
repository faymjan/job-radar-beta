# -*- coding: utf-8 -*-
"""招聘信息→独立岗位候选回归。"""
import os
import json
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
TMP = tempfile.mkdtemp(prefix="jrb_openings_")
os.environ.update({
    "DATABASE_BACKEND": "sqlite",
    "DATABASE_URL": "",
    "SESSION_SECRET": "x" * 24,
    "SIGN_SECRET": "y" * 24,
    "CSRF_SECRET": "z" * 24,
    "SYNC_SECRET": "s" * 24,
    "JOBRADAR_DATA_DIR": TMP,
})
sys.path.insert(0, APP)

import opening_normalization as normalizer
import opening_ai
import store


def check(value, message):
    if not value:
        raise AssertionError(message)
    print("[OK]", message)


def main():
    try:
        check(normalizer.EXTRACTION_VERSION == "opening-split-v10",
              "英文岗位确定性规则使用独立版本指纹")
        check(len(normalizer.split_position_candidates("产品经理、算法工程师", "collection")) == 2,
              "明确分隔的两个职位拆为两个候选")
        check(normalizer.split_position_candidates("AI 产品经理", "collection") == [],
              "边界不清晰的文本不冒险拆分")
        check(len(normalizer.split_position_candidates(
            "初级飞行理论教员 初级模拟机维修工程师 初级通用业务教员", "collection")) == 3,
              "丢失标点的多个教员岗位可按完整职位后缀拆分")
        check(len(normalizer.split_position_candidates(
            "客服管理 工程管理 培训管理 法律事务 数据运维", "collection")) == 5,
              "管理、事务和运维类岗位不再被并成一个框")
        repaired = normalizer.split_position_candidates(
            "模拟电路设计工程师 数字电路设计 工程师 IC验证工程师 Linux运维工程师 研发采购专员", "collection")
        check([item["position"] for item in repaired] == [
            "模拟电路设计工程师", "数字电路设计 工程师", "IC验证工程师", "Linux运维工程师", "研发采购专员"],
              "历史表格把职位后缀拆成独立单元时仍可逐岗复原")
        check(len(normalizer.split_position_candidates("产品经理、算法工程师", "unresolved")) == 2,
              "待整理记录中有明确边界的岗位也不遗漏")

        explicit_titles = {
            "Data Analyst (Shanghai) / Product Manager (Beijing)": [
                "Data Analyst (Shanghai)", "Product Manager (Beijing)"],
            "Sales Associate; Finance Analyst\nRisk Consultant": [
                "Sales Associate", "Finance Analyst", "Risk Consultant"],
            "Data Analyst, Product Manager": ["Data Analyst", "Product Manager"],
            "产品经理 / Data Analyst": ["产品经理", "Data Analyst"],
            "Apprentice / Trainee, Early Careers": ["Apprentice", "Trainee, Early Careers"],
        }
        for raw, expected in explicit_titles.items():
            candidates = normalizer.split_position_candidates(raw, "collection")
            check([item["position"] for item in candidates] == expected,
                  f"英文/中英混合明确边界按原文拆分: {raw}")
            check(all(
                raw[item["evidence"]["start"]:item["evidence"]["end"]]
                == item["evidence"]["quote"]
                for item in candidates
            ), f"每个英文拆分候选的 quote/start/end 精确回指原文: {raw}")

        english_single_titles = [
            "Business Development Coordinator",
            "Associate Project Manager",
            "Business Development Executive, Priority",
            "Consultant, Global Total Rewards Administration",
            "2026 Campus, Client Service Associate",
            "(Assistant) Regional Sales Operation Manager - East",
            "Management Associate Programme – 2026 intake, China",
            "Marketing & Sales Operations Representative",
            "Service Associate（客户服务助理 / 客户管理顾问）",
        ]
        for raw in english_single_titles:
            check(normalizer.is_single_position(raw), f"单一英文岗位可确定性识别: {raw}")
            candidates = normalizer.split_position_candidates(raw, "collection")
            check(len(candidates) == 1 and candidates[0]["position"] == raw.strip(",，、;；"),
                  f"部门/地域/括号方向不被误拆: {raw}")
            evidence = candidates[0]["evidence"]
            check(raw[evidence["start"]:evidence["end"]] == evidence["quote"],
                  f"单一英文岗位证据坐标回指原文: {raw}")

        for raw in (
            "2026年中国校招人才库 - CDA/SP/PSA",
            "Graduate Roles (Data Analyst / Product Manager)",
            "Graduate Development Program 2026 (Quantity Surveying, Beijing)",
            "We are hiring a Data Analyst",
        ):
            check(normalizer.split_position_candidates(raw, "collection") == [],
                  f"合集标签、方向括号或自然语言不猜测岗位边界: {raw}")
        mixed_direction = normalizer.split_position_candidates("实习生，商业渠道", "unresolved")
        check(len(mixed_direction) == 1 and mixed_direction[0]["position"] == "实习生，商业渠道",
              "中文单岗位后的渠道方向保持一个 opening")
        check(store.classify_record_kind("学科主讲教师（数学/物理）、数学竞赛教练") == "collection",
              "教师与教练并列时必须拆分，不能被括号规则误当单岗")
        check(store.classify_record_kind("石家庄班课教师（数学、物理、化学）") == "atomic",
              "单一教师岗的学科范围保持为一个岗位")
        check(normalizer.is_single_position("产品经理（AI方向）"),
              "岗位名称可保留单一方向说明")
        check(not normalizer.is_single_position("27个专业技术岗（专任教师类）"),
              "带岗位数量的汇总标题不能冒充一个岗位")
        check(not normalizer.is_single_position("硬件软件市场供应等岗位"),
              "以等岗位概括多个职能的标题不能冒充一个岗位")
        check(not normalizer.is_single_position("研发 商务 运营 职能支持等方向；"),
              "空格分隔的业务方向集合不冒充单岗位")
        check(not normalizer.is_single_position("技术类 市场类 综合类岗位；"),
              "多个类别汇总标题不冒充单岗位")
        check(not normalizer.is_single_position("技术研发岗 职能管理岗；"),
              "空格分隔的多个岗标题不冒充单岗位")
        check(normalizer.is_explicit_multi_position_scope("技术研发岗 职能管理岗；"),
              "已公开多个岗位方向的历史记录进入待细分队列而不是被删除")
        check(not normalizer.is_explicit_multi_position_scope("未明确招聘岗位"),
              "真正未公开岗位不能混入待细分招聘信息")
        check(not normalizer.is_explicit_multi_position_scope("产品经理（AI方向）"),
              "直接单岗位不能重复计入待细分招聘信息")
        check(not normalizer.is_single_position("产品经理、算法工程师"),
              "两个并列岗位不得作为独立岗位展示")
        check(not normalizer.is_single_position("法务，审计，行政，人力资源管理"),
              "职能合集文字不得进入用户岗位库")
        check(not normalizer.is_single_position("量化研究/开发"),
              "斜线并列的两个职能不得作为单岗展示")
        ai_record = {"job_id": "rec_ai", "company": "AI公司", "position": "AI产品相关（产品经理/算法工程师）"}
        ai_content = json.dumps({"openings": [
            {"position": "产品经理", "evidence_quote": "产品经理", "confidence": 0.92},
            {"position": "算法工程师", "evidence_quote": "算法工程师", "confidence": 0.79},
            {"position": "虚构岗位", "evidence_quote": "不存在的原文", "confidence": 0.99},
        ]}, ensure_ascii=False)
        parsed, rejected = opening_ai.validate_ai_output(ai_content, ai_record)
        check(len(parsed) == 2 and rejected == 1 and max(x["confidence"] for x in parsed) <= 0.85,
              "AI输出只有原文可定位岗位进入候选，且置信度不能越过人工核验")
        invalid, invalid_rejected = opening_ai.validate_ai_output("不是 JSON", ai_record)
        check(invalid == [] and invalid_rejected == 1, "非法AI响应不写入候选")
        store.init_db()
        base = {"location": "上海", "industry": "互联网", "batch": "秋招",
                "jiebie_years": [2027], "requirements": "", "apply_url": "https://example.com/jobs",
                "deadline_at": "", "sources": ["td1"],
                "_source_document_key": "doc-a", "_source_sheet_key": "sheet-a",
                "_source_snapshot_id": "snapshot-a", "_source_row_number": 17,
                "_source_row_coordinate": "17"}
        store.upsert_job({**base, "job_id": "rec_atomic", "company": "A公司", "position": "产品经理"})
        store.upsert_job({**base, "job_id": "rec_collection", "company": "B公司", "position": "产品经理、算法工程师"})
        store.upsert_job({**base, "job_id": "rec_unknown", "company": "C公司", "position": "具体参见官网"})
        store.flag_web_clue_jobs()
        result = store.generate_opening_candidates()
        check(result["newCandidates"] == 3, "一条清晰信息+一条两岗位合集生成 3 个候选")
        stats = store.get_opening_stats()
        check(stats["candidates"] == 3 and stats["verified"] == 0,
              "生成后全部为候选，独立岗位计数仍为 0")
        items, total, _, _ = store.list_opening_candidates("candidate", "B公司", 1, 30)
        check(total == 2 and all(item["evidence"].get("source_text") for item in items),
              "合集候选保留完整原文证据")
        check(all(item["evidence"]["source_lineage"][0]["document_key"] == "doc-a"
                  and item["evidence"]["source_lineage"][0]["sheet_key"] == "sheet-a"
                  and str(item["evidence"]["source_lineage"][0]["row_coordinate"]) == "17"
                  for item in items),
              "拆分岗位证据可追踪到文档、Sheet 与原始行")
        opening_id = items[0]["opening_id"]
        status, _ = store.review_opening(opening_id, "admin-1", "verified")
        check(status == "ok" and len(store.get_verified_openings("rec_collection")) == 1,
              "只有管理员核验后才进入已核验独立岗位")
        again = store.generate_opening_candidates()
        check(again["preservedReviewed"] == 1 and store.get_opening_stats()["verified"] == 1,
              "重跑拆分器不覆盖已核验结果")
        c = store.conn()
        logs = c.execute("SELECT COUNT(*) FROM opening_review_logs WHERE opening_id=?", (opening_id,)).fetchone()[0]
        c.close()
        check(logs == 1, "审核动作写入独立审计日志")
        store.upsert_job({**base, **ai_record})
        store.upsert_job({**base, "job_id": "dup_1", "company": "同一 公司", "position": "数据分析师",
                          "location": "北京;上海"})
        store.upsert_job({**base, "job_id": "dup_2", "company": "同一公司", "position": "数据分析师",
                          "location": "上海，北京"})
        store.flag_web_clue_jobs()
        store.generate_opening_candidates()

        def fake_transport(_url, _headers, _body, _timeout):
            return {"choices": [{"message": {"content": ai_content}}]}

        ai_result = store.generate_ai_opening_candidates(limit=100, transport=fake_transport)
        check(ai_result["mode"] == "deepseek" and ai_result["newCandidates"] == 2,
              "受约束AI提取经模拟真实响应后只新增两个有证据候选")
        ai_items, ai_total, _, _ = store.list_opening_candidates("candidate", "AI公司", 1, 30)
        check(ai_total == 2 and all(x["extraction_method"] == "ai_deepseek" for x in ai_items),
              "AI候选保留独立方法标识供管理员审核")
        duplicate_items, duplicate_total, _, _ = store.list_opening_candidates(
            "candidate", "数据分析师", 1, 30, duplicates_only=True)
        check(duplicate_total == 2 and all(x["duplicate_count"] == 2 for x in duplicate_items),
              "跨招聘信息同公司同岗位同地点只标记为疑似重复组")
        duplicate_stats = store.get_opening_stats()
        check(duplicate_stats["duplicateGroups"] >= 1 and duplicate_stats["verified"] == 1,
              "重复提示不自动合并，也不改变已核验岗位计数")
        print("== 岗位拆分回归全部通过 ==")
        return 0
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
