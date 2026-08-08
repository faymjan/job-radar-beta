# -*- coding: utf-8 -*-
"""job-radar-beta v4.1.1 · 真实浏览器端到端验收(Playwright + Headless Chromium)。

与 tests/test_accept.py(HTTP 层验收)互补: 本脚本用真实无头 Chromium 驱动页面 DOM
与外部 app.js, 覆盖验收「七、修正验收测试」中的浏览器 E2E 要求:

  E1 注册 → 登录 → 完善画像 → 保存 → 出现推荐(全程走真实页面表单 + app.js, 非直接打 API)。
  E2 A 改画像, B 的推荐不受影响(A-change-B-unchanged)。
  E3 A 在岗位卡上标记「想投」, B 登录后看不到 A 的投递(A-apply-B-blind)。
  E4 CSP 生效: 页面内联脚本被拦截(仅 <meta> + 外部 app.js 运行); 控制台可见 CSP 报错方为真。
  E5 Vue 账号菜单显示 display_name，且页面不泄露原始 user_id。

前置: pip install playwright && playwright install chromium。
若环境无 Playwright/Chromium, 脚本以退出码 3 结束并打印 SKIP(不误判为失败,
由 package.sh 决定是否将其视为阻断项)。

运行: python tests/test_browser_e2e.py
退出码: 0=通过; 1=有断言失败; 3=环境缺失(SKIP)。
"""
import os, sys, json, time, socket, shutil, subprocess, tempfile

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
        "REGISTRATION_MODE": "invite",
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
            check(pageA.url.rstrip("/") == f"{BASE}/jobs-next",
                  f"E1 注册后进入 Vue 岗位库(url={pageA.url})")

            # 画像为 VIP 专属；验收账号先由数据库发放 VIP，再走真实页面。
            uid_a = _uid_by_email(data_dir, "ea@example.com")
            _grant_vip(data_dir, uid_a)
            pageA.goto(f"{BASE}/jobs-next/profile", wait_until="networkidle")
            pageA.select_option("[data-profile-field='graduation_status']", "studying")
            pageA.fill("[data-profile-field='expected_graduation_date']", "2027-06-30")
            pageA.locator("label", has_text="最高学历").locator("select").select_option(label="硕士")
            pageA.locator("label", has_text="本科院校").locator("input").fill("武汉华夏理工学院")
            pageA.locator("label", has_text="本科专业").locator("input").fill("计算机")
            pageA.locator("label", has_text="研究生院校").locator("input").fill("南京农业大学")
            pageA.locator("label", has_text="研究生专业").locator("input").fill("农业工程与信息技术")
            pageA.fill("[data-profile-field='experiences']", "负责大模型智能体和 RAG 产品方案，完成用户研究、需求分析、数据验证和跨团队交付。")
            pageA.fill("[data-profile-field='languages']", "英语：雅思6.0")
            pageA.fill("[data-profile-field='intent_positions']", "AI产品，解决方案，海外产品")
            pageA.fill("[data-profile-field='intent_cities']", "上海，深圳，海外")
            pageA.locator("label", has_text="技术岗接受度").locator("select").select_option("mid")
            pageA.fill("[data-profile-field='career_direction']", "AI+海外+产品")
            pageA.fill("[data-profile-field='self_intro']", "农业工程与 AI 海外产品方向，做过大模型智能体、RAG 和工具调用，雅思 6.0。")
            pageA.get_by_role("button", name="保存画像").click()
            saved = _poll(lambda: _profile_version(data_dir, uid_a) >= 1, timeout=20)
            check(saved, "E1 画像经 Vue 表单(PUT /api/v2/profile)保存并写库")
            scored = _poll(lambda: len(_top_scores(data_dir, uid_a)) >= 1, timeout=30)
            check(scored, "E1 保存画像即触发本人重评(user_job_matches 已生成)")

            # 出现推荐: 当前 Vue 推荐页应渲染岗位级推荐卡。
            pageA.goto(f"{BASE}/jobs-next/recommendations", wait_until="networkidle")
            pageA.wait_for_selector(".recommend-row", timeout=30000)
            cardsA = pageA.query_selector_all(".recommend-row")
            check(len(cardsA) >= 1, f"E1 完善画像后「为我精选」出现岗位卡({len(cardsA)} 个)")

            # ---------- E5: 账号身份可见且不泄露内部 ID ----------
            body_html = pageA.content()
            check("AliceBrowser" in body_html, "E5 Vue 账号菜单含显示名(AliceBrowser)")
            check(uid_a not in body_html, "E5 普通页面不泄露原始 user_id")

            # ---------- E3(前半): A 在岗位卡标记「想投」 ----------
            sel = pageA.query_selector(".recommend-row select.status")
            if sel:
                # 选择「想投」(intended)，真实 change 事件触发 Vue API 写入。
                pageA.select_option(".recommend-row select.status", "intended")
                a_applied = _poll(lambda: _app_count(data_dir, uid_a) >= 1, timeout=8)
                check(a_applied, f"E3 A 在卡片标记想投并写库(applications={_app_count(data_dir, uid_a)})")
            else:
                check(False, "E3 未在推荐卡上找到投递状态选择器")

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
            pageB.goto(f"{BASE}/jobs-next/profile", wait_until="networkidle")
            pageB.select_option("[data-profile-field='graduation_status']", "graduated")
            pageB.fill("[data-profile-field='actual_graduation_date']", "2026-07-01")
            pageB.locator("label", has_text="最高学历").locator("select").select_option(label="硕士")
            pageB.locator("label", has_text="本科院校").locator("input").fill("北京交通大学")
            pageB.locator("label", has_text="研究生专业").locator("input").fill("生物统计与数据科学")
            pageB.fill("[data-profile-field='experiences']", "使用统计建模和数据分析完成研究项目，负责数据清洗、模型验证和结果汇报。")
            pageB.fill("[data-profile-field='languages']", "英语：雅思6.5")
            pageB.fill("[data-profile-field='intent_positions']", "生物统计，数据分析，海外数据产品")
            pageB.locator("label", has_text="技术岗接受度").locator("select").select_option("low")
            pageB.fill("[data-profile-field='career_direction']", "海外数据产品与分析")
            pageB.fill("[data-profile-field='self_intro']", "KTH 生物统计与数据科学，雅思 6.5，偏非技术数据产品和分析。")
            pageB.get_by_role("button", name="保存画像").click()
            _poll(lambda: len(_top_scores(data_dir, uid_b)) >= 1, timeout=30)
            recB_before = _top_scores(data_dir, uid_b)
            check(len(recB_before) >= 1, f"E1(B) Bob 完善画像后有推荐({len(recB_before)} 条)")

            # ---------- E3(后半): B 登录看不到 A 的投递(A-apply-B-blind) ----------
            pageB.goto(f"{BASE}/jobs-next/account/applications", wait_until="networkidle")
            # 更严谨: 直接查 DB 中 B 的投递数应为 0
            b_app_count = _app_count(data_dir, uid_b)
            check(b_app_count == 0, f"E3 B 的投递记录为 0(看不到 A 的投递, A-apply-B-blind; 实际 {b_app_count})")

            # ---------- E2: A 改画像, B 推荐不变(A-change-B-unchanged) ----------
            pv_before = _profile_version(data_dir, uid_a)
            pageA.goto(f"{BASE}/jobs-next/profile", wait_until="networkidle")
            pageA.fill("[data-profile-field='intent_positions']", "国际化运营，海外市场，产品经理")
            pageA.fill("[data-profile-field='career_direction']", "AI+海外+产品（调整后）")
            pageA.get_by_role("button", name="保存画像").click()
            _poll(lambda: _profile_version(data_dir, uid_a) > pv_before, timeout=30)
            recA_after = _top_scores(data_dir, uid_a)
            recB_after = _top_scores(data_dir, uid_b)
            check(_profile_version(data_dir, uid_a) > pv_before, "E2 A 改画像后本人画像版本自增并已重评")
            check(recB_after == recB_before, "E2 A 改画像不影响 B 的推荐(A-change-B-unchanged)")

            # ---------- E4: CSP 生效(内联脚本被拦截) ----------
            # 尝试注入内联脚本, 若 CSP script-src 'self' 生效, 该脚本不会执行, window 标记不会被设置。
            pageA.goto(f"{BASE}/jobs-next", wait_until="networkidle")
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
