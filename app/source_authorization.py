# -*- coding: utf-8 -*-
"""Authorization state machine for login-protected document sources.

The historical browser broker is retained for isolated local administration
tests only.  A deployment with ``JOBRADAR_RUNTIME_ROLE=cloud_receiver``
rejects every login capture/verification path: the user's Mac client_sync is
the only place allowed to use a provider login session.

This module only establishes and verifies access.  A source is not marked
``live_ok`` until an actual structured snapshot has been parsed and imported by
the existing client-sync pipeline.
"""
import argparse
import asyncio
import base64
import datetime
import hashlib
import io
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

import config
import store


AUTH_ROOT = os.path.join(config.DATA_DIR, "source-auth")
SESSION_ROOT = os.path.join(AUTH_ROOT, "sessions")
CREDENTIAL_ROOT = os.path.join(AUTH_ROOT, "credentials")
PROVIDERS = ("wps", "tencent_docs", "feishu")
PROFILE_MANIFEST = "__jobradar_profile_manifest__.json"
PROFILE_MAX_UNPACKED_BYTES = 512 * 1024 * 1024
LOGIN_MARKERS = (
    "扫码登录", "登录后查看", "账号登录", "手机号登录", "短信登录",
    "sign in", "log in", "login required",
)


def cloud_capture_disabled():
    """Return true for the receiver role, which must never run login capture."""
    return os.environ.get("JOBRADAR_RUNTIME_ROLE", "cloud_receiver").strip() == "cloud_receiver"


def _safe_id(value):
    return re.sub(r"[^A-Za-z0-9_-]", "", str(value or ""))


def _ensure_private_dirs():
    for path in (AUTH_ROOT, SESSION_ROOT, CREDENTIAL_ROOT):
        os.makedirs(path, mode=0o700, exist_ok=True)
        try:
            os.chmod(path, 0o700)
        except OSError:
            pass


def screenshot_path(session_id):
    return os.path.join(SESSION_ROOT, _safe_id(session_id) + ".png")


def command_path(session_id):
    return os.path.join(SESSION_ROOT, _safe_id(session_id) + ".command.enc")


def delete_screenshot(session_id):
    path = screenshot_path(session_id)
    if path.startswith(SESSION_ROOT + os.sep) and os.path.isfile(path):
        try:
            os.unlink(path)
        except OSError:
            pass


def delete_command(session_id):
    path = command_path(session_id)
    if path.startswith(SESSION_ROOT + os.sep) and os.path.isfile(path):
        try:
            os.unlink(path)
        except OSError:
            pass


def runtime_status():
    missing = []
    if not config.SOURCE_AUTH_ENABLED:
        missing.append("SOURCE_AUTH_ENABLED")
    if len(config.SOURCE_AUTH_KEY) < 32:
        missing.append("SOURCE_AUTH_KEY")
    if importlib.util.find_spec("cryptography") is None:
        missing.append("cryptography")
    if importlib.util.find_spec("playwright") is None:
        missing.append("playwright")
    return {
        "available": not missing,
        "missing": missing,
        "mode": "local_client_only" if cloud_capture_disabled() else "cloud_browser_legacy",
        "cloudCaptureDisabled": cloud_capture_disabled(),
        "storesPasswords": False,
        "storesEncryptedSession": not cloud_capture_disabled(),
    }


def _fernet():
    from cryptography.fernet import Fernet
    digest = hashlib.sha256(config.SOURCE_AUTH_KEY.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def _key_fingerprint():
    return hashlib.sha256(config.SOURCE_AUTH_KEY.encode("utf-8")).hexdigest()[:16]


def _credential_path(provider):
    if provider not in PROVIDERS:
        raise ValueError("unsupported provider")
    return os.path.join(CREDENTIAL_ROOT, provider + ".state.enc")


def _atomic_private_write(path, data):
    _ensure_private_dirs()
    fd, temp_path = tempfile.mkstemp(prefix=".pending-", dir=os.path.dirname(path))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
        os.chmod(path, 0o600)
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)


