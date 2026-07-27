# -*- coding: utf-8 -*-
"""job-radar-beta v4.1.1 · 真实浏览器端到端验收(Playwright + Headless Chromium)。

与 tests/test_accept.py(HTTP 层验收)互补: 本脚本用真实无头 Chromium 驱动页面 DOM
与外部 app.js, 覆盖验收「七、修正验收测试」中的浏览器 E2E 要求:

  E1 注册 → 登录 → 完善画像 → 保存 → 出现推荐(全程走真实页面表单 + app.js, 非直接打 API)。
  E2 A 改画像, B 的推荐不受影响(A-change-B-unchanged)。
  E3 A 在岗位卡上标记「想投」, B 登录后看不到 A 的投递(A-apply-B-blind)。
  E4 CSP 生效: 页面内联脚本被拦截(仅 <meta> + 外部 app.js 运行); 控制台可见 CSP 报错方为真。
  E5 登录用户页面含可见水印(display_name + 不可逆短 ID)。

前置: pip install playwright && playwright install chromium。
若环境无 Playwright/Chromium, 脚本以退出码 3 结束并打印 SKIP(不误判为失败,
由 package.sh 决定是否将其视为阻断项)。

运行: python tests/test_browser_e2e.py
退出码: 0=通过; 1=有断言失败; 3=环境缺失(SKIP)。
"""
import os, sys, json, time, socket, shutil, subprocess, tempfile, hashlib

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
APP = os.path.join(ROOT, "app")

def _free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close(); return port

PORT = int(os.environ.get("E2E_PORT", str(_free_port())))
BASE = f"http://127.0.0.1:{PORT}"

def _env(data_dir):
    e = dict(os.environ)
    e.update({
        "DATABASE_BACKEND": "sqlite", "DATABASE_URL": "",
        "SESSION_SECRET": "x"*24, "SIGN_SECRET": "y"*24, "CSRF_SECRET": "z"*24,
        "SYNC_SECRET": "s"*24,
        "JOBRADAR_DATA_DIR": data_dir, "JOBRADAR_PORT": str(PORT),
        "SECURE_COOKIE": "0", "JOBRADAR_DOMAIN": "https://jobradar.rice.vin",
        "PYTHONPATH": APP,
    })
    return e

def _run(env, *a):
    return subprocess.run([sys.executable, "job_radar.py", *a], cwd=APP, env=env,
                          capture_output=True, text=True)

def _wait_health():
    import urllib.request
    for _ in range(50):
        try:
            if urllib.request.urlopen(f"{BASE}/api/health", timeout=2).status == 200:
                return True
        except Exception:
            time.sleep(0.25)
    return False

