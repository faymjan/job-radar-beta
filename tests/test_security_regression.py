# -*- coding: utf-8 -*-
"""job-radar-beta v4.2.1 · 真实 HTTP 安全回归(Codex 复核 4 项阻断修复)。

启动真实 HTTP 服务子进程, 发送真实请求验证:
  1. 读取限流真实计数(rate_record 消费): /api/jobs /api/job/* 超限 → 429
  2. HTML 分页和岗位详情同样触发 429
  3. 不允许通过修改 page 参数绕过限流
  4. 伪造 X-Forwarded-For 不能改变限流身份(key=uid)
  5. /robots.txt 未登录返回 200(不跳转)
  6. 隐私缓存响应头(Cache-Control/Pragma/X-Robots-Tag)
  7. /api/health /api/meta 最小化(不返回敏感内部状态)

纪律: 不预插 rate_limits 记录冒充限流; 全部真实 HTTP 请求触发真实计数。
运行: python tests/test_security_regression.py
退出码非 0 = 验收未通过。
"""
import base64, hashlib, hmac, os, sys, json, time, shutil, subprocess, urllib.request, urllib.error, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
APP = os.path.join(ROOT, "app")
PORT = int(os.environ.get("TEST_SEC_PORT", "38199"))
BASE = f"http://127.0.0.1:{PORT}"
TEST_SIGN_SECRET = "y" * 24
SECURITY_FIXTURE_RECORDS = 256

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None
_opener = urllib.request.build_opener(_NoRedirect)

def prepare_security_baseline(tmp_dir):
    """Keep this HTTP-security fixture representative but deliberately small.

    The full 13,732-record import is separately guarded by
    ``tests/test_accept.py --full-baseline``.  This suite exercises request
    security, not source-volume behavior, and needs a deterministic public
    job catalogue without a second quadratic SQLite import.
    """
    source_path = os.path.join(APP, "baseline_jobs.json")
    target_path = os.path.join(tmp_dir, "security-baseline.json")
    with open(source_path, encoding="utf-8") as handle:
        payload = json.load(handle)
    rows = payload.get("jobs", []) if isinstance(payload, dict) else payload
    selected = rows[:SECURITY_FIXTURE_RECORDS]
    if not selected:
        raise RuntimeError("security fixture source baseline is empty")
    with open(target_path, "w", encoding="utf-8") as handle:
        if isinstance(payload, dict):
            payload = dict(payload)
            payload["jobs"] = selected
            payload["count"] = len(selected)
        else:
            payload = selected
        json.dump(payload, handle, ensure_ascii=False)
    return target_path, len(selected)


