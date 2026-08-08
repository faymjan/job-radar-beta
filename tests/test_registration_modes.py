#!/usr/bin/env python3
"""HTTP contract for closed, invite, and open registration modes."""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
PORT = 38231
BASE = f"http://127.0.0.1:{PORT}"


def check(value, message):
    if not value:
        raise AssertionError(message)
    print("[OK]", message)


def request(method, path, body=None):
    raw = json.dumps(body).encode("utf-8") if body is not None else None
    item = urllib.request.Request(BASE + path, data=raw, method=method)
    if raw is not None:
        item.add_header("Content-Type", "application/json")
    try:
        response = urllib.request.urlopen(item, timeout=10)
        return response.status, json.loads(response.read().decode("utf-8") or "{}"), response
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read().decode("utf-8") or "{}"), error


def environment(data_dir, mode):
    return {
        **os.environ,
        "DATABASE_BACKEND": "sqlite",
        "DATABASE_URL": "",
        "SQLITE_DATABASE_PATH": os.path.join(data_dir, "registration.sqlite3"),
        "JOBRADAR_DATA_DIR": data_dir,
        "JOBRADAR_PORT": str(PORT),
        "JOBRADAR_BIND": "127.0.0.1",
        "JOBRADAR_ENVIRONMENT": "development",
        "SECURE_COOKIE": "0",
        "SESSION_SECRET": "registration-session-secret",
        "SIGN_SECRET": "registration-sign-secret",
        "CSRF_SECRET": "registration-csrf-secret",
        "SYNC_SECRET": "registration-sync-secret",
        "REGISTRATION_MODE": mode,
        "JOBRADAR_RECONCILE_MODE": "0",
        "PYTHONPATH": APP,
    }


def command(env, *args):
    return subprocess.run([sys.executable, "job_radar.py", *args], cwd=APP,
                          env=env, check=True, capture_output=True, text=True)


def wait_for_server(process):
    for _ in range(80):
        if process.poll() is not None:
            output = process.stdout.read().decode("utf-8", errors="replace")
            raise RuntimeError("registration server exited early: " + output[-1500:])
        try:
            if urllib.request.urlopen(BASE + "/api/health", timeout=1).status == 200:
                return
        except OSError:
            time.sleep(0.1)
    process.terminate()
    raise RuntimeError("registration server did not start")


def run_mode(mode, action):
    data_dir = tempfile.mkdtemp(prefix=f"jobradar-registration-{mode}-")
    env = environment(data_dir, mode)
    process = None
    try:
        command(env, "initdb")
        process = subprocess.Popen([sys.executable, "job_radar.py", "serve"], cwd=APP,
                                   env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        wait_for_server(process)
        action(env, data_dir)
    finally:
        if process:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)
        shutil.rmtree(data_dir, ignore_errors=True)


def test_closed(_env, _data_dir):
    status, body, _ = request("POST", "/api/register", {
        "email": "closed@example.test", "display_name": "Closed", "password": "Password!9",
    })
    check(status == 403 and body.get("error") == "registration_closed",
          "closed mode rejects new registration")
    response = urllib.request.urlopen(BASE + "/login", timeout=5)
    page = response.read().decode("utf-8")
    check(response.status == 200 and "当前暂不开放新账号注册" in page and "id='f-reg'" not in page,
          "closed mode hides the registration form")


def test_invite(env, _data_dir):
    invite = command(env, "create-invite", "invite@example.test").stdout.split("invite_code=", 1)[1].split()[0]
    status, body, _ = request("POST", "/api/register", {
        "email": "invite@example.test", "display_name": "Invite", "password": "Password!9",
    })
    check(status == 400 and body.get("error") == "invite_invalid",
          "invite mode requires a valid invite")
    status, body, _ = request("POST", "/api/register", {
        "invite_code": invite, "email": "invite@example.test", "display_name": "Invite", "password": "Password!9",
    })
    check(status == 200 and body.get("ok") is True, "invite mode preserves atomic invite registration")
    page = urllib.request.urlopen(BASE + "/login", timeout=5).read().decode("utf-8")
    check("邀请码<input" in page, "invite mode renders the invite field")


def test_open(_env, data_dir):
    payload = {"email": "Open.User@Example.Test", "display_name": "Open", "password": "Password!9"}
    status, body, _ = request("POST", "/api/register", payload)
    check(status == 200 and body.get("ok") is True and body.get("csrf_token"),
          "open mode creates a session for a normal registration")
    connection = sqlite3.connect(os.path.join(data_dir, "registration.sqlite3"))
    row = connection.execute("SELECT email,role,membership_tier FROM users WHERE email=?",
                             ("open.user@example.test",)).fetchone()
    connection.close()
    check(row == ("open.user@example.test", "user", "free"),
          "open registration normalizes email and fixes role to user")
    status, body, _ = request("POST", "/api/register", {
        **payload, "email": "elevation@example.test", "role": "superadmin",
    })
    check(status == 400 and body.get("error") == "registration_role_forbidden",
          "client role escalation fields are rejected")
    status, body, _ = request("POST", "/api/register", {
        **payload, "email": "admin-flag@example.test", "admin": True,
    })
    check(status == 400 and body.get("error") == "registration_role_forbidden",
          "client admin flag is rejected")
    page = urllib.request.urlopen(BASE + "/login", timeout=5).read().decode("utf-8")
    check("邀请码<input" not in page and "创建账号" in page,
          "open mode renders registration without an invite field")


def test_invalid_configuration():
    env = environment(tempfile.mkdtemp(prefix="jobradar-registration-invalid-"), "invalid")
    try:
        result = subprocess.run([sys.executable, "-c", "import config"], cwd=APP, env=env,
                                capture_output=True, text=True)
        check(result.returncode != 0 and "REGISTRATION_MODE" in result.stderr,
              "unknown registration mode fails configuration loading")
    finally:
        shutil.rmtree(env["JOBRADAR_DATA_DIR"], ignore_errors=True)


def test_default_configuration():
    data_dir = tempfile.mkdtemp(prefix="jobradar-registration-default-")
    env = environment(data_dir, "closed")
    env.pop("REGISTRATION_MODE")
    try:
        result = subprocess.run(
            [sys.executable, "-c", "import config; print(config.REGISTRATION_MODE)"],
            cwd=APP, env=env, check=True, capture_output=True, text=True)
        check(result.stdout.strip() == "closed", "registration mode defaults to closed")
    finally:
        shutil.rmtree(data_dir, ignore_errors=True)


def main():
    run_mode("closed", test_closed)
    run_mode("invite", test_invite)
    run_mode("open", test_open)
    test_default_configuration()
    test_invalid_configuration()
    print("== registration mode HTTP contract passed ==")


if __name__ == "__main__":
    main()
