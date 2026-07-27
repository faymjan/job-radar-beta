# -*- coding: utf-8 -*-
"""VIP 简历资产的隔离、解析和岗位定制回归。"""
import base64
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
TMP = tempfile.mkdtemp(prefix="jrb_resumes_")
os.environ.update({
    "DATABASE_BACKEND": "sqlite", "DATABASE_URL": "",
    "SESSION_SECRET": "x" * 24, "SIGN_SECRET": "y" * 24,
    "CSRF_SECRET": "z" * 24, "SYNC_SECRET": "s" * 24,
    "JOBRADAR_DATA_DIR": TMP,
})
sys.path.insert(0, APP)

import store
import auth


def check(value, message):
    if not value:
        raise AssertionError(message)
    print("[OK]", message)


def main():
    try:
        store.init_db()
        password_hash, salt = auth.hash_password("ResumeUser2026!")
        uid_a = store.create_user("vip-a@example.test", "VIP A", password_hash, salt, membership_tier="vip")
        uid_b = store.create_user("vip-b@example.test", "VIP B", password_hash, salt, membership_tier="vip")
        content = """AI 产品经理简历
教育背景：某大学硕士
实习经历：主导用户研究和需求分析，设计产品方案，推动 3 个项目上线。
项目经历：搭建数据分析看板，优化转化率 18%，使用 SQL 与 Python。
语言：英语。"""
        encoded = base64.b64encode(content.encode("utf-8")).decode("ascii")
        status, resume = store.create_resume(uid_a, "产品版", "resume.txt", encoded)
        check(status == "ok" and resume["parse_status"] == "ready" and resume["is_primary"],
              "文本简历可上传、提取正文并自动成为主简历")
        check(len(store.list_resumes(uid_a)) == 1 and store.list_resumes(uid_b) == [],
              "简历列表严格按用户隔离")
        check(store.get_resume(uid_b, resume["resume_id"], include_text=True) is None,
              "其他用户不能按 ID 读取简历正文")

        common = {"job_id": "job-product", "company": "示例科技", "position": "AI产品经理",
                  "location": "上海", "industry": "人工智能", "batch": "秋招", "jiebie_years": [2027],
                  "requirements": "负责用户研究、需求分析、竞品分析与产品设计，熟悉 SQL 和 Figma。",
                  "apply_url": "https://example.com/apply", "deadline_raw": "招满即止", "sources": ["td1"]}
        store.upsert_job(common)
        analysis_status, analysis = store.analyze_resume_for_job(uid_a, resume["resume_id"], "job-product")
        check(analysis_status == "ok" and analysis["recommendedTemplate"]["id"] == "product",
              "具体产品岗位会选择产品型简历模板")
        check("Figma" in analysis["missingKeywords"] and "需求分析" in analysis["coveredKeywords"],
              "岗位定制建议区分已覆盖与待核对关键词")
        bilingual = store.resume_required_skills(
            "Strong English communication skills, data analysis, logical reasoning, "
            "PowerPoint, Excel and time management. Willingness to travel."
        )
        check(all(skill in bilingual for skill in (
            "英语", "沟通表达", "数据分析", "逻辑分析", "PPT", "Excel", "时间管理", "出差适应")),
            "英文官网要求映射为可读的中文能力清单")
        check(analysis["evidence"]["quantifiedLines"] >= 1 and analysis["analysisMode"] == "grounded_keyword_comparison",
              "分析仅根据简历和岗位已有文本产生可解释证据")
        check(bool(analysis["rolePersona"]["signals"]) and bool(analysis["evidenceMatrix"])
              and bool(analysis["knowledgePlan"]) and bool(analysis["experiencePlan"]),
              "岗位定制分析拆分为招聘画像、证据矩阵、知识和经历路线")
        check("不得" in analysis["practiceProject"]["integrityRule"],
              "独立项目建议明确禁止冒充他人成果")
        variant_status, variant = store.create_resume_variant(uid_a, resume["resume_id"], "job-product")
        check(variant_status == "ok" and variant["variant_kind"] == "targeted"
              and variant["target_company"] == "示例科技" and variant["target_position"] == "AI产品经理",
              "可从一个具体岗位创建公司·岗位定制版")
        check(variant["content_text"] == resume["content_text"]
              and store.get_resume(uid_a, resume["resume_id"], include_text=True)["content_text"] == content,
              "定制版只复制本人真实内容，不覆盖原简历")
        check(store.get_resume(uid_b, variant["resume_id"], include_text=True) is None,
              "公司·岗位定制版仍严格按用户隔离")

        pdf = base64.b64encode(b"%PDF-1.4\n% test only").decode("ascii")
        pdf_status, pdf_resume = store.create_resume(uid_a, "PDF版", "resume.pdf", pdf)
        check(pdf_status == "ok" and pdf_resume["parse_status"] == "needs_text",
              "PDF 无可靠解析器时诚实要求补充正文，不伪造分析")
        update_status, updated = store.update_resume(uid_a, pdf_resume["resume_id"], {"contentText": content, "selectedTemplateId": "product"})
        check(update_status == "ok" and updated["parse_status"] == "ready" and updated["selected_template_id"] == "product",
              "用户可补充正文并保存适配模板")
        print("== VIP 简历管理回归全部通过 ==")
        return 0
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
