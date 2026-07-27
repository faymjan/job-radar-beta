# -*- coding: utf-8 -*-
"""招聘信息短时批量遍历保护回归。"""
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
TMP = tempfile.mkdtemp(prefix="jrb_browse_guard_")
os.environ.update({
    "DATABASE_BACKEND": "sqlite", "DATABASE_URL": "",
    "SESSION_SECRET": "x" * 24, "SIGN_SECRET": "y" * 24,
    "CSRF_SECRET": "z" * 24, "SYNC_SECRET": "s" * 24,
    "JOBRADAR_DATA_DIR": TMP,
})
sys.path.insert(0, APP)

import config
import store


def main():
    try:
        store.init_db()
        filters = {"keyword": "产品经理", "sort": "recommended"}
        for page in range(1, config.JOB_BROWSE_DISTINCT_LIMIT_FREE + 1):
            allowed, _ = store.job_browse_allowed("free-user", "records", page, 40, filters)
            assert allowed
        # 重复阅读同一页不会重复消耗额度。
        repeated, _ = store.job_browse_allowed("free-user", "records", 1, 40, filters)
        assert repeated
        blocked, retry = store.job_browse_allowed(
            "free-user", "records", config.JOB_BROWSE_DISTINCT_LIMIT_FREE + 1, 40, filters)
        assert not blocked and retry == config.JOB_BROWSE_WINDOW_SECONDS
        admin, _ = store.job_browse_allowed("admin-user", "records", 999, 50, filters, is_admin=True)
        assert admin
        print("[OK] 普通账号连续批量遍历会暂停，重复阅读和管理员治理不受误伤")
        return 0
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
