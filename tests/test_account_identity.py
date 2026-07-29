# -*- coding: utf-8 -*-
"""Account identity updates stay user-scoped and never alter credentials."""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(__file__))
APP = os.path.join(ROOT, "app")
os.environ.update({"DATABASE_BACKEND": "sqlite", "DATABASE_URL": "",
                   "SESSION_SECRET": "x" * 24, "SIGN_SECRET": "y" * 24,
                   "CSRF_SECRET": "z" * 24, "SYNC_SECRET": "s" * 24})
sys.path.insert(0, APP)

import auth
import config
import store

config.require_secrets()


with tempfile.TemporaryDirectory() as temp_dir:
    old_path = store.DB_PATH
    old_dirs = (config.DATA_DIR, config.BACKUP_DIR, config.UPLOAD_DIR,
                config.REPORTS_DIR, config.LOGS_DIR)
    store.DB_PATH = os.path.join(temp_dir, "account-identity.sqlite3")
    config.DATA_DIR = temp_dir
    config.BACKUP_DIR = os.path.join(temp_dir, "backups")
    config.UPLOAD_DIR = os.path.join(temp_dir, "uploads")
    config.REPORTS_DIR = os.path.join(temp_dir, "reports")
    config.LOGS_DIR = os.path.join(temp_dir, "logs")
    try:
        store.init_db()
        password_hash, password_salt = auth.hash_password("AccountPass!1")
        user_a = store.create_user(
            "a@account.test", "Alice", password_hash, password_salt)
        user_b = store.create_user(
            "b@account.test", "Bob", password_hash, password_salt)

        status, account = store.update_own_display_name(user_a, "  Alice   Updated  ")
        assert status == "ok"
        assert account["display_name"] == "Alice Updated"
        assert account["email"] == "a@account.test"
        assert store.get_user_by_id(user_b)["display_name"] == "Bob"
        assert store.verify_password(user_a, "AccountPass!1")

        empty_status, _ = store.update_own_display_name(user_a, "   ")
        invalid_status, _ = store.update_own_display_name(user_a, "x" * 81)
        assert empty_status == "empty_display_name"
        assert invalid_status == "invalid_display_name"

        signed, _ = store.create_session(user_a, "web", "127.0.0.1", "test")
        assert store.get_session(signed)["user_id"] == user_a
        store.revoke_session(signed)
        assert store.get_session(signed) is None

        server_source = open(os.path.join(APP, "server.py"), encoding="utf-8").read()
        assert 'u.path == "/api/v2/account/delete"' not in server_source
    finally:
        store.DB_PATH = old_path
        (config.DATA_DIR, config.BACKUP_DIR, config.UPLOAD_DIR,
         config.REPORTS_DIR, config.LOGS_DIR) = old_dirs

print("== account identity/session isolation tests passed ==")
