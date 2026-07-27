# -*- coding: utf-8 -*-
"""管理员用户权限与按天发放会员回归。"""
import datetime
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
TMP = tempfile.mkdtemp(prefix="jrb_admin_users_")
os.environ.update({
    "DATABASE_BACKEND": "sqlite", "DATABASE_URL": "",
    "SESSION_SECRET": "x" * 24, "SIGN_SECRET": "y" * 24,
    "CSRF_SECRET": "z" * 24, "SYNC_SECRET": "s" * 24,
    "JOBRADAR_DATA_DIR": TMP,
})
sys.path.insert(0, APP)

import auth
import store


def check(value, message):
    if not value:
        raise AssertionError(message)
    print("[OK]", message)


def add(email, name, role="user"):
    password_hash, salt = auth.hash_password("AdminUsers2026!")
    return store.create_user(email, name, password_hash, salt, role=role, membership_tier="free")


def main():
    try:
        store.init_db()
        admin_a = add("admin-a@example.test", "超级管理员A", "superadmin")
        admin_b = add("admin-b@example.test", "管理员B", "admin")
        user_id = add("user@example.test", "普通用户")
        items, total, _, _ = store.list_users_for_admin("", 1, 30)
        check(total == 3 and all("pwd_hash" not in item for item in items),
              "管理员可查看全部用户，列表不泄露密码材料")
        status, granted = store.update_user_access(admin_a, user_id, grant_days=7)
        first_expiry = datetime.datetime.fromisoformat(granted["membership_expires_at"])
        check(status == "ok" and granted["membership_active"] and granted["membership_tier"] == "vip",
              "管理员可按天发放 VIP")
        status, extended = store.update_user_access(admin_a, user_id, grant_days=30)
        check(datetime.datetime.fromisoformat(extended["membership_expires_at"]) > first_expiry,
              "再次发放会从当前到期日顺延，不吞掉剩余天数")
        status, _ = store.update_user_access(admin_b, user_id, role="operator")
        check(status == "superadmin_required", "普通管理员不能授予或修改管理角色")
        status, operator = store.update_user_access(
            admin_a, user_id, role="operator", actor_is_superadmin=True)
        check(status == "ok" and operator["role"] == "operator", "管理员可修改用户角色")
        status, revoked = store.update_user_access(admin_a, user_id, revoke_vip=True)
        check(status == "ok" and not revoked["membership_active"] and revoked["membership_tier"] == "free",
              "管理员可撤销会员权益")
        store.update_user_access(admin_a, admin_b, role="user", actor_is_superadmin=True)
        status, _ = store.update_user_access(
            admin_a, admin_a, role="user", actor_is_superadmin=True)
        check(status == "superadmin_protected", "超级管理员账号不能被降级")
        print("== 管理员用户权限回归全部通过 ==")
        return 0
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
