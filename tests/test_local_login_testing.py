# -*- coding: utf-8 -*-
"""Login failure buckets stay account-scoped while request throttling stays IP-scoped."""
import json
import os
import shutil
import subprocess
import sys
import tempfile


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")


def main():
    root = tempfile.mkdtemp(prefix="jobradar-local-login-")
    test_emails = ("free@local.test", "vip@local.test", "admin@local.test")
    os.environ.update({
        "DATABASE_BACKEND": "sqlite",
        "DATABASE_URL": "",
        "JOBRADAR_DATA_DIR": root,
        "SQLITE_DATABASE_PATH": os.path.join(root, "development.sqlite3"),
        "SESSION_SECRET": "local-login-session-secret",
        "SIGN_SECRET": "local-login-sign-secret",
        "CSRF_SECRET": "local-login-csrf-secret",
        "SYNC_SECRET": "local-login-sync-secret",
        "JOBRADAR_BIND": "127.0.0.1",
        "JOBRADAR_ENVIRONMENT": "development",
        "ALLOW_LOCAL_LOGIN_TESTING": "1",
        "LOCAL_LOGIN_TEST_EMAILS": ",".join(test_emails),
    })
    sys.path.insert(0, APP)
    import auth
    import config
    import store

    try:
        assert config.ALLOW_LOCAL_LOGIN_TESTING is True
        keys = [config.login_rate_key("127.0.0.1", email) for email in test_emails]
        assert len(set(keys)) == 3
        assert all(key.startswith("local-login:127.0.0.1:") for key in keys)
        assert config.login_rate_key("127.0.0.1", "other@local.test").startswith(
            "login:127.0.0.1:")

        store.init_db()
        password_hash, password_salt = auth.hash_password("correct-local-password")
        user_id = store.create_user(
            test_emails[0], "Local Free", password_hash, password_salt)
        assert store.verify_password(user_id, "correct-local-password") is True
        assert store.verify_password(user_id, "wrong-local-password") is False

        for _ in range(config.RATE_LIMITS["login"]["max"]):
            store.rate_note_failure("login", keys[0], ip="127.0.0.1")
        assert store.rate_allowed("login", keys[0])[0] is True
        for _ in range(config.RATE_LIMITS["login"]["max"]):
            store.rate_record("login", keys[0])
        assert store.rate_allowed("login", keys[0])[0] is False
        assert store.rate_allowed("login", keys[1])[0] is True
        assert store.rate_allowed("login", keys[2])[0] is True
        store.rate_reset("login", keys[0], ip="127.0.0.1")
        assert store.rate_allowed("login", keys[0])[0] is True

        # Even with the opt-in variable present, production mode must keep the
        # local flag disabled; machine-level request throttling remains per IP.
        production_root = os.path.join(root, "production")
        production_env = dict(os.environ)
        production_env.update({
            "JOBRADAR_DATA_DIR": production_root,
            "SQLITE_DATABASE_PATH": os.path.join(production_root, "production.sqlite3"),
            "JOBRADAR_ENVIRONMENT": "production",
            "ALLOW_LOCAL_LOGIN_TESTING": "1",
            "PYTHONPATH": APP,
        })
        production_code = """
import json, config, store
store.init_db()
first = config.login_rate_key('127.0.0.1', 'free@local.test')
second = config.login_rate_key('127.0.0.1', 'vip@local.test')
for _ in range(config.RATE_LIMITS['login_request']['max']):
    store.rate_record('login_request', '127.0.0.1')
allowed, retry = store.rate_allowed('login_request', '127.0.0.1')
print(json.dumps({'enabled': config.ALLOW_LOCAL_LOGIN_TESTING,
                  'sameKey': first == second, 'allowed': allowed,
                  'retry': retry, 'max': config.RATE_LIMITS['login_request']['max']}))
"""
        result = json.loads(subprocess.check_output(
            [sys.executable, "-c", production_code], env=production_env,
            cwd=ROOT, text=True).strip())
        assert result == {
            "enabled": False,
            "sameKey": False,
            "allowed": False,
            "retry": 60,
            "max": 40,
        }
        print("local login testing: PASS")
        return 0
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
