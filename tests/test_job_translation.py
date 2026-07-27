# -*- coding: utf-8 -*-
import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(__file__))
APP = os.path.join(ROOT, "app")
os.environ.update({"DATABASE_BACKEND": "sqlite", "DATABASE_URL": ""})
sys.path.insert(0, APP)

import job_translation
import config
import store


def expect(condition, message):
    if not condition:
        raise AssertionError(message)
    print("[OK]", message)


expect(job_translation.title_translation("Senior Software Engineer, Backend") == "高级后端软件工程师",
       "常见英文岗位得到保守中文标题")
expect(job_translation.title_translation("Strategic Customer Success Manager - Americas") == "战略客户成功经理",
       "外企客户成功岗位提供贴合语义的中文标题")
expect(job_translation.title_translation("Mid Market Account Executive - EMEA") == "中端市场客户经理",
       "外企销售岗位不使用生硬逐词翻译")
expect(job_translation.company_translation("Canonical") == "Canonical（Ubuntu 母公司）",
       "已核对品牌使用中文说明而不改写品牌名")
expect(job_translation.title_translation("Unmapped Wizard") == "",
       "词典不认识的标题保持空白，不伪造翻译")
expect(job_translation.location_translation("Singapore / Tokyo / Remote") == "新加坡 / 东京 / 远程",
       "英文工作地点生成独立中文检索字段")


with tempfile.TemporaryDirectory() as temp_dir:
    old_path = store.DB_PATH
    old_dirs = (config.BACKUP_DIR, config.UPLOAD_DIR, config.REPORTS_DIR, config.LOGS_DIR)
    store.DB_PATH = os.path.join(temp_dir, "translation.sqlite3")
    config.BACKUP_DIR = os.path.join(temp_dir, "backups")
    config.UPLOAD_DIR = os.path.join(temp_dir, "uploads")
    config.REPORTS_DIR = os.path.join(temp_dir, "reports")
    config.LOGS_DIR = os.path.join(temp_dir, "logs")
    try:
        store.init_db()
        c = store.conn()
        c.execute("""INSERT INTO jobs(job_id,job_key,company,position,location,requirements,deadline_status,
            first_seen_at,last_change_at,sources,data_quality,record_kind)
            VALUES(?,?,?,?,?,?,'OPEN',?,?,?,'verified_public_platform_single_job','atomic')""",
            ("job_en_1", "en-1", "Canonical", "Senior Software Engineer, Backend",
             "London, United Kingdom", "Build reliable services with Python.",
             store.now_iso(), store.now_iso(), json.dumps(["ats"])))
        c.commit()
        c.close()
        result = job_translation.backfill(limit=10)
        expect(result["translated"] == 1, "英文岗位写入独立中文缓存")
        expect(result["glossary"] == 1, "本地词典版本可审计")
        rows, total, _, _ = store.search_job_opportunities({"keyword": "高级后端软件工程师"}, 1, 20)
        expect(total == 1 and rows[0]["position_zh"] == "高级后端软件工程师",
               "中文岗位名可用于岗位库搜索")
        expect(rows[0]["position"] == "Senior Software Engineer, Backend",
               "中文缓存不覆盖英文原始岗位名")
        location_rows, location_total, _, _ = store.search_job_opportunities(
            {"location": "伦敦"}, 1, 20)
        expect(location_total == 1 and location_rows[0]["location_zh"] == "伦敦 / 英国",
               "英文工作地点中文翻译可用于筛选且不覆盖原文")
    finally:
        store.DB_PATH = old_path
        config.BACKUP_DIR, config.UPLOAD_DIR, config.REPORTS_DIR, config.LOGS_DIR = old_dirs

print("== 英文岗位中文检索层回归全部通过 ==")
