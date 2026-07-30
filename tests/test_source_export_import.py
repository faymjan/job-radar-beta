# -*- coding: utf-8 -*-
"""Manual authorized table export -> durable source evidence regression."""
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
TMP = tempfile.mkdtemp(prefix="jrb_source_import_")
DATA = os.path.join(TMP, "data")
os.makedirs(DATA, exist_ok=True)
os.environ.update({
    "DATABASE_BACKEND": "sqlite",
    "DATABASE_URL": "",
    "SESSION_SECRET": "x" * 24,
    "SIGN_SECRET": "y" * 24,
    "CSRF_SECRET": "z" * 24,
    "SYNC_SECRET": "s" * 24,
    "JOBRADAR_DATA_DIR": DATA,
})
sys.path.insert(0, APP)

import store
import tasks


def main():
    try:
        store.init_db()
        payload = {
            "rows": [
                ["企业名称", "招聘岗位", "招聘地区", "行业分类", "投递链接"],
                ["导入公司", "产品经理", "上海", "软件服务", "https://example.org/jobs/12345678"],
            ]
        }
        first = tasks.import_authorized_source_export(
            "wps_summary",
            json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            "wps-summary.json",
            "superadmin-test",
        )
        assert first["rows"] == 1 and first["new"] == 1
        audit = store.get_source_ingestion_audit()
        row = next(item for item in audit["sources"] if item["sourceId"] == "wps_summary")
        assert row["rawRecords"] == 1 and row["companies"] == 1
        assert row["state"] == "live_ok" and row["activeOccurrences"] == 1

        complete = tasks.import_authorized_source_export(
            "wps_summary",
            json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            "wps-summary.json",
            "superadmin-test",
            discovery_complete=True,
            sheet_id="xlsx-sheetId-2",
            sheet_name="任务表",
        )
        assert complete["monitorStatus"] == "COMPLETED"
        assert complete["new"] == 0 and complete["changed"] == 0

        payload["rows"][1][3] = "企业服务"
        second = tasks.import_authorized_source_export(
            "wps_summary",
            json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            "wps-summary.json",
            "superadmin-test",
        )
        assert second["changed"] == 1
        assert store.count_jobs() == 1
        print("[OK] 超级管理员真实表格导出可解析、入库、记录来源轨迹和岗位变更")
        return 0
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
