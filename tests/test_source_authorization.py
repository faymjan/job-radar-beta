# -*- coding: utf-8 -*-
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(__file__))
APP = os.path.join(ROOT, "app")
os.environ.update({"DATABASE_BACKEND": "sqlite", "DATABASE_URL": "",
                   "JOBRADAR_RUNTIME_ROLE": "local_admin"})
sys.path.insert(0, APP)

import config
import source_authorization as broker
import store


def expect(condition, message):
    if not condition:
        raise AssertionError(message)
    print("[OK]", message)


with tempfile.TemporaryDirectory() as temp_dir:
    old_path = store.DB_PATH
    old_data_dir = config.DATA_DIR
    old_source_auth_key = config.SOURCE_AUTH_KEY
    old_broker_dirs = (
        broker.AUTH_ROOT, broker.SESSION_ROOT, broker.CREDENTIAL_ROOT)
    old_dirs = (config.BACKUP_DIR, config.UPLOAD_DIR, config.REPORTS_DIR, config.LOGS_DIR)
    store.DB_PATH = os.path.join(temp_dir, "authorization.sqlite3")
    config.DATA_DIR = temp_dir
    config.SOURCE_AUTH_KEY = "source-authorization-test-key-" + ("x" * 32)
    broker.AUTH_ROOT = os.path.join(temp_dir, "source-auth")
    broker.SESSION_ROOT = os.path.join(broker.AUTH_ROOT, "sessions")
    broker.CREDENTIAL_ROOT = os.path.join(broker.AUTH_ROOT, "credentials")
    config.BACKUP_DIR = os.path.join(temp_dir, "backups")
    config.UPLOAD_DIR = os.path.join(temp_dir, "uploads")
    config.REPORTS_DIR = os.path.join(temp_dir, "reports")
    config.LOGS_DIR = os.path.join(temp_dir, "logs")
    try:
        store.init_db()
        rows = store.get_source_management_rows()
        document_rows = [row for row in rows
                         if row["capability"] == "client_sync" and row.get("sourceUrl")]
        protected = [row for row in document_rows if row["requiresLogin"]]
        public_browser = [row for row in rows if row.get("publicBrowserCapture")]
        expect(
            document_rows and len(protected) == len(document_rows) - 1
            and len(public_browser) == 1,
            "超级管理员来源中心按当前注册表动态列出授权与公开文档",
        )
        expect(
            {row["provider"] for row in protected} == {"wps", "tencent_docs", "feishu"},
            "登录型文档按 WPS、腾讯文档、飞书三个授权域分组",
        )
        td1_url = next(row["sourceUrl"] for row in protected if row["sourceId"] == "td1")
        duplicate_status, _ = store.update_source_override(
            "td4", "superadmin-test", source_url=td1_url + "?tab=duplicate-tracking")
        expect(duplicate_status == "duplicate_url",
               "新增或替换来源时按文档标识去重，不因追踪参数重复接入")

        status, session = store.create_source_authorization_session(
            "wps_summary", "superadmin-test", ttl_minutes=10)
        expect(status == "ok" and session["status"] == "starting",
               "可创建短时且可审计的云端授权会话")
        expect("worker_pid" not in session, "授权 API 元数据不暴露工作进程信息")
        expect(session["interactionMode"] == "qr", "普通平台授权默认使用二维码模式")

        feishu_status, feishu_session = store.create_source_authorization_session(
            "fs24", "superadmin-test", ttl_minutes=10)
        expect(feishu_status == "ok", "飞书可建立独立授权会话")
        store.set_source_authorization_interaction(
            feishu_session["sessionId"], "feishu_sms")
        feishu_session = store.get_source_authorization_session(feishu_session["sessionId"])
        expect(feishu_session["interactionMode"] == "feishu_sms",
               "飞书手机号验证码模式会明确返回给超级管理员界面")
        input_status, _ = broker.submit_interaction(
            feishu_session["sessionId"], "superadmin-test", "sms_code", "123456")
        encrypted_command = broker.command_path(feishu_session["sessionId"])
        with open(encrypted_command, "rb") as handle:
            encrypted_value = handle.read()
        expect(input_status == "ok" and b"123456" not in encrypted_value,
               "飞书验证码仅以加密的一次性命令转发")
        consumed = broker._consume_interaction(feishu_session["sessionId"])
        expect(consumed["value"] == "123456" and not os.path.exists(encrypted_command),
               "飞书验证码读取一次后立即删除且不写数据库")

        store.set_source_access_check("fs24", True)
        store.set_source_access_check("xiaolin", False, "login_required")
        access_rows = {row["sourceId"]: row for row in store.get_source_management_rows()}
        expect(access_rows["fs24"]["accessState"] == "accessible"
               and access_rows["xiaolin"]["accessState"] == "login_required",
               "每张表分别记录访问验证，平台登录态不冒充逐表通过")

        encrypted_path = os.path.join(temp_dir, "source-auth", "credentials", "wps.state.enc")
        os.makedirs(os.path.dirname(encrypted_path), exist_ok=True)
        with open(encrypted_path, "wb") as handle:
            handle.write(b"encrypted-test-state")
        store.save_source_provider_credential(
            "wps", encrypted_path, "fingerprint-only", "superadmin-test")
        wps_rows = [row for row in store.get_source_management_rows() if row["provider"] == "wps"]
        expect(len(wps_rows) == 3 and all(row["providerCredentialState"] == "healthy" for row in wps_rows),
               "一次 WPS 授权覆盖三个已登记 WPS 表格")
        public_credential = store.get_source_provider_credential("wps")
        expect("encrypted_state_path" not in public_credential and "key_fingerprint" not in public_credential,
               "来源管理接口不会返回加密会话路径或密钥指纹")

        browser_profile = os.path.join(temp_dir, "browser-profile")
        profile_token = os.path.join(browser_profile, "Default", "IndexedDB", "token.bin")
        os.makedirs(os.path.dirname(profile_token), exist_ok=True)
        with open(profile_token, "wb") as handle:
            handle.write(b"provider-session-token")
        state = {"cookies": [{"name": "sid", "value": "encrypted-only"}], "origins": []}
        profile_path = broker.encrypt_browser_profile("wps", browser_profile, state)
        store.save_source_provider_credential(
            "wps", profile_path, "profile-fingerprint", "superadmin-test")
        restored_state, restored_profile = broker.restore_browser_profile("wps")
        try:
            restored_token = os.path.join(
                restored_profile, "Default", "IndexedDB", "token.bin")
            with open(restored_token, "rb") as handle:
                restored_token_value = handle.read()
            expect(
                restored_state == state
                and os.path.isfile(restored_token)
                and restored_token_value == b"provider-session-token",
                "完整浏览器档案加密后可恢复 Cookie 与 IndexedDB 会话",
            )
        finally:
            shutil.rmtree(restored_profile, ignore_errors=True)

        revoked = store.revoke_source_provider_credential("wps", "superadmin-test")
        expect(revoked and not os.path.exists(profile_path), "超级管理员撤销授权会删除加密会话文件")
        expect(store.get_source_provider_credential("wps")["state"] == "revoked",
               "撤销状态保留审计元数据但不保留会话内容")
    finally:
        store.DB_PATH = old_path
        config.DATA_DIR = old_data_dir
        config.SOURCE_AUTH_KEY = old_source_auth_key
        broker.AUTH_ROOT, broker.SESSION_ROOT, broker.CREDENTIAL_ROOT = old_broker_dirs
        config.BACKUP_DIR, config.UPLOAD_DIR, config.REPORTS_DIR, config.LOGS_DIR = old_dirs

print("== 登录型文档授权状态机回归全部通过 ==")