def start_server(data_dir, db_path, baseline_path):
    env = dict(os.environ)
    env.update({
        "DATABASE_BACKEND": "sqlite", "DATABASE_URL": "",
        "SESSION_SECRET": "x"*24, "SIGN_SECRET": TEST_SIGN_SECRET, "CSRF_SECRET": "z"*24,
        "SYNC_SECRET": "s"*24,
        "JOBRADAR_DATA_DIR": data_dir, "JOBRADAR_PORT": str(PORT),
        "JOBRADAR_BASELINE_PATH": baseline_path,
        "SECURE_COOKIE": "0", "JOBRADAR_ENVIRONMENT": "development",
        "REGISTRATION_MODE": "invite",
        "JOBRADAR_DOMAIN": "https://jobradar.rice.vin",
        "JOBRADAR_RECONCILE_MODE": "0",
        "PYTHONPATH": APP,
    })
    p = subprocess.Popen([sys.executable, "job_radar.py", "serve"],
                         cwd=APP, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    # 首次启动会自动导入 1.3 万条真实基线，慢速磁盘上可能超过 10 秒。
    # 这里等待服务真正就绪，避免把基线导入时间误报成安全回归失败。
    for _ in range(120):
        if p.poll() is not None:
            output = p.stdout.read().decode(errors="replace") if p.stdout else ""
            raise RuntimeError(f"server exited before health check: {output[-2000:]}")
        try:
            r = urllib.request.urlopen(f"{BASE}/api/health", timeout=2)
            if r.status == 200:
                return p
        except Exception:
            time.sleep(0.25)
    p.terminate()
    output = p.stdout.read().decode(errors="replace") if p.stdout else ""
    raise RuntimeError(f"server did not become healthy: {output[-2000:]}")

def req(method, path, body=None, cookie=None, csrf=None, headers=None):
    url = BASE + path
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(url, data=data, method=method)
    if cookie: r.add_header("Cookie", cookie)
    if csrf: r.add_header("X-CSRF-Token", csrf)
    if data is not None: r.add_header("Content-Type", "application/json")
    if headers:
        for k, v in headers.items(): r.add_header(k, v)
    try:
        resp = _opener.open(r, timeout=30)
        raw = resp.read().decode()
        try: payload = json.loads(raw) if raw else {}
        except Exception: payload = {}
        return resp.status, payload, resp
    except urllib.error.HTTPError as e:
        try: payload = json.loads(e.read().decode())
        except Exception: payload = {}
        return e.code, payload, e

def login_get_cookie(email, pwd):
    reqo = urllib.request.Request(f"{BASE}/api/login", data=json.dumps({"email":email,"password":pwd}).encode(),
                                  method="POST", headers={"Content-Type":"application/json"})
    resp = urllib.request.urlopen(reqo, timeout=30)
    sc = resp.headers.get("Set-Cookie","")
    sid = sc.split("sid=")[1].split(";")[0]
    body = json.loads(resp.read().decode())
    return f"sid={sid}", body.get("csrf_token","")

def _first_job_id(app_dir, data_dir):
    import sqlite3
    db = os.path.join(data_dir, "job-radar-beta.sqlite3")
    try:
        c = sqlite3.connect(db)
        r = c.execute("SELECT job_id FROM jobs LIMIT 1").fetchone()
        v = r[0] if r else None
        c.close()
    except Exception:
        v = None
    return v

def _public_job_reference(job_id):
    payload = ("job\x00" + str(job_id)).encode("utf-8")
    digest = hmac.new(TEST_SIGN_SECRET.encode("utf-8"), payload, hashlib.sha256).digest()[:20]
    token = base64.b32encode(digest).decode("ascii").rstrip("=").lower()
    return "job-public-" + token

def main():
    tmp = tempfile.mkdtemp(prefix="jobradar-sec-")
    data_dir = os.path.join(tmp, "data")
    os.makedirs(data_dir, exist_ok=True)
    db_path = os.path.join(data_dir, "job-radar-beta.sqlite3")
    baseline_path, fixture_count = prepare_security_baseline(tmp)
    print(f"[SECURITY_FIXTURE] records={fixture_count}")

    env = dict(os.environ)
    env.update({"DATABASE_BACKEND":"sqlite","DATABASE_URL":"",
                "SESSION_SECRET":"x"*24,"SIGN_SECRET":TEST_SIGN_SECRET,"CSRF_SECRET":"z"*24,"SYNC_SECRET":"s"*24,
                "JOBRADAR_DATA_DIR":data_dir,"JOBRADAR_BASELINE_PATH":baseline_path,
                "SECURE_COOKIE":"0","JOBRADAR_ENVIRONMENT":"development",
                "JOBRADAR_RECONCILE_MODE":"0","PYTHONPATH":APP})
    def run(*a):
        return subprocess.run([sys.executable,"job_radar.py",*a], cwd=APP, env=env,
                               capture_output=True, text=True)

    fails = []
    def check(cond, msg):
        if cond: print(f"[OK] {msg}")
        else:
            print(f"[FAIL] {msg}")
            fails.append(msg)

    # ---------- 初始化数据库 + 导入基线 ----------
    run("initdb")
    run("import-baseline")
    real_job_id = _first_job_id(APP, data_dir)
    check(bool(real_job_id), f"取到真实 job_id 用于详情测试({real_job_id})")
    fallback_job_reference = _public_job_reference(real_job_id) if real_job_id else ""
    inv = run("create-invite","sec@example.com").stdout.split("invite_code=")[1].split()[0]

    p = start_server(data_dir, db_path, baseline_path)
    try:
        # ===== 5. /robots.txt 未登录返回 200 =====
        r = urllib.request.urlopen(f"{BASE}/robots.txt", timeout=5)
        body = r.read().decode()
        check(r.status == 200, f"/robots.txt 未登录返回 200 (status={r.status})")
        check("User-agent: *" in body and "Disallow: /" in body, f"/robots.txt 内容正确")

        # ===== 7. /api/health 最小化 =====
        st, h, _ = req("GET","/api/health")
        check(st == 200 and h.get("ok") is True, f"/api/health=200 + ok (mode={h.get('mode')})")
        check("sqlite_rw" not in h, "/api/health 不返回 sqlite_rw")
        check("deepseek_configured" not in h, "/api/health 不返回 deepseek_configured")
        check("deploy_kind" not in h, "/api/health 不返回 deploy_kind")
        check("db" not in h, "/api/health 不返回 db 路径")

        # ===== 7. /api/meta 最小化 =====
        st, m, _ = req("GET","/api/meta")
        check(st == 200, f"/api/meta=200")
        check("deepseek_configured" not in m, "/api/meta 不返回 deepseek_configured")

        # ===== 6. 隐私缓存响应头 =====
        # JSON 动态响应
        st, _, resp = req("GET","/api/health")
        cc = resp.headers.get("Cache-Control","")
        pragma = resp.headers.get("Pragma","")
        xrobots = resp.headers.get("X-Robots-Tag","")
        check("private" in cc and "no-store" in cc, f"JSON Cache-Control: private, no-store (实际 '{cc}')")
        check("no-cache" in pragma, f"JSON Pragma: no-cache (实际 '{pragma}')")
        check("noindex" in xrobots, f"JSON X-Robots-Tag 含 noindex (实际 '{xrobots}')")
        # HTML 动态响应
        r = urllib.request.urlopen(f"{BASE}/login", timeout=5)
        cc_h = r.headers.get("Cache-Control","")
        pragma_h = r.headers.get("Pragma","")
        xrobots_h = r.headers.get("X-Robots-Tag","")
        check("private" in cc_h and "no-store" in cc_h, f"HTML Cache-Control: private, no-store (实际 '{cc_h}')")
        check("no-cache" in pragma_h, f"HTML Pragma: no-cache (实际 '{pragma_h}')")
        check("noindex" in xrobots_h, f"HTML X-Robots-Tag 含 noindex (实际 '{xrobots_h}')")
        # 静态资源保留普通缓存(无 no-store)
        r = urllib.request.urlopen(f"{BASE}/static/style.css", timeout=5)
        cc_s = r.headers.get("Cache-Control","")
        check("no-store" not in cc_s, f"静态 CSS 保留普通缓存 (实际 '{cc_s}')")

        # ===== 注册 + 登录 =====
        st, reg, _ = req("POST","/api/register",{"invite_code":inv,"email":"sec@example.com",
                       "display_name":"SecTest","password":"Str0ngPass!1"})
        check(reg.get("ok"), f"注册成功 (status={st})")
        cookie, csrf = login_get_cookie("sec@example.com","Str0ngPass!1")
        check(bool(cookie), "登录成功获取 cookie")

        # ===== 1. /api/jobs 连续读取超限 → 429 =====
        # Detail targets must come from the actual public opportunity scope.
        # A raw first row in ``jobs`` can be a parent collection and is rightly
        # unavailable to ordinary users, even when its HMAC reference is valid.
        st, public_catalog, _ = req(
            "GET", "/api/v2/jobs?pageSize=1&includeCatalogStats=0"
            "&includeVisibilityLedger=0", cookie=cookie)
        job_id = (public_catalog.get("items", [{}])[0].get("job_id")
                  if public_catalog.get("items") else fallback_job_reference)
        check(st == 200 and str(job_id).startswith("job-public-"),
              "详情测试从公开岗位库取得不可逆引用")

        # api_jobs 限制: 40/60s; _rate 每次允许后消费 1 次
        # 再读取保留的旧列表端点，确认它仍共享同一个读取桶。
        st, j1, _ = req("GET","/api/jobs?tab=all&page_size=1", cookie=cookie)
        check(st == 200, f"首次 /api/jobs 成功 (status={st})")

        # 继续读取直到接近上限(已消耗 1 次, 再读 38 次到达 39)
        hit_429 = False
        for i in range(50):
            st, _, _ = req("GET", f"/api/jobs?tab=all&page=1&page_size=1", cookie=cookie)
            if st == 429:
                hit_429 = True
                break
        check(hit_429, f"/api/jobs 连续读取最终触发 429 (共 {i+1} 次后)")

        # ===== 3. 修改 page 参数不能绕过 =====
        st, _, _ = req("GET", f"/api/jobs?tab=all&page=999&page_size=1", cookie=cookie)
        check(st == 429, f"修改 page=999 不能绕过限流 (status={st})")
        st, _, _ = req("GET", f"/api/jobs?tab=all&page=1&page_size=50", cookie=cookie)
        check(st == 429, f"修改 page_size=50 不能绕过限流 (status={st})")

        # ===== 4. 伪造 XFF 不能改变限流身份 =====
        # 读取端点限流 key=uid, 伪造 XFF 不影响 uid
        st, _, _ = req("GET","/api/jobs?tab=all", cookie=cookie, headers={"X-Forwarded-For":"1.2.3.4"})
        check(st == 429, f"伪造 XFF=1.2.3.4 不能绕过限流 (status={st})")
        st, _, _ = req("GET","/api/jobs?tab=all", cookie=cookie, headers={"X-Forwarded-For":"5.6.7.8"})
        check(st == 429, f"伪造不同 XFF=5.6.7.8 仍被限流 (status={st})")

        # ===== 2. HTML /jobs 同样触发 429(共用 api_jobs bucket) =====
        r = urllib.request.Request(f"{BASE}/jobs", headers={"Cookie":cookie})
        try:
            resp_h = _opener.open(r, timeout=10)
            st_html = resp_h.status
        except urllib.error.HTTPError as e:
            st_html = e.code
        check(st_html == 429, f"HTML /jobs 共用 api_jobs bucket 触发 429 (status={st_html})")

        # ===== 1b. /api/job/* 连续读取超限 → 429 =====
        # api_job_detail 限制: 60/60s; 用新服务实例避免 api_jobs 429 干扰
        # 注意: api_job_detail 是独立 bucket, 不受 api_jobs 429 影响
        hit_429_detail = False
        for i in range(70):
            st, _, _ = req("GET", f"/api/job/{job_id}", cookie=cookie)
            if st == 429:
                hit_429_detail = True
                break
        check(hit_429_detail, f"/api/job/* 连续读取最终触发 429 (共 {i+1} 次后)")

        # ===== 2b. HTML /job/* 同样触发 429 =====
        r = urllib.request.Request(f"{BASE}/job/{job_id}", headers={"Cookie":cookie})
        try:
            resp_h = _opener.open(r, timeout=10)
            st_html2 = resp_h.status
        except urllib.error.HTTPError as e:
            st_html2 = e.code
        check(st_html2 == 429, f"HTML /job/* 共用 api_job_detail bucket 触发 429 (status={st_html2})")

    finally:
        p.terminate(); p.wait(timeout=10)
        shutil.rmtree(tmp, ignore_errors=True)

    if fails:
        print(f"\n== 安全回归存在 {len(fails)} 项未通过 ==")
        for f in fails: print(f"  - {f}")
        sys.exit(1)
    print("\n== 真实 HTTP 安全回归全部通过 ==")

if __name__ == "__main__":
    main()
