# -*- coding: utf-8 -*-
import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
os.environ.update({"DATABASE_BACKEND": "sqlite", "DATABASE_URL": ""})
os.environ.setdefault("SESSION_SECRET", "x" * 24)
os.environ.setdefault("SIGN_SECRET", "y" * 24)
os.environ.setdefault("CSRF_SECRET", "z" * 24)
os.environ.setdefault("SYNC_SECRET", "s" * 24)
sys.path.insert(0, APP)

import config
import curated_details
import store


with tempfile.TemporaryDirectory() as temp_dir:
    old_path = store.DB_PATH
    old_dirs = (config.BACKUP_DIR, config.UPLOAD_DIR, config.REPORTS_DIR, config.LOGS_DIR)
    store.DB_PATH = os.path.join(temp_dir, "curated.sqlite3")
    config.BACKUP_DIR = os.path.join(temp_dir, "backups")
    config.UPLOAD_DIR = os.path.join(temp_dir, "uploads")
    config.REPORTS_DIR = os.path.join(temp_dir, "reports")
    config.LOGS_DIR = os.path.join(temp_dir, "logs")
    try:
        store.init_db()
        c = store.conn()
        c.execute("""INSERT INTO jobs(job_id,job_key,company,position,requirements,apply_url,
            deadline_status,first_seen_at,last_change_at,sources,record_kind)
            VALUES(?,?,?,?,?,?,'OPEN',?,?,?,'atomic')""", (
            "job-curated", "curated", "证据公司", "产品经理", "",
            "https://careers.example.com/jobs/pm", store.now_iso(), store.now_iso(), "[]",
        ))
        c.commit()
        c.close()
        registry = os.path.join(temp_dir, "registry.json")
        detail = {
            "job_id": "job-curated", "company": "证据公司", "position": "产品经理",
            "official_title": "Product Manager", "verified_on": "2026-07-23",
            "source_url": "https://careers.example.com/jobs/pm?tracking=ignored",
            "description_en": "Own product discovery, requirements and delivery with engineering and design. "
                              "Use customer evidence and measurable outcomes to prioritize decisions." * 2,
            "requirements_zh": "负责产品发现、需求与交付；基于客户证据和可衡量结果确定优先级。"
                               "要求具备跨团队协作、清晰表达、数据判断与从问题到上线的完整交付能力；"
                               "能够整理用户访谈、形成需求优先级，并用可核验指标复盘上线结果。",
        }
        with open(registry, "w", encoding="utf-8") as handle:
            json.dump({"details": [detail, {**detail, "job_id": "missing"}]}, handle, ensure_ascii=False)
        report = curated_details.apply_registry(registry)
        assert report == {"registered": 2, "applied": 1, "unchanged": 0, "rejected": 1}, report
        c = store.conn()
        enriched = c.execute("SELECT * FROM job_enrichments WHERE job_id='job-curated'").fetchone()
        translated = c.execute("SELECT * FROM job_translations WHERE job_id='job-curated'").fetchone()
        c.close()
        assert enriched["status"] == "enriched" and "curated_official_page" in enriched["evidence"]
        assert translated["translation_mode"] == "official_curated_zh"
        assert "跨团队协作" in translated["requirements_zh"]
        print("[OK] 官方详情仅在公司、岗位和链接全部匹配时写入，并保留中文证据缓存")
    finally:
        store.DB_PATH = old_path
        config.BACKUP_DIR, config.UPLOAD_DIR, config.REPORTS_DIR, config.LOGS_DIR = old_dirs