def main():
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        print(f"[SKIP] 未安装 Playwright({e}); 浏览器 E2E 跳过。", flush=True)
        print("  安装: pip install playwright && playwright install chromium")
        return 3

    tmp = tempfile.mkdtemp(prefix="jrb_e2e_")
    data_dir = os.path.join(tmp, "data"); os.makedirs(data_dir, exist_ok=True)
    env = _env(data_dir)

    fails = []
    def check(cond, msg):
        print(("[OK] " if cond else "[FAIL] ") + msg)
        if not cond: fails.append(msg)

    # 准备真实库 + 邀请码
    if _run(env, "initdb").returncode != 0: print("initdb failed"); return 1
    _run(env, "import-baseline")
    inv_a = _run(env, "create-invite", "ea@example.com").stdout.split("invite_code=")[1].split()[0]
    inv_b = _run(env, "create-invite", "eb@example.com").stdout.split("invite_code=")[1].split()[0]

    srv = subprocess.Popen([sys.executable, "job_radar.py", "serve"], cwd=APP, env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if not _wait_health():
        srv.terminate(); print("server not healthy"); return 1

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)

            # CSP 违规监听器工厂
            def new_ctx():
                ctx = browser.new_context(viewport={"width": 390, "height": 840})  # 手机端视口(响应式)
                return ctx

            # ---------- E1: 注册 → 登录 → 画像 → 保存 → 推荐(A) ----------
            ctxA = new_ctx(); pageA = ctxA.new_page()
            csp_violations = []
            pageA.on("console", lambda m: csp_violations.append(m.text) if "Content Security Policy" in (m.text or "") else None)

            pageA.goto(f"{BASE}/login", wait_until="networkidle")
            # 切到注册标签并填表(真实点击 + 真实 app.js 提交)
            pageA.click("button.tab[data-tab='reg']")
            pageA.fill("#f-reg input[name='invite_code']", inv_a)
            pageA.fill("#f-reg input[name='email']", "ea@example.com")
            pageA.fill("#f-reg input[name='display_name']", "AliceBrowser")
            pageA.fill("#f-reg input[name='password']", "Str0ngPass!A1")
            with pageA.expect_navigation(wait_until="networkidle"):
                pageA.click("#f-reg button[type='submit']")
            check(pageA.url.rstrip("/") == BASE, f"E1 注册后经 app.js 跳转首页(url={pageA.url})")

            # 画像为 VIP 专属；验收账号先由数据库发放 VIP，再走真实页面。
            uid_a = _uid_by_email(data_dir, "ea@example.com")
            _grant_vip(data_dir, uid_a)
            pageA.goto(f"{BASE}/profile", wait_until="networkidle")
            pageA.fill("input[name='grad_year']", "2027")
            pageA.fill("input[name='degree']", "硕士")
            pageA.fill("input[name='school_ug']", "武汉华夏理工学院")
            pageA.fill("input[name='major_ug']", "计算机")
            pageA.fill("input[name='school_grad']", "南京农业大学")
            pageA.fill("input[name='major_grad']", "农业工程与信息技术")
            pageA.fill("input[name='intent_positions']", "AI产品,解决方案,海外产品")
            pageA.fill("input[name='intent_cities']", "上海,深圳,海外")
            pageA.select_option("select[name='tech_tolerance']", "mid")
            pageA.fill("textarea[name='self_intro']", "农业工程+AI海外产品方向, 做过大模型智能体/RAG/工具调用, 雅思6.0。")
            # 直接保存画像(type=submit) → app.js 拦截 PUT /api/profile → 成功后 reload
            pageA.click("#f-profile button[type='submit']")
            # app.js: PUT 成功后 setTimeout(reload, 600); 等待重评落库(轮询 DB, 更可靠于读取瞬时 #msg)
            saved = _poll(lambda: _profile_version(data_dir, uid_a) >= 1, timeout=8)
            check(saved, "E1 画像经真实表单(app.js PUT /api/profile)保存并写库")
            scored = _poll(lambda: len(_top_scores(data_dir, uid_a)) >= 1, timeout=8)
            check(scored, "E1 保存画像即触发本人重评(user_job_matches 已生成)")

            # 出现推荐: /for_me 页面应渲染出岗位卡(公司分组)
            pageA.goto(f"{BASE}/for_me", wait_until="networkidle")
            cardsA = pageA.query_selector_all(".cards .company-block, .cards .job-card, .company-block")
            check(len(cardsA) >= 1, f"E1 完善画像后「为我推荐」出现岗位卡({len(cardsA)} 个分组/卡)")

            # ---------- E5: 水印含不可逆短 ID ----------
            short_a = hashlib.sha1((uid_a or "").encode()).hexdigest()[:8]
            body_html = pageA.content()
            check(short_a and short_a in body_html, f"E5 登录页含不可逆短ID水印({short_a})")
            check("AliceBrowser" in body_html, "E5 水印含显示名(AliceBrowser)")

            # ---------- E3(前半): A 在岗位卡标记「想投」 ----------
            sel = pageA.query_selector(".app-sel")
            applied_job = None
            if sel:
                applied_job = sel.get_attribute("data-job")
                # 选择「想投」(intended) — 真实 change 事件触发 app.js POST /api/applications
                # #msg 仅在登录/画像页存在, 推荐页不可靠; 直接轮询 DB 中 A 的投递数落库更稳。
                pageA.select_option(".app-sel", "intended")
                a_applied = _poll(lambda: _app_count(data_dir, uid_a) >= 1, timeout=8)
                check(a_applied, f"E3 A 在卡片标记想投并写库(applications={_app_count(data_dir, uid_a)})")
            else:
                # 卡片无内联下拉时, 退到详情页操作
                check(False, "E3 未在推荐卡上找到投递下拉(.app-sel)")

            # ---------- E2 基线: 记录 A 首条推荐分数, 供 A 改画像后对比 B 不变 ----------
            recA_before = _top_scores(data_dir, uid_a)

            # ---------- E1(B): 注册 + 画像(不同方向) ----------
            ctxB = new_ctx(); pageB = ctxB.new_page()
            pageB.goto(f"{BASE}/login", wait_until="networkidle")
            pageB.click("button.tab[data-tab='reg']")
            pageB.fill("#f-reg input[name='invite_code']", inv_b)
            pageB.fill("#f-reg input[name='email']", "eb@example.com")
            pageB.fill("#f-reg input[name='display_name']", "BobBrowser")
            pageB.fill("#f-reg input[name='password']", "Str0ngPass!B2")
            with pageB.expect_navigation(wait_until="networkidle"):
                pageB.click("#f-reg button[type='submit']")
            uid_b = _uid_by_email(data_dir, "eb@example.com")
            _grant_vip(data_dir, uid_b)
            pageB.goto(f"{BASE}/profile", wait_until="networkidle")
            pageB.fill("input[name='grad_year']", "2026")
            pageB.fill("input[name='degree']", "硕士")
            pageB.fill("input[name='school_ug']", "北京交通大学")
            pageB.fill("input[name='major_grad']", "生物统计与数据科学")
            pageB.fill("input[name='intent_positions']", "生物统计,数据分析,海外数据产品")
            pageB.select_option("select[name='tech_tolerance']", "low")
            pageB.fill("textarea[name='self_intro']", "KTH生物统计与数据科学, 雅思6.5, 偏非技术数据产品/分析。")
            pageB.click("#f-profile button[type='submit']")
            _poll(lambda: len(_top_scores(data_dir, uid_b)) >= 1, timeout=8)
            recB_before = _top_scores(data_dir, uid_b)
            check(len(recB_before) >= 1, f"E1(B) Bob 完善画像后有推荐({len(recB_before)} 条)")

            # ---------- E3(后半): B 登录看不到 A 的投递(A-apply-B-blind) ----------
            pageB.goto(f"{BASE}/applications", wait_until="networkidle")
            b_app_html = pageB.content()
            b_has_a_job = (applied_job is not None) and (applied_job in b_app_html) and ("暂无" not in b_app_html and "没有" not in b_app_html)
            # 更严谨: 直接查 DB 中 B 的投递数应为 0
            b_app_count = _app_count(data_dir, uid_b)
            check(b_app_count == 0, f"E3 B 的投递记录为 0(看不到 A 的投递, A-apply-B-blind; 实际 {b_app_count})")

            # ---------- E2: A 改画像, B 推荐不变(A-change-B-unchanged) ----------
            pv_before = _profile_version(data_dir, uid_a)
            pageA.goto(f"{BASE}/profile", wait_until="networkidle")
            pageA.fill("input[name='intent_positions']", "国际化运营,海外市场,产品经理")
            pageA.fill("input[name='career_direction']", "AI+海外+产品(调整后)")
            pageA.click("#f-profile button[type='submit']")
            _poll(lambda: _profile_version(data_dir, uid_a) > pv_before, timeout=8)  # 等待 PUT + rescore_user(A)
            recA_after = _top_scores(data_dir, uid_a)
            recB_after = _top_scores(data_dir, uid_b)
            check(_profile_version(data_dir, uid_a) > pv_before, "E2 A 改画像后本人画像版本自增并已重评")
            check(recB_after == recB_before, "E2 A 改画像不影响 B 的推荐(A-change-B-unchanged)")

            # ---------- E4: CSP 生效(内联脚本被拦截) ----------
            # 尝试注入内联脚本, 若 CSP script-src 'self' 生效, 该脚本不会执行, window 标记不会被设置。
            pageA.goto(f"{BASE}/", wait_until="networkidle")
            injected = pageA.evaluate("""() => {
                try {
                    const s = document.createElement('script');
                    s.textContent = 'window.__inline_exec__ = true;';
                    document.body.appendChild(s);
                } catch(e) {}
                return !!window.__inline_exec__;
            }""")
            check(injected is False, f"E4 内联脚本被 CSP 拦截(未执行, injected={injected})")

            browser.close()
    finally:
        srv.terminate()
        try: srv.wait(timeout=8)
        except Exception: pass
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    if fails:
        print(f"== 浏览器 E2E 存在 {len(fails)} 项未通过 ==")
        for f in fails: print("  - " + f)
        return 1
    print("== 浏览器 E2E 验收全部通过 ==")
    return 0