def submit_interaction(session_id, actor_user_id, kind, value):
    """Forward a Feishu phone/SMS value to one active worker without persistence.

    The value is encrypted before touching disk, consumed once by the worker,
    and never written to SQLite or audit details.
    """
    session = _raw_session(session_id)
    if not session:
        return "not_found", None
    if session.get("provider") != "feishu":
        return "not_supported", None
    if session.get("status") not in ("starting", "awaiting_scan"):
        return "not_active", None
    clean = str(value or "").strip().replace(" ", "").replace("-", "")
    if kind == "phone":
        if not re.fullmatch(r"\+?\d{6,20}", clean):
            return "invalid_value", None
    elif kind == "sms_code":
        if not re.fullmatch(r"\d{4,8}", clean):
            return "invalid_value", None
    else:
        return "invalid_kind", None
    if os.path.isfile(command_path(session_id)):
        return "busy", None
    payload = json.dumps(
        {"kind": kind, "value": clean, "createdAt": time.time()},
        separators=(",", ":"),
    ).encode("utf-8")
    _atomic_private_write(command_path(session_id), _fernet().encrypt(payload))
    store.audit(
        actor_user_id, "superadmin", "source_authorization_interaction",
        detail=f"provider=feishu kind={kind} session={session_id[:12]}",
    )
    return "ok", store.get_source_authorization_session(session_id)


def _consume_interaction(session_id):
    path = command_path(session_id)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "rb") as handle:
            encrypted = handle.read()
    except OSError:
        return None
    finally:
        delete_command(session_id)
    try:
        payload = json.loads(_fernet().decrypt(encrypted).decode("utf-8"))
        if time.time() - float(payload.get("createdAt") or 0) > 90:
            return None
        return payload
    except Exception:
        return None