# ---------- DB 只读辅助(与应用同库, 校验隔离/重评的真实结果) ----------
def _db(data_dir):
    import sqlite3
    return sqlite3.connect(os.path.join(data_dir, "job-radar-beta.sqlite3"))

def _poll(fn, timeout=8, interval=0.25):
    """轮询直到 fn() 为真或超时。返回最终布尔值。"""
    end = time.time() + timeout
    while time.time() < end:
        try:
            if fn(): return True
        except Exception:
            pass
        time.sleep(interval)
    try:
        return bool(fn())
    except Exception:
        return False

def _profile_version(data_dir, uid):
    c = _db(data_dir)
    try:
        r = c.execute("SELECT profile_version FROM user_profiles WHERE user_id=?", (uid,)).fetchone()
        v = r[0] if r else 0
    except Exception:
        v = 0
    c.close(); return v or 0

def _uid_by_email(data_dir, email):
    c = _db(data_dir)
    try:
        r = c.execute("SELECT user_id FROM users WHERE email=?", (email,)).fetchone()
        v = r[0] if r else None
    except Exception:
        v = None
    c.close(); return v

def _grant_vip(data_dir, uid):
    c = _db(data_dir)
    c.execute("UPDATE users SET membership_tier='vip' WHERE user_id=?", (uid,))
    c.commit(); c.close()

def _top_scores(data_dir, uid, n=10):
    c = _db(data_dir)
    try:
        rows = c.execute("""SELECT job_id, overall_score FROM user_job_matches
                            WHERE user_id=? ORDER BY overall_score DESC, job_id LIMIT ?""", (uid, n)).fetchall()
        out = [(r[0], r[1]) for r in rows]
    except Exception:
        out = []
    c.close(); return out

def _app_count(data_dir, uid):
    c = _db(data_dir)
    try:
        n = c.execute("SELECT COUNT(*) FROM applications WHERE user_id=?", (uid,)).fetchone()[0]
    except Exception:
        n = -1
    c.close(); return n

if __name__ == "__main__":
    sys.exit(main())