def encrypt_storage_state(provider, state):
    path = _credential_path(provider)
    payload = json.dumps(state, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    _atomic_private_write(path, _fernet().encrypt(payload))
    return path


def _profile_file_allowed(relative_path):
    parts = {part.lower() for part in relative_path.replace("\\", "/").split("/")}
    return not parts.intersection({
        "cache", "code cache", "gpucache", "dawncache", "crashpad",
        "shadercache", "grshadercache",
    })


def encrypt_browser_profile(provider, profile_dir, state):
    """Persist a complete provider browser profile as one encrypted archive."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            PROFILE_MANIFEST,
            json.dumps({"version": 2, "storageState": state},
                       ensure_ascii=False, separators=(",", ":")),
        )
        for root, dirs, files in os.walk(profile_dir):
            dirs[:] = [
                name for name in dirs
                if _profile_file_allowed(os.path.relpath(os.path.join(root, name), profile_dir))
            ]
            for name in files:
                source_path = os.path.join(root, name)
                relative_path = os.path.relpath(source_path, profile_dir)
                if not _profile_file_allowed(relative_path) or os.path.islink(source_path):
                    continue
                try:
                    archive.write(source_path, "profile/" + relative_path)
                except (FileNotFoundError, PermissionError, OSError):
                    continue
    path = _credential_path(provider)
    _atomic_private_write(path, _fernet().encrypt(buffer.getvalue()))
    return path


def _decrypt_credential_payload(provider):
    credential = store.get_source_provider_credential(provider, include_secret_path=True)
    if not credential or credential.get("state") == "revoked":
        raise ValueError("provider_not_authorized")
    path = credential.get("encrypted_state_path") or ""
    if not path.startswith(CREDENTIAL_ROOT + os.sep) or not os.path.isfile(path):
        raise ValueError("credential_file_missing")
    with open(path, "rb") as handle:
        return _fernet().decrypt(handle.read())


def decrypt_storage_state(provider):
    payload = _decrypt_credential_payload(provider)
    if payload.startswith(b"PK"):
        with zipfile.ZipFile(io.BytesIO(payload), "r") as archive:
            manifest = json.loads(archive.read(PROFILE_MANIFEST).decode("utf-8"))
            return manifest.get("storageState") or {}
    return json.loads(payload.decode("utf-8"))


def restore_browser_profile(provider):
    """Return ``(storage_state, temp_profile_dir)`` for one encrypted credential."""
    payload = _decrypt_credential_payload(provider)
    if not payload.startswith(b"PK"):
        return json.loads(payload.decode("utf-8")), None
    _ensure_private_dirs()
    profile_dir = tempfile.mkdtemp(prefix=".restore-", dir=SESSION_ROOT)
    os.chmod(profile_dir, 0o700)
    try:
        with zipfile.ZipFile(io.BytesIO(payload), "r") as archive:
            total_size = 0
            state = {}
            for member in archive.infolist():
                normalized = member.filename.replace("\\", "/")
                if normalized == PROFILE_MANIFEST:
                    manifest = json.loads(archive.read(member).decode("utf-8"))
                    state = manifest.get("storageState") or {}
                    continue
                if not normalized.startswith("profile/"):
                    continue
                relative_path = normalized[len("profile/"):]
                parts = [part for part in relative_path.split("/") if part]
                if (not parts or ".." in parts
                        or os.path.isabs(relative_path)
                        or member.is_dir()):
                    continue
                total_size += max(0, int(member.file_size or 0))
                if total_size > PROFILE_MAX_UNPACKED_BYTES:
                    raise ValueError("credential_profile_too_large")
                destination = os.path.abspath(os.path.join(profile_dir, *parts))
                if not destination.startswith(os.path.abspath(profile_dir) + os.sep):
                    raise ValueError("invalid_credential_profile_path")
                os.makedirs(os.path.dirname(destination), mode=0o700, exist_ok=True)
                with archive.open(member, "r") as source, open(destination, "wb") as target:
                    shutil.copyfileobj(source, target)
            return state, profile_dir
    except Exception:
        shutil.rmtree(profile_dir, ignore_errors=True)
        raise


async def _capture_browser_state(context):
    """Capture cookies, local/IndexedDB state, and per-origin session storage."""
    try:
        state = await context.storage_state(indexed_db=True)
    except TypeError:
        # Compatibility with older Playwright releases. Production pins a
        # recent version, but an older local bridge can still authorize safely.
        state = await context.storage_state()
    session_storage = {}
    for page in context.pages:
        try:
            origin = await page.evaluate("location.origin")
            values = await page.evaluate(
                "() => Object.fromEntries(Object.entries(sessionStorage))")
            if origin and values:
                session_storage[origin] = values
        except Exception:
            continue
    if session_storage:
        state["_jobradarSessionStorage"] = session_storage
    return state


async def _new_authorized_context(browser, state):
    """Restore an encrypted broker state without passing private extensions to Playwright."""
    browser_state = {
        "cookies": state.get("cookies") or [],
        "origins": state.get("origins") or [],
    }
    context = await browser.new_context(
        storage_state=browser_state,
        locale="zh-CN",
        timezone_id="Asia/Shanghai",
    )
    session_storage = state.get("_jobradarSessionStorage") or {}
    if session_storage:
        serialized = json.dumps(session_storage, ensure_ascii=False).replace(
            "\u2028", "\\u2028").replace("\u2029", "\\u2029")
        await context.add_init_script(
            """(() => {
              const allState = %s;
              const current = allState[location.origin];
              if (!current) return;
              for (const [key, value] of Object.entries(current)) {
                sessionStorage.setItem(key, value);
              }
            })();""" % serialized
        )
    return context


def start(source_id, actor_user_id):
    if cloud_capture_disabled():
        return "cloud_capture_disabled", {
            "runtime": runtime_status(),
            "message": "登录型来源必须由用户 Mac client_sync 抓取并上传快照",
        }
    runtime = runtime_status()
    if not runtime["available"]:
        return "runtime_unavailable", {"runtime": runtime}
    status, session = store.create_source_authorization_session(
        source_id, actor_user_id, config.SOURCE_AUTH_TTL_MINUTES)
    if status != "ok":
        return status, None
    command = [sys.executable, os.path.abspath(__file__), "worker", session["sessionId"]]
    try:
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            start_new_session=True,
        )
    except OSError as exc:
        store.update_source_authorization_session(
            session["sessionId"], "failed", "authorization_worker_start_failed", completed=True)
        store.audit(actor_user_id, "superadmin", "source_authorization_start_failed",
                    detail=f"source={source_id} error={type(exc).__name__}")
        return "worker_start_failed", None
    store.set_source_authorization_worker(session["sessionId"], process.pid)
    store.audit(actor_user_id, "superadmin", "source_authorization_started",
                detail=f"source={source_id} session={session['sessionId'][:12]}")
    return "ok", store.get_source_authorization_session(session["sessionId"])


def _spawn_provider_verification(provider):
    try:
        subprocess.Popen(
            [sys.executable, os.path.abspath(__file__), "verify", provider],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            start_new_session=True,
        )
    except OSError:
        pass


def cancel(session_id, actor_user_id):
    session = store.get_source_authorization_session(session_id)
    if not session:
        return "not_found", None
    if session["status"] not in ("starting", "awaiting_scan"):
        return "not_active", session
    result = store.update_source_authorization_session(
        session_id, "cancelled", "cancelled_by_superadmin", completed=True)
    delete_screenshot(session_id)
    delete_command(session_id)
    store.audit(actor_user_id, "superadmin", "source_authorization_cancelled",
                detail=f"provider={session['provider']} session={session_id[:12]}")
    return "ok", result


def _expires_from_storage(state):
    cookie_expiries = []
    for cookie in state.get("cookies", []):
        try:
            value = float(cookie.get("expires") or 0)
        except (TypeError, ValueError):
            value = 0
        if value > time.time() + 60:
            cookie_expiries.append(value)
    if not cookie_expiries:
        return None
    expiry = datetime.datetime.fromtimestamp(min(cookie_expiries), store.TZ)
    return expiry.strftime("%Y-%m-%dT%H:%M:%S+08:00")


async def _page_access_signal(page):
    try:
        url = (page.url or "").lower()
        title = (await page.title() or "").strip()
        body = (await page.locator("body").inner_text(timeout=5000) or "")[:12000]
        signals = await page.evaluate("""() => ({
          tableCells: document.querySelectorAll('table td,table th,[role="gridcell"]').length,
          canvases: document.querySelectorAll('canvas').length,
          links: document.querySelectorAll('a[href]').length
        })""")
    except Exception:
        return False
    text = (title + "\n" + body).lower()
    login_url = any(marker in url for marker in ("passport", "login", "accounts.", "auth/"))
    login_copy = any(marker in text for marker in LOGIN_MARKERS)
    document_signal = (
        int(signals.get("tableCells") or 0) >= 4
        or (int(signals.get("canvases") or 0) >= 1 and len(body.strip()) >= 120)
        or (len(body.strip()) >= 500 and int(signals.get("links") or 0) >= 2)
    )
    return bool(document_signal and not login_url and not (login_copy and len(body.strip()) < 1200))


async def _visible_input_count(page):
    try:
        fields = page.locator(
            "input[type='tel'], input[type='password'], "
            "input[autocomplete='one-time-code'], input[placeholder*='验证码'], "
            "input[placeholder*='手机号']"
        )
        count = min(await fields.count(), 12)
        visible = 0
        for index in range(count):
            if await fields.nth(index).is_visible(timeout=300):
                visible += 1
        return visible
    except Exception:
        return 0


async def _open_provider_login(page):
    """Reveal the provider-owned QR/sign-in surface without entering credentials.

    Protected document links often show an interstitial with a harmless
    "立即登录" button before rendering the provider's QR code.  The remote
    authorization UI is intentionally screenshot-only, so the broker performs
    this one navigation click for the operator.  It never fills an account,
    password, phone number, SMS code, or consent form.
    """
    if await _visible_input_count(page):
        return page
    labels = re.compile(
        r"^\s*(立即登录|扫码登录|登录后查看|登录)\s*$",
        re.IGNORECASE,
    )
    try:
        candidates = page.locator(
            "button, a, [role='button'], input[type='button'], input[type='submit']"
        ).filter(has_text=labels)
        count = min(await candidates.count(), 8)
        for index in range(count):
            candidate = candidates.nth(index)
            try:
                if not await candidate.is_visible(timeout=500):
                    continue
                await candidate.click(timeout=3000)
                await page.wait_for_timeout(1500)
                pages = page.context.pages
                return pages[-1] if pages else page
            except Exception:
                continue
    except Exception:
        pass
    return page


async def _prefer_feishu_qr(page):
    """Prefer Feishu's official QR surface; phone/SMS remains a fallback."""
    candidates = page.locator(
        "button, a, [role='button'], [aria-label], [title]"
    ).filter(has_text=re.compile(r"(扫码登录|二维码登录|飞书扫码)", re.IGNORECASE))
    try:
        count = min(await candidates.count(), 12)
        for index in range(count):
            candidate = candidates.nth(index)
            if await candidate.is_visible(timeout=400):
                await candidate.click(timeout=2500)
                await page.wait_for_timeout(1200)
                return page
    except Exception:
        pass
    for selector in (
        "[aria-label*='扫码']", "[aria-label*='二维码']",
        "[title*='扫码']", "[title*='二维码']",
    ):
        try:
            candidate = page.locator(selector).first
            if await candidate.is_visible(timeout=400):
                await candidate.click(timeout=2500)
                await page.wait_for_timeout(1200)
                return page
        except Exception:
            continue
    return page


async def _interaction_mode(page, provider):
    if provider != "feishu":
        return "qr"
    return "feishu_sms" if await _visible_input_count(page) else "qr"


async def _fill_first_visible(page, selectors, value):
    for selector in selectors:
        try:
            fields = page.locator(selector)
            count = min(await fields.count(), 8)
            for index in range(count):
                field = fields.nth(index)
                if await field.is_visible(timeout=300):
                    await field.fill(value, timeout=2500)
                    return True
        except Exception:
            continue
    return False


async def _click_first_action(page, labels):
    matcher = re.compile(r"^\s*(%s)\s*$" % "|".join(map(re.escape, labels)))
    try:
        actions = page.locator(
            "button, a, [role='button'], input[type='button'], input[type='submit']"
        ).filter(has_text=matcher)
        count = min(await actions.count(), 12)
        for index in range(count):
            action = actions.nth(index)
            if await action.is_visible(timeout=300):
                await action.click(timeout=2500)
                await page.wait_for_timeout(1000)
                return True
    except Exception:
        pass
    return False


async def _apply_interaction(page, payload):
    kind = payload.get("kind")
    value = payload.get("value") or ""
    if kind == "phone":
        filled = await _fill_first_visible(page, (
            "input[type='tel']", "input[placeholder*='手机号']",
            "input[placeholder*='手机号码']", "input[name*='phone' i]",
        ), value)
        if filled:
            await _click_first_action(
                page, ("获取验证码", "发送验证码", "下一步", "继续"))
        return filled
    if kind == "sms_code":
        filled = await _fill_first_visible(page, (
            "input[autocomplete='one-time-code']", "input[placeholder*='验证码']",
            "input[name*='code' i]",
        ), value)
        if filled:
            await _click_first_action(page, ("登录", "确认", "继续", "下一步"))
        return filled
    return False


def _raw_session(session_id):
    c = store.conn()
    row = c.execute("SELECT * FROM source_authorization_sessions WHERE session_id=?",
                    (session_id,)).fetchone()
    c.close()
    return dict(row) if row else None


async def _authorization_worker(session_id):
    if cloud_capture_disabled():
        row = _raw_session(session_id)
        if row:
            store.update_source_authorization_session(
                session_id, "failed", "cloud_capture_disabled", completed=True)
        return 2

    from playwright.async_api import async_playwright

    row = _raw_session(session_id)
    if not row:
        return 2
    _ensure_private_dirs()
    deadline = datetime.datetime.fromisoformat(row["expires_at"])
    profile_dir = tempfile.mkdtemp(prefix=".authorize-", dir=SESSION_ROOT)
    os.chmod(profile_dir, 0o700)
    context = None
    authorized_state = None
    try:
        async with async_playwright() as playwright:
            launch_args = ["--disable-dev-shm-usage"]
            if hasattr(os, "geteuid") and os.geteuid() == 0:
                launch_args.append("--no-sandbox")
            context = await playwright.chromium.launch_persistent_context(
                profile_dir,
                headless=config.SOURCE_AUTH_HEADLESS,
                args=launch_args,
                viewport={"width": 1280, "height": 800},
                locale="zh-CN",
                timezone_id="Asia/Shanghai",
            )
            page = context.pages[0] if context.pages else await context.new_page()
            await page.goto(row["authorization_url"], wait_until="domcontentloaded", timeout=60000)
            page = await _open_provider_login(page)
            if row["provider"] == "feishu":
                page = await _prefer_feishu_qr(page)
            store.set_source_authorization_interaction(
                session_id, await _interaction_mode(page, row["provider"]))
            store.update_source_authorization_session(session_id, "awaiting_scan")
            stable_access = 0
            next_login_surface_attempt = time.monotonic() + 8
            while datetime.datetime.now(store.TZ) < deadline:
                current = _raw_session(session_id)
                if not current or current["status"] == "cancelled":
                    return 0
                if stable_access == 0 and time.monotonic() >= next_login_surface_attempt:
                    page = await _open_provider_login(page)
                    next_login_surface_attempt = time.monotonic() + 8
                interaction = _consume_interaction(session_id)
                if interaction:
                    await _apply_interaction(page, interaction)
                    store.set_source_authorization_interaction(
                        session_id, await _interaction_mode(page, row["provider"]))
                try:
                    await page.screenshot(path=screenshot_path(session_id), full_page=False)
                except Exception:
                    pass
                if await _page_access_signal(page):
                    stable_access += 1
                else:
                    stable_access = 0
                if stable_access >= 3:
                    authorized_state = await _capture_browser_state(context)
                    break
                await asyncio.sleep(2)
            if context is not None:
                await context.close()
                context = None
            if authorized_state is not None:
                credential_path = encrypt_browser_profile(
                    row["provider"], profile_dir, authorized_state)
                store.save_source_provider_credential(
                    row["provider"], credential_path, _key_fingerprint(),
                    row["started_by"], _expires_from_storage(authorized_state))
                store.update_source_authorization_session(
                    session_id, "authorized", completed=True)
                delete_screenshot(session_id)
                delete_command(session_id)
                store.audit(row["started_by"], "superadmin", "source_authorization_completed",
                            detail=f"provider={row['provider']} source={row['source_id']}")
                _spawn_provider_verification(row["provider"])
                return 0
    except Exception as exc:
        store.update_source_authorization_session(
            session_id, "failed", type(exc).__name__, completed=True)
        delete_screenshot(session_id)
        delete_command(session_id)
        store.audit(row.get("started_by"), "superadmin", "source_authorization_failed",
                    detail=f"provider={row.get('provider')} error={type(exc).__name__}")
        return 1
    finally:
        if context is not None:
            try:
                await context.close()
            except Exception:
                pass
        shutil.rmtree(profile_dir, ignore_errors=True)
    store.update_source_authorization_session(
        session_id, "expired", "authorization_timeout", completed=True)
    delete_screenshot(session_id)
    delete_command(session_id)
    return 1


def _sources_for_provider(provider):
    return [source for source in store.get_source_management_rows()
            if source["provider"] == provider and source["requiresLogin"]
            and source["enabled"] and source.get("sourceUrl")]


async def _verify_provider_async(provider):
    if cloud_capture_disabled():
        return {
            "provider": provider,
            "ok": False,
            "error": "cloud_capture_disabled",
            "runtime": runtime_status(),
        }
    from playwright.async_api import async_playwright
    import document_capture
    import source_monitor
    import tasks

    state, profile_dir = restore_browser_profile(provider)
    sources = _sources_for_provider(provider)
    if not sources:
        if profile_dir:
            shutil.rmtree(profile_dir, ignore_errors=True)
        return {"provider": provider, "ok": True, "checked": 0}
    browser = None
    context = None
    refreshed_state = state
    failed = []
    snapshot_failed = []
    imported = []
    try:
        async with async_playwright() as playwright:
            launch_args = ["--disable-dev-shm-usage"]
            if hasattr(os, "geteuid") and os.geteuid() == 0:
                launch_args.append("--no-sandbox")
            if profile_dir:
                context = await playwright.chromium.launch_persistent_context(
                    profile_dir,
                    headless=config.SOURCE_AUTH_HEADLESS,
                    args=launch_args,
                    locale="zh-CN",
                    timezone_id="Asia/Shanghai",
                )
            else:
                browser = await playwright.chromium.launch(
                    headless=config.SOURCE_AUTH_HEADLESS, args=launch_args)
                context = await _new_authorized_context(browser, state)
            for source in sources:
                page = await context.new_page()
                access_error = ""
                try:
                    captured = await document_capture.capture_authorized_table(
                        page, source, _page_access_signal)
                    if not captured.get("accessible"):
                        failed.append(source["sourceId"])
                        access_error = "login_required"
                        source_monitor.monitor_failure(
                            source, "login_required", "login_required",
                            trigger_kind="authorized_browser")
                    else:
                        store.set_source_access_check(source["sourceId"], True)
                        try:
                            result = source_monitor.monitor_capture(
                                source, captured, actor_user_id=None,
                                trigger_kind="authorized_browser")
                            imported.append({
                                "sourceId": source["sourceId"],
                                "monitorRunId": result["runId"],
                                "publishedSheets": result["publishedSheets"],
                                "quarantinedSheets": result["quarantinedSheets"],
                                "state": result["status"],
                            })
                        except Exception as exc:
                            snapshot_failed.append(source["sourceId"])
                            store.set_source_status(
                                source["sourceId"], "error",
                                "授权可访问，但结构化快照解析失败: " + type(exc).__name__,
                                success=False, capability="cloud_browser")
                            diagnostic = captured.get("diagnostic") or {}
                            store.audit(
                                None, "system", "source_cloud_capture_failed",
                                detail=(
                                    f"source={source['sourceId']} "
                                    f"error={type(exc).__name__} "
                                    f"responses={diagnostic.get('responses', 0)} "
                                    f"chunks={diagnostic.get('tableChunks', 0)}"
                                ),
                            )
                except Exception as exc:
                    failed.append(source["sourceId"])
                    access_error = type(exc).__name__
                finally:
                    if access_error:
                        store.set_source_access_check(
                            source["sourceId"], False, access_error)
                    try:
                        await page.close()
                    except Exception:
                        pass
            if imported:
                tasks.normalize_openings_after_ingest()
            refreshed_state = await _capture_browser_state(context)
            await context.close()
            context = None
            if browser is not None:
                await browser.close()
                browser = None
            if profile_dir:
                encrypt_browser_profile(provider, profile_dir, refreshed_state)
    finally:
        if context is not None:
            try:
                await context.close()
            except Exception:
                pass
        if browser is not None:
            try:
                await browser.close()
            except Exception:
                pass
        if profile_dir:
            shutil.rmtree(profile_dir, ignore_errors=True)
    ok = not failed
    store.verify_source_provider_credential(
        provider, ok, "" if ok else "login_required:" + ",".join(failed))
    return {
        "provider": provider,
        "ok": ok,
        "checked": len(sources),
        "failed": failed,
        "snapshotFailed": snapshot_failed,
        "imported": imported,
    }


def verify_provider(provider):
    if provider not in PROVIDERS:
        return {"provider": provider, "ok": False, "error": "unsupported_provider"}
    if cloud_capture_disabled():
        return {"provider": provider, "ok": False,
                "error": "cloud_capture_disabled", "runtime": runtime_status()}
    runtime = runtime_status()
    if not runtime["available"]:
        return {"provider": provider, "ok": False, "error": "runtime_unavailable",
                "runtime": runtime}
    try:
        return asyncio.run(_verify_provider_async(provider))
    except Exception as exc:
        store.verify_source_provider_credential(provider, False, type(exc).__name__)
        return {"provider": provider, "ok": False, "error": type(exc).__name__}


def verify_all():
    return {
        "providers": [verify_provider(provider) for provider in PROVIDERS],
        "sourceCount": sum(len(_sources_for_provider(provider)) for provider in PROVIDERS),
    }


def _public_browser_sources(source_ids=None):
    requested = {str(source_id) for source_id in (source_ids or []) if str(source_id)}
    return [
        source for source in store.get_source_management_rows()
        if source.get("publicBrowserCapture")
        and source.get("enabled")
        and (not requested or source["sourceId"] in requested)
    ]


def public_capture_runtime_status():
    missing = []
    if importlib.util.find_spec("playwright") is None:
        missing.append("playwright")
    executable = config.SOURCE_BROWSER_EXECUTABLE
    if executable and not os.path.isfile(executable):
        missing.append("SOURCE_BROWSER_EXECUTABLE")
    return {
        "available": not missing,
        "missing": missing,
        "mode": "anonymous_public_browser",
        "storesPasswords": False,
        "storesEncryptedSession": False,
    }


async def _capture_public_sources_async(source_ids=None):
    from playwright.async_api import async_playwright
    import document_capture
    import source_monitor
    import tasks

    sources = _public_browser_sources(source_ids)
    report = {
        "ok": True,
        "checked": 0,
        "imported": [],
        "failed": [],
        "runtime": public_capture_runtime_status(),
    }
    if not sources:
        return report
    browser = None
    context = None
    try:
        async with async_playwright() as playwright:
            launch_args = ["--disable-dev-shm-usage"]
            if hasattr(os, "geteuid") and os.geteuid() == 0:
                launch_args.append("--no-sandbox")
            launch_options = {
                "headless": config.SOURCE_AUTH_HEADLESS,
                "args": launch_args,
            }
            if config.SOURCE_BROWSER_EXECUTABLE:
                launch_options["executable_path"] = config.SOURCE_BROWSER_EXECUTABLE
            browser = await playwright.chromium.launch(**launch_options)
            context = await browser.new_context(
                locale="zh-CN", timezone_id="Asia/Shanghai",
                viewport={"width": 1440, "height": 900},
            )
            for source in sources:
                report["checked"] += 1
                page = await context.new_page()
                try:
                    captured = await document_capture.capture_authorized_table(
                        page, source, _page_access_signal)
                    if not captured.get("accessible"):
                        store.set_source_access_check(
                            source["sourceId"], False,
                            captured.get("diagnostic") or "public_page_unavailable")
                        source_monitor.monitor_failure(
                            source, "unavailable", "public_page_unavailable",
                            trigger_kind="public_browser")
                        report["failed"].append({
                            "sourceId": source["sourceId"],
                            "error": "public_page_unavailable",
                        })
                        continue
                    store.set_source_access_check(source["sourceId"], True)
                    result = source_monitor.monitor_capture(
                        source, captured, actor_user_id=None,
                        trigger_kind="public_browser")
                    report["imported"].append({
                        "sourceId": source["sourceId"],
                        "monitorRunId": result["runId"],
                        "publishedSheets": result["publishedSheets"],
                        "quarantinedSheets": result["quarantinedSheets"],
                        "state": result["status"],
                        "diagnostic": captured.get("diagnostic") or {},
                    })
                except Exception as exc:
                    store.set_source_access_check(
                        source["sourceId"], False, type(exc).__name__)
                    store.set_source_status(
                        source["sourceId"], "error",
                        "公开浏览器采集失败: " + type(exc).__name__,
                        success=False, capability="public_browser")
                    report["failed"].append({
                        "sourceId": source["sourceId"],
                        "error": type(exc).__name__,
                    })
                finally:
                    await page.close()
            if report["imported"]:
                report["normalization"] = tasks.normalize_openings_after_ingest()
            await context.close()
            context = None
            await browser.close()
            browser = None
    finally:
        if context is not None:
            try:
                await context.close()
            except Exception:
                pass
        if browser is not None:
            try:
                await browser.close()
            except Exception:
                pass
    report["ok"] = not report["failed"]
    return report


def capture_public_sources(source_ids=None):
    runtime = public_capture_runtime_status()
    if not runtime["available"]:
        return {
            "ok": False, "checked": 0, "imported": [], "failed": [],
            "error": "runtime_unavailable", "runtime": runtime,
        }
    try:
        return asyncio.run(_capture_public_sources_async(source_ids))
    except Exception as exc:
        return {
            "ok": False, "checked": 0, "imported": [], "failed": [],
            "error": type(exc).__name__, "runtime": runtime,
        }


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    worker = sub.add_parser("worker")
    worker.add_argument("session_id")
    verify = sub.add_parser("verify")
    verify.add_argument("provider", choices=PROVIDERS + ("all",))
    public_capture = sub.add_parser("capture-public")
    public_capture.add_argument("source_id", nargs="*")
    args = parser.parse_args()
    store.init_db()
    if args.command == "worker":
        raise SystemExit(asyncio.run(_authorization_worker(args.session_id)))
    if args.command == "capture-public":
        print(json.dumps(
            capture_public_sources(args.source_id), ensure_ascii=False))
        return
    result = verify_all() if args.provider == "all" else verify_provider(args.provider)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
