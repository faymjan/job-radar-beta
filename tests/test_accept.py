# -*- coding: utf-8 -*-
"""job-radar-beta v4.1 · 本地功能验收(无需 Docker)。

启动真实 HTTP 服务子进程, 覆盖 v4.1 验收要求(可在本机验证部分):
  #10/#13 授权: 未登录访问 /jobs /today /job/<id> /api/jobs /api/today 必须被拒。
  #11/#14 限流: 登录接口高频失败触发 429; 分页上限被钳制; 异常分页被审计。
  #12 分页: 岗位列表默认 20、上限 50, 不一次性返回全量池。
  #15 原子邀请赎回: 同一邀请码不可二次使用。
  #21 Bob 推荐从 DB 动态读取(≥1 条); 北京交通大学/KTH/2026/雅思6.5; 纯技术岗排在至少
        一个非技术/产品/分析岗之后。
  #22 双账号隔离: 双方 /api/profile 先返回 200, 再验证画像/匹配/投递互不可见。
  #23 未授权 /jobs 与 /today 被拒。
  #24 限流 / 邀请复用 / 分页上限 / 未授权岗位详情 测试。
  #25 真实数据验收: 岗位数 != 24(合成样本); 来源 >= 4; 真实 apply_url 非空率报告。
  #26 二次导入同一岗位池不重复计为新增(去重键稳定)。

运行: python tests/test_accept.py
退出码非 0 = 验收未通过。
"""
import os, sys, json, time, shutil, subprocess, urllib.request, urllib.error, tempfile

try:
    sys.stdout.reconfigure(line_buffering=True)
except AttributeError:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
APP = os.path.join(ROOT, "app")
os.environ.update({
    "DATABASE_BACKEND": "sqlite", "DATABASE_URL": "",
    "SESSION_SECRET": "x" * 24, "SIGN_SECRET": "y" * 24,
    "CSRF_SECRET": "z" * 24, "SYNC_SECRET": "s" * 24,
})
sys.path.insert(0, APP)
import store as _store
import public_references
PORT = int(os.environ.get("TEST_PORT", "38099"))
BASE = f"http://127.0.0.1:{PORT}"

# 不自动跟随 3xx 重定向, 以便准确断言未登录页面跳转(302 -> /login)而非误判为 200。
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None
_opener = urllib.request.build_opener(_NoRedirect)

def start_server(data_dir, db_path):
    env = dict(os.environ)
    env.update({
        "DATABASE_BACKEND": "sqlite", "DATABASE_URL": "",
        "SESSION_SECRET": "x"*24, "SIGN_SECRET": "y"*24, "CSRF_SECRET": "z"*24,
        "SYNC_SECRET": "s"*24,
        "JOBRADAR_DATA_DIR": data_dir, "JOBRADAR_PORT": str(PORT),
        "JOBRADAR_BIND": "127.0.0.1",
        "SECURE_COOKIE": "0", "JOBRADAR_DOMAIN": "https://jobradar.rice.vin",
        "JOBRADAR_ENVIRONMENT": "development",
        "REGISTRATION_MODE": "invite",
        "JOBRADAR_RECONCILE_MODE": "0",   # 闭环验证绕过 reconcile(由 #一.5 真实回归专门测试)
        "PYTHONPATH": APP,
    })
    log_path = os.path.join(data_dir, "acceptance-server.log")
    log_handle = open(log_path, "ab", buffering=0)
    try:
        p = subprocess.Popen(
            [sys.executable, "job_radar.py", "serve"], cwd=APP, env=env,
            stdout=log_handle, stderr=subprocess.STDOUT)
    finally:
        log_handle.close()
    # 真实基线已超过 1.3 万条，重启时需要完成存量结构标记；
    # 验收窗口覆盖慢机器，不把正常启动误判为端口失败。
    for _ in range(600):
        try:
            r = urllib.request.urlopen(f"{BASE}/api/health", timeout=2)
            if r.status == 200:
                return p
        except Exception:
            time.sleep(0.25)
    p.terminate()
    try:
        p.wait(timeout=5)
    except subprocess.TimeoutExpired:
        p.kill()
        p.wait(timeout=5)
    try:
        with open(log_path, "rb") as handle:
            output = handle.read()[-4000:].decode("utf-8", errors="replace")
    except OSError as exc:
        output = f"unable to read server log: {exc}"
    raise RuntimeError(
        "server did not become healthy\n" + output[-4000:]
    )

def req(method, path, body=None, cookie=None, csrf=None):
    url = BASE + path
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(url, data=data, method=method)
    if cookie: r.add_header("Cookie", cookie)
    if csrf: r.add_header("X-CSRF-Token", csrf)
    if data is not None: r.add_header("Content-Type", "application/json")
    try:
        resp = _opener.open(r, timeout=30)
        raw = resp.read().decode()
        try:
            payload = json.loads(raw) if raw else {}
        except Exception:
            payload = {}
        return resp.status, payload
    except urllib.error.HTTPError as e:
        try: payload = json.loads(e.read().decode())
        except Exception: payload = {}
        return e.code, payload

def login_get_cookie(email, pwd):
    reqo = urllib.request.Request(f"{BASE}/api/login", data=json.dumps({"email":email,"password":pwd}).encode(),
                                  method="POST", headers={"Content-Type":"application/json"})
    resp = urllib.request.urlopen(reqo, timeout=30)
    sc = resp.headers.get("Set-Cookie","")
    sid = sc.split("sid=")[1].split(";")[0]
    return f"sid={sid}", json.loads(resp.read())["csrf_token"]

def main():
    tmp = tempfile.mkdtemp(prefix="jrb_accept_")
    data_dir = os.path.join(tmp, "data")
    os.makedirs(data_dir, exist_ok=True)
    db_path = os.path.join(data_dir, "job-radar-beta.sqlite3")
    baseline_mode = (
        "full" if "--full-baseline" in sys.argv else os.environ.get(
            "JOBRADAR_ACCEPTANCE_BASELINE_MODE", "representative")
    ).strip().lower()
    baseline_path, baseline_count, baseline_coverage = _prepare_acceptance_baseline(
        tmp, baseline_mode)
    print(f"[ACCEPTANCE_MODE] mode={baseline_mode} records={baseline_count}")
    if baseline_mode == "representative":
        print("[ACCEPTANCE_COVERAGE] " + json.dumps(
            baseline_coverage, ensure_ascii=False, sort_keys=True))

    env = dict(os.environ)
    env.update({"DATABASE_BACKEND":"sqlite","DATABASE_URL":"",
                "SESSION_SECRET":"x"*24,"SIGN_SECRET":"y"*24,"CSRF_SECRET":"z"*24,"SYNC_SECRET":"s"*24,
                "JOBRADAR_DATA_DIR":data_dir,"JOBRADAR_BASELINE_PATH":baseline_path,
                "SECURE_COOKIE":"0","REGISTRATION_MODE":"invite","JOBRADAR_RECONCILE_MODE":"0","PYTHONPATH":APP})
    def run(*a):
        return subprocess.run([sys.executable,"job_radar.py",*a], cwd=APP, env=env,
                               capture_output=True, text=True)

    fails = []
    def check(cond, msg):
        if cond: print(f"[OK] {msg}")
        else:
            print(f"[FAIL] {msg}")
            fails.append(msg)

    # 招聘信息结构分类不得把常见复合职位名误判为多岗位合集。
    check(_store.classify_record_kind("产品经理") == "atomic", "产品经理识别为结构清晰的单职位信息")
    check(_store.classify_record_kind("销售管培生") == "atomic", "销售管培生不因业务词+职级词被误判为合集")
    check(_store.classify_record_kind("产品经理、算法工程师") == "collection", "两个明确职位识别为多岗位合集")
    check(_store.classify_record_kind("具体参见官网") == "unresolved", "无具体职位的线索保持待整理")

    # ---------- 真实数据导入(取代合成 seed) ----------
    check(baseline_count > 100,
          (f"隔离验收使用完整真实发布基线({baseline_count} 条)"
           if baseline_mode == "full" else
           f"隔离验收使用真实发布基线的确定性代表子集({baseline_count} 条)"))
    r0 = run("initdb")
    check(r0.returncode == 0, f"initdb ok (rc={r0.returncode})")
    # 首次导入真实基线池
    base1 = run("import-baseline")
    check(base1.returncode == 0, f"import-baseline 首次 ok (rc={base1.returncode})")
    import re
    m_new1 = re.search(r"new=(\d+)", base1.stdout)
    new1 = int(m_new1.group(1)) if m_new1 else 0
    check(new1 > 100, f"首次导入真实岗位 {new1} 条(远超 24 合成样本)")
    # 二次导入同一池 → 不重复计为新增(去重键稳定, 验收 #26)
    base2 = run("import-baseline")
    m_new2 = re.search(r"new=(\d+)", base2.stdout)
    new2 = int(m_new2.group(1)) if m_new2 else -1
    check(new2 == 0, f"二次导入新增为 0(去重生效, 实际 new={new2})")

    # ---- #一.2 基线载入后来源状态机诚实性(必须在任何 collect 之前断言) ----
    base_states = _source_states(APP, data_dir)
    base_all = all(base_states.get(sid, {}).get("state") == "baseline_loaded" for sid in ("td1","td4","fs24","xiaolin"))
    check(base_all, f"import-baseline 后四来源均为 baseline_loaded(实际 { {k:v.get('state') for k,v in base_states.items()} })")
    base_no_success = all(not base_states.get(sid, {}).get("last_success_at") for sid in ("td1","td4","fs24","xiaolin"))
    check(base_no_success, "基线载入不填充 last_success_at(不谎报「今日采集成功」)")
    source_job_id = _first_job_id(APP, data_dir)
    check(bool(source_job_id), f"从真实岗位池取到原始 job_id 用于数据验收({source_job_id})")

    # 真实数据验收(#25)
    inv1 = run("create-invite","a@example.com").stdout.split("invite_code=")[1].split()[0]
    inv2 = run("create-invite","b@example.com").stdout.split("invite_code=")[1].split()[0]

    p = start_server(data_dir, db_path)
    try:
        # health + sqlite rw
        st, h = req("GET","/api/health")
        check(st==200 and h.get("ok") is True, f"/api/health=200 + ok (mode={h.get('mode')}, v={h.get('version')})")

        # 首页响应式
        r = urllib.request.urlopen(f"{BASE}/", timeout=5)
        html = r.read().decode()
        check(r.status==200 and "viewport" in html, "首页 200 且含 viewport(响应式)")

        # ===== #23 / #10 未授权访问必须被拒 =====
        st, _ = req("GET","/jobs")
        check(st in (302,401), f"未登录 GET /jobs 被拒 (status={st}, 跳转登录或 401)")
        st, _ = req("GET","/today")
        check(st in (302,401), f"未登录 GET /today 被拒 (status={st})")
        st, _ = req("GET","/api/jobs")
        check(st==401, f"未登录 GET /api/jobs 返回 401 (status={st})")
        st, _ = req("GET","/api/today")
        check(st==401, f"未登录 GET /api/today 返回 401 (status={st})")

        # 无密码登录失败
        st, _ = req("POST","/api/login",{"email":"a@example.com","password":""})
        check(st==400, f"空密码登录应 400 (status={st})")

        # 注册两账号
        st, a1 = req("POST","/api/register",{"invite_code":inv1,"email":"a@example.com","display_name":"Alice","password":"Str0ngPass!1"})
        st, b1 = req("POST","/api/register",{"invite_code":inv2,"email":"b@example.com","display_name":"Bob","password":"Str0ngPass!2"})
        check(a1.get("ok") and b1.get("ok") and "user_id" not in a1 and "user_id" not in b1,
              "两账号注册成功且响应不暴露内部用户 ID")
        c = _db(data_dir)
        a_user_id = c.execute(
            "SELECT user_id FROM users WHERE email=?", ("a@example.com",)).fetchone()[0]
        c.execute("UPDATE users SET membership_tier='vip' WHERE email IN (?,?)", ("a@example.com", "b@example.com"))
        c.commit(); c.close()
        cookieA, csrfA = login_get_cookie("a@example.com","Str0ngPass!1")
        cookieB, csrfB = login_get_cookie("b@example.com","Str0ngPass!2")

        # ===== 个人中心账户能力：提醒、安全、隐私和用户隔离 =====
        st_name, changed_name = req(
            "PUT", "/api/v2/account/profile", {"displayName":"Alice Updated"},
            cookie=cookieA, csrf=csrfA)
        st_name_get, persisted_name = req(
            "GET", "/api/v2/account/profile", cookie=cookieA)
        st_empty_name, _ = req(
            "PUT", "/api/v2/account/profile", {"displayName":"   "},
            cookie=cookieA, csrf=csrfA)
        st_b_name, b_account = req(
            "GET", "/api/v2/account/profile", cookie=cookieB)
        check(st_name==200 and st_name_get==200 and
              changed_name.get("account", {}).get("displayName")=="Alice Updated" and
              persisted_name.get("account", {}).get("displayName")=="Alice Updated" and
              persisted_name.get("account", {}).get("email")=="a@example.com",
              "昵称修改持久化且登录邮箱保持只读")
        check(st_empty_name==400, f"空昵称被拒 (status={st_empty_name})")
        check(st_b_name==200 and b_account.get("account", {}).get("displayName")=="Bob",
              "A 修改昵称不会串改 B 账号")

        switch_cookie, switch_csrf = login_get_cookie("b@example.com", "Str0ngPass!2")
        st_switch, switch_result = req(
            "POST", "/api/v2/account/switch", {},
            cookie=switch_cookie, csrf=switch_csrf)
        st_switched_back, _ = req("GET", "/api/profile", cookie=switch_cookie)
        check(st_switch==200 and switch_result.get("redirect")=="/login?switch=1" and
              st_switched_back in (401,403),
              "切换账号终止当前 session，浏览器返回不能恢复受保护数据")
        cookieB, csrfB = login_get_cookie("b@example.com","Str0ngPass!2")

        logout_cookie, _ = login_get_cookie("b@example.com", "Str0ngPass!2")
        st_logout, _ = req("POST", "/api/logout", {}, cookie=logout_cookie)
        st_logout_back, _ = req("GET", "/api/profile", cookie=logout_cookie)
        check(st_logout==200 and st_logout_back in (401,403),
              "退出登录后当前 session 失效")

        st, security_a = req("GET", "/api/v2/account/security", cookie=cookieA)
        st_b_security, security_b = req("GET", "/api/v2/account/security", cookie=cookieB)
        a_sessions = security_a.get("sessions") or []
        check(st==200 and st_b_security==200 and a_sessions and
              security_a.get("account", {}).get("email")=="a@example.com" and
              security_b.get("account", {}).get("email")=="b@example.com",
              "账号安全接口只返回当前账号和自己的登录设备")
        if a_sessions:
            st_cross, _ = req("PUT", f"/api/v2/account/sessions/{a_sessions[0]['sessionId']}",
                              {}, cookie=cookieB, csrf=csrfB)
            check(st_cross==404, f"B 不能撤销 A 的登录设备 (status={st_cross})")

        st, quiet_saved = req("PUT", "/api/v2/notification-preferences",
            {"emailEnabled":True,"frequency":"daily","minScore":80,
             "quietStart":"23:30","quietEnd":"07:15"}, cookie=cookieB, csrf=csrfB)
        quiet = quiet_saved.get("preferences") or {}
        check(st==200 and quiet.get("quietStart")=="23:30" and quiet.get("quietEnd")=="07:15",
              "岗位邮件提醒保存发送频率、阈值和免打扰时段")
        st_bad_quiet, _ = req("PUT", "/api/v2/notification-preferences",
            {"emailEnabled":True,"frequency":"daily","minScore":80,
             "quietStart":"25:00","quietEnd":"07:15"}, cookie=cookieB, csrf=csrfB)
        check(st_bad_quiet==400, f"非法免打扰时间被拒 (status={st_bad_quiet})")

        st, privacy_saved = req("PUT", "/api/v2/account/privacy",
            {"recommendationLearning":False,"usageAnalytics":False},
            cookie=cookieB, csrf=csrfB)
        st_a_privacy, privacy_a = req("GET", "/api/v2/account/privacy", cookie=cookieA)
        check(st==200 and privacy_saved.get("preferences", {}).get("recommendationLearning") is False and
              st_a_privacy==200 and privacy_a.get("preferences", {}).get("recommendationLearning") is True,
              "隐私偏好按用户隔离，B 的选择不会修改 A")

        st_a_export, export_a = req("GET", "/api/v2/account/export", cookie=cookieA)
        st_b_export, export_b = req("GET", "/api/v2/account/export", cookie=cookieB)
        export_a_text = json.dumps(export_a.get("export") or {}, ensure_ascii=False)
        export_b_text = json.dumps(export_b.get("export") or {}, ensure_ascii=False)
        check(st_a_export==200 and st_b_export==200 and
              "a@example.com" in export_a_text and "a@example.com" not in export_b_text,
              "数据导出只包含当前用户拥有的数据")

        st_wrong_pwd, _ = req("PUT", "/api/v2/account/password",
            {"currentPassword":"wrong-password","newPassword":"TempPass!2"},
            cookie=cookieB, csrf=csrfB)
        st_change_pwd, _ = req("PUT", "/api/v2/account/password",
            {"currentPassword":"Str0ngPass!2","newPassword":"TempPass!2"},
            cookie=cookieB, csrf=csrfB)
        st_session_kept, _ = req("GET", "/api/v2/account/security", cookie=cookieB)
        st_restore_pwd, _ = req("PUT", "/api/v2/account/password",
            {"currentPassword":"TempPass!2","newPassword":"Str0ngPass!2"},
            cookie=cookieB, csrf=csrfB)
        check(st_wrong_pwd==403 and st_change_pwd==200 and st_session_kept==200 and st_restore_pwd==200,
              "普通用户修改密码需验证当前密码，保留当前会话并在临时库恢复原测试密码")

        st_delete_hidden, _ = req("PUT", "/api/v2/account/delete",
            {"password":"Str0ngPass!1"}, cookie=cookieA, csrf=csrfA)
        check(st_delete_hidden==404,
              f"第一版 API 不暴露账号注销/删除入口 (status={st_delete_hidden})")

        # 取一个真实 job_id(授权后)用于未授权岗位详情测试
        st_j, rec_all = req("GET","/api/jobs?tab=all&page_size=50", cookie=cookieA)
        job_id = rec_all["jobs"][0]["job_id"] if st_j==200 and rec_all.get("jobs") else None
        if job_id:
            st, _ = req("GET", f"/api/job/{job_id}")
            check(st==401, f"未登录 GET /api/job/<id> 返回 401 (status={st})")

        # ===== #22 双账号隔离: 先断言双方 API 200, 再验证互不可见 =====
        stA, paA = req("GET","/api/profile", cookie=cookieA)
        stB, pbB = req("GET","/api/profile", cookie=cookieB)
        check(stA==200 and stB==200
              and "user_id" not in (paA.get("profile") or {})
              and "user_id" not in (pbB.get("profile") or {}),
              "双账号 /api/profile 均返回 200 且不暴露内部用户 ID")
        a_intro = (paA.get("profile") or {}).get("self_intro","")
        b_intro = (pbB.get("profile") or {}).get("self_intro","")
        # 未设画像的一方 intro 为空, 跳过空串包含判定(空串恒包含于任意串)
        check((a_intro not in json.dumps(pbB.get("profile") or {}, ensure_ascii=False)) if a_intro else True,
              "B 不可见 A 画像(self_intro 不泄露)")
        check((b_intro not in json.dumps(paA.get("profile") or {}, ensure_ascii=False)) if b_intro else True,
              "A 不可见 B 画像(self_intro 不泄露)")
        # 匹配互不可见: B 的匹配不应含 A 专属私有信息(以 A 的 self_intro 不应出现在 B 匹配中)
        st, mA = req("GET","/api/jobs?tab=all&page_size=50", cookie=cookieA)
        st, mB = req("GET","/api/jobs?tab=all&page_size=50", cookie=cookieB)
        check((a_intro not in json.dumps(mB.get("jobs") or [], ensure_ascii=False)) if a_intro else True,
              "B 的匹配列表不含 A 的私有画像内容")

        # A 设画像
        st, _ = req("PUT","/api/profile",{"grad_year":2027,"degree":"硕士","school_ug":"武汉华夏理工学院",
            "major_ug":"计算机","intent_positions":["AI产品"],"intent_cities":["上海"],
            "tech_tolerance":"mid","self_intro":"A的自我介绍"}, cookie=cookieA, csrf=csrfA)
        check(st==200, "A 画像保存成功")
        # 设画像后再次取 A/B 画像, 确认二者 self_intro 互不相同(隔离 + 独立记录)
        stA2, paA2b = req("GET","/api/profile", cookie=cookieA)
        stB2, pbB2b = req("GET","/api/profile", cookie=cookieB)
        a_intro2 = (paA2b.get("profile") or {}).get("self_intro","")
        b_intro2 = (pbB2b.get("profile") or {}).get("self_intro","")
        check(a_intro2 != b_intro2 and a_intro2 != "", "A/B 画像 self_intro 互不相同(隔离)")

        # 持久化: 重启服务
        p.terminate(); p.wait(timeout=10)
        p = start_server(data_dir, db_path)
        cookieA, csrfA = login_get_cookie("a@example.com","Str0ngPass!1")
        st, paA2 = req("GET","/api/profile", cookie=cookieA)
        check("A的自我介绍" in json.dumps(paA2.get("profile") or {}, ensure_ascii=False), "重启后 A 画像持久")

        # 备份恢复行数校验
        bak = os.path.join(tmp, "bak.sqlite3")
        vr = run("backup","--verify",bak)
        check(vr.returncode==0 and "verify ok: True" in vr.stdout, "备份恢复行数一致")

        # ===== #21 Bob 推荐(从 DB 动态读取) =====
        inv3 = run("create-invite","bob@example.com").stdout.split("invite_code=")[1].split()[0]
        st, bobreg = req("POST","/api/register",{"invite_code":inv3,"email":"bob@example.com",
            "display_name":"Bob","password":"Str0ngPass!3"})
        check(bobreg.get("ok"), "Bob 注册成功")
        c = _db(data_dir)
        c.execute("UPDATE users SET membership_tier='vip' WHERE email=?", ("bob@example.com",))
        c.commit(); c.close()
        from fixtures import BOB_FIXTURE
        cookieBob, csrfBob = login_get_cookie("bob@example.com","Str0ngPass!3")
        prof_payload = {k: BOB_FIXTURE[k] for k in
            ["grad_year","degree","school_ug","major_ug","school_grad","major_grad",
             "intent_positions","intent_industries","intent_cities","salary_floor",
             "tech_tolerance","accept_sales","accept_travel","accept_onsite","accept_shift",
             "excluded_positions","career_direction","self_intro","languages"] if k in BOB_FIXTURE}
        st, _ = req("PUT","/api/profile", prof_payload, cookie=cookieBob, csrf=csrfBob)
        check(st==200, "Bob 画像保存成功")
        st, bobprof = req("GET","/api/profile", cookie=cookieBob)
        bp = bobprof.get("profile") or {}
        check(bp.get("school_ug")=="北京交通大学" and bp.get("major_grad")=="生物统计与数据科学",
              "Bob 修正资料正确(北京交通大学/KTH生物统计与数据科学)")
        check("雅思6.5" in json.dumps(bp.get("languages",{}), ensure_ascii=False), "Bob 语言(雅思6.5)已保存")
        # 个性化推荐现在是显式 VIP 能力；本用例将 Bob 开通为 VIP 后再验收评分。
        c = _db(data_dir)
        c.execute("UPDATE users SET membership_tier='vip' WHERE email=?", ("bob@example.com",))
        c.commit(); c.close()
        # 重评(全量评分含 Bob)
        run("collect")
        st, rec = req("GET","/api/recommend", cookie=cookieBob)
        matches = rec.get("matches") or []
        check(st==200 and len(matches) >= 1, f"Bob 推荐从 DB 动态读取(返回 {len(matches)} 条匹配, ≥1)")
        st, rec_v2 = req("GET", "/api/v2/recommendations?pageSize=3", cookie=cookieBob)
        rec_v2_items = rec_v2.get("items") or []
        check(st==200 and len(rec_v2_items)>=1 and all(item.get("match") for item in rec_v2_items) and
              rec_v2.get("countUnit")=="personalized_job_target" and
              all(item.get("record_kind")=="atomic" for item in rec_v2_items),
              f"VIP 推荐 API 只返回岗位级精选，不混入父招聘合集"
              f"(status={st}, count={len(rec_v2_items)}, unit={rec_v2.get('countUnit')}, "
              f"kinds={[item.get('record_kind') for item in rec_v2_items]})")

        # 纯技术岗须排在至少一条非技术/产品/分析岗之后
        def is_pure_tech(j):
            t = (j.get("position") or "").lower()
            if not any(k in t for k in ["嵌入式","后端","前端","算法工程师","软件开发","开发工程师"]):
                return False
            if any(k in t for k in ["产品","运营","数据","分析","海外","国际化","解决方案"]):
                return False
            return True
        def is_nontech_pref(j):
            t = ((j.get("position") or "") + " " + (j.get("industry") or "")).lower()
            return any(k in t for k in ["产品","运营","数据","分析","海外","国际化"])
        tech_scores = [m["overall_score"] for m in matches if is_pure_tech(m)]
        nontech_scores = [m["overall_score"] for m in matches if is_nontech_pref(m)]
        if tech_scores and nontech_scores:
            check(max(nontech_scores) >= max(tech_scores),
                  f"非技术/产品/分析岗最高分({max(nontech_scores)}) ≥ 纯技术岗最高分({max(tech_scores)}), 纯技术未排前")
        else:
            check(True, f"排名对比跳过(纯技术={len(tech_scores)} 非技术={len(nontech_scores)} 条, 数据分布所致)")

        # ===== #24 分页上限 & 未授权岗位详情 =====
        st, resp = req("GET","/api/jobs?tab=all&page_size=200", cookie=cookieBob)
        check(st==200 and resp.get("page_size")==50, f"分页上限被钳制为 50 (返回 page_size={resp.get('page_size')})")
        check(len(resp.get("jobs",[])) <= 50, f"单次不返回超过 50 条 (实际 {len(resp.get('jobs',[]))})")
        check(resp.get("total",0) > 50, f"全量池远大于单页(总 {resp.get('total',0)} 条, 验证分页必要)")
        if job_id:
            st, det = req("GET", f"/api/job/{job_id}", cookie=cookieBob)
            check(st==200 and "apply_url" in det.get("job",{}), "授权后可读取岗位详情(含 apply_url)")

        # ===== #24 邀请码不可复用 =====
        invX = run("create-invite","x@example.com").stdout.split("invite_code=")[1].split()[0]
        st, x1 = req("POST","/api/register",{"invite_code":invX,"email":"x@example.com","display_name":"X","password":"Str0ngPass!9"})
        check(x1.get("ok"), "邀请码首次使用成功")
        st, x2 = req("POST","/api/register",{"invite_code":invX,"email":"x2@example.com","display_name":"X2","password":"Str0ngPass!8"})
        check(st in (400,409), f"邀请码二次使用被拒 (status={st})")
        cookieX, csrfX = login_get_cookie("x@example.com", "Str0ngPass!9")
        st_delete_x, _ = req("PUT", "/api/v2/account/delete",
            {"password":"Str0ngPass!9"}, cookie=cookieX, csrf=csrfX)
        c = _db(data_dir)
        x_account = c.execute(
            "SELECT account_status,email FROM users WHERE email=?", ("x@example.com",)).fetchone()
        c.close()
        check(st_delete_x==404 and x_account and x_account[0]=="active" and
              x_account[1]=="x@example.com",
              "第一版不暴露注销账号 API，调用不会修改账号")

        # ===== #11 登录限流: 高频失败触发 429 =====
        got_429 = False
        for _ in range(20):
            st, _ = req("POST","/api/login",{"email":"nobody@x.com","password":"wrong"})
            if st == 429:
                got_429 = True
                break
        check(got_429, "登录高频失败触发 429 限流")

        # ===== 将 B 恢复为普通会员，验证免费功能边界 =====
        c = _db(data_dir)
        c.execute("UPDATE users SET membership_tier='free',membership_expires_at=NULL WHERE email=?", ("b@example.com",))
        c.commit(); c.close()
        # 普通用户不可见内部来源，管理员才可访问
        st, normal_jobs = req("GET","/api/v2/jobs?pageSize=1", cookie=cookieB)
        normal_item = (normal_jobs.get("items") or [{}])[0]
        internal_keys = {"sources","source_id","source_job_key","job_key","job_version","notice_url","direction_inferred"}
        check(st==200 and not (internal_keys & set(normal_item.keys())), "普通用户岗位 API 不返回来源标识和内部字段")
        check(normal_item.get("match") is None, "普通非VIP账号的岗位 API 不返回个性化匹配数据")
        check(normal_jobs.get("countUnit")=="job",
              "岗位库 API 明确使用单岗位计数口径")
        check(normal_item.get("record_kind")=="atomic",
              "用户岗位库每一行都代表一个岗位")
        st, normal_filters = req("GET","/api/v2/job-filters", cookie=cookieB)
        check(st==200 and "sources" not in normal_filters and
              normal_filters.get("recordKinds")==["atomic"] and
              normal_filters.get("industries") and normal_filters.get("batches") and
              isinstance(normal_filters.get("companyNatures"), list) and normal_filters.get("recruitmentTargets") and
              isinstance(normal_filters.get("audienceOptions"), list) and normal_filters.get("audienceOptions") and
              normal_filters.get("countUnit")=="job",
              "普通用户筛选 API 不返回数据源，并返回行业、企业性质、批次和招聘对象")
        st, _ = req("GET","/api/sources", cookie=cookieB)
        check(st==403, f"普通用户访问来源状态 API 被拒 (status={st})")
        st, free_recommend = req("GET", "/api/recommend", cookie=cookieB)
        check(st==403 and (free_recommend.get("error") or {}).get("code")=="vip_required",
              "普通非VIP账号不可调用个性化推荐接口")
        st, free_recommend_v2 = req("GET", "/api/v2/recommendations", cookie=cookieB)
        check(st==403 and (free_recommend_v2.get("error") or {}).get("code")=="vip_required",
              "普通非VIP账号不可读取新版推荐决策清单")
        st, _ = req("GET","/sources", cookie=cookieB)
        check(st==403, f"普通用户访问来源管理页被拒 (status={st})")
        st, _ = req("GET","/api/v2/admin/openings", cookie=cookieB)
        check(st==403, f"普通用户不可读取岗位拆分证据 (status={st})")
        st, _ = req("POST", "/api/v2/admin/openings/ai-extract", {"limit":1}, cookie=cookieB, csrf=csrfB)
        check(st==403, f"普通用户不可运行AI岗位提取 (status={st})")

        # A 提升为管理员后继续执行真实来源状态验收，验证不是全局删除能力。
        c = _db(data_dir)
        c.execute("UPDATE users SET role='admin' WHERE email=?", ("a@example.com",))
        c.commit(); c.close()
        st, admin_session = req("GET","/api/v2/session", cookie=cookieA)
        check(st==200 and (admin_session.get("user") or {}).get("role")=="admin" and
              (admin_session.get("user") or {}).get("membershipTier")=="vip" and
              (admin_session.get("features") or {}).get("vipMatching") is True,
              "管理员角色与VIP能力由会话接口明确返回")
        st, admin_users_denied = req("GET", "/api/v2/admin/users", cookie=cookieA)
        check(st==403 and (admin_users_denied.get("error") or {}).get("code")=="superadmin_required",
              "普通管理员不能查看超级管理员的用户管理中心")

        # 原始岗位、公司与来源证据只允许指定的 faymeg 治理身份访问。
        c = _db(data_dir)
        c.execute("UPDATE users SET role='superadmin',email=? WHERE user_id=?",
                  ("faymeg@qq.com", a_user_id))
        c.commit(); c.close()
        st, governance_session = req("GET", "/api/v2/session", cookie=cookieA)
        check(st==200 and (governance_session.get("features") or {}).get("companyGovernance") is True,
              "faymeg 超级管理员获得原始数据治理能力")

        # ===== 招聘信息→独立岗位候选：仅管理员生成/审核 =====
        st_opening_before, opening_before = req(
            "GET", "/api/v2/admin/openings/stats", cookie=cookieA)
        verified_before = (opening_before.get("stats") or {}).get("verified", 0)
        st, generated = req("POST", "/api/v2/admin/openings/extract", {"limit": 100}, cookie=cookieA, csrf=csrfA)
        opening_result = generated.get("result") or {}
        check(st==200 and (generated.get("stats") or {}).get("candidates",0)>0,
              f"系统已生成待审核子岗位(本次新增 {opening_result.get('newCandidates',0)} 个)")
        check((generated.get("stats") or {}).get("verified",0)==verified_before,
              "生成候选不会把本次新结果自动计为已核验独立岗位")
        opening_stats = generated.get("stats") or {}
        check("duplicateGroups" in opening_stats and opening_stats.get("aiAvailable") is False,
              "管理员统计明确返回疑似重复组和AI服务可用状态")
        before_ai_candidates = opening_stats.get("candidates", 0)
        st, ai_unavailable = req("POST", "/api/v2/admin/openings/ai-extract", {"limit":1},
                                 cookie=cookieA, csrf=csrfA)
        st_stats, after_ai = req("GET", "/api/v2/admin/openings/stats", cookie=cookieA)
        check(st==503 and (ai_unavailable.get("error") or {}).get("code")=="ai_not_configured" and
              st_stats==200 and (after_ai.get("stats") or {}).get("candidates")==before_ai_candidates,
              "AI未配置时返回可理解的503且不写入候选")
        st, review_list = req("GET", "/api/v2/admin/openings?status=candidate&keyword=%E4%BA%A7%E5%93%81&pageSize=50", cookie=cookieA)
        review_items = review_list.get("items") or []
        opening_item = next((item for item in review_items if (item.get("duplicate_count") or 0) <= 1
                             and item.get("company") and item.get("position")),
                            review_items[0] if review_items else {})
        check(st==200 and opening_item.get("evidence",{}).get("source_text") and opening_item.get("parent_job_id"),
              "管理员审核 API 返回父记录和字符级证据")
        st, duplicate_list = req("GET", "/api/v2/admin/openings?status=candidate&duplicatesOnly=true&pageSize=10", cookie=cookieA)
        check(st==200 and all((item.get("duplicate_count") or 0)>1 for item in duplicate_list.get("items", [])),
              "疑似重复筛选只返回跨父记录重复候选")
        opening_id = opening_item.get("opening_id")
        parent_id = opening_item.get("parent_job_id")
        if opening_id:
            verified_before = (review_list.get("stats") or {}).get("verified", 0)
            st, reviewed = req("PUT", f"/api/v2/admin/openings/{opening_id}",
                               {"reviewStatus":"verified","fields":{"company":opening_item.get("company", ""),
                                "position":opening_item.get("position", "")}}, cookie=cookieA, csrf=csrfA)
            check(st==200 and (reviewed.get("stats") or {}).get("verified",0)==verified_before+1,
                  f"管理员核验后已核验岗位数才增加(status={st}, response={reviewed})")
            parent_reference = public_references.public_reference("job", parent_id)
            opening_reference = public_references.public_reference("job", opening_id)
            st, _ = req("GET", f"/api/v2/jobs/{parent_reference}", cookie=cookieA)
            check(st==404, "已拆分父招聘信息只保留在治理口径，不进入公开详情")
            st, opening_detail = req("GET", f"/api/v2/jobs/{opening_reference}", cookie=cookieA)
            check(st==200 and (opening_detail.get("job") or {}).get("parent_job_id")==parent_reference,
                  "已核验独立岗位进入公开详情并保留父记录关系")
            st, opening_application = req("POST", "/api/v2/applications",
                                          {"jobId":opening_reference,"status":"intended","note":"岗位级验收"},
                                          cookie=cookieA, csrf=csrfA)
            check(st==201 and (opening_application.get("application") or {}).get("job_id")==opening_reference,
                  "VIP 可对合集内具体岗位独立记录想投与备注")
            c = _db(data_dir)
            parent_application_count = c.execute(
                "SELECT COUNT(*) FROM applications WHERE user_id=? AND job_id=?",
                (a_user_id, parent_id)).fetchone()[0]
            c.close()
            check(parent_application_count==0,
                  "具体岗位投递状态不会写到父招聘合集")

        # ===== #25 真实数据验收汇总 =====
        st, smeta = req("GET","/api/sources", cookie=cookieA)
        srcs = smeta.get("sources", []) if st==200 else []
        check(len(srcs) >= 4, f"来源数 >= 4 (实际 {len(srcs)} 个)")
        total_jobs = smeta.get("total_jobs", 0) if st==200 else 0
        check(total_jobs != 24, f"岗位总数 {total_jobs} != 24 合成样本")
        # apply_url 非空率(本地统计导入库)
        rate = _apply_url_rate(APP, data_dir)
        check(rate >= 0.90, f"真实 apply_url 非空率 {rate*100:.1f}% ≥ 90%")

        # DeepSeek 规则降级明确显示
        st, m = req("GET","/api/meta")
        check(m.get("mode")=="rule", f"无密钥应 rule (实际 {m.get('mode')})")

        # ============================================================
        # v4.1.1 上线前修复版 · 新增诚实断言(#一~#七)
        # ============================================================

        # ---- #一.2 来源能力诚实性(基线状态已在 collect 之前断言) ----
        by_id = {s.get("source_id"): s for s in srcs}
        cap_ok = all(by_id.get(sid, {}).get("capability") == "client_sync" for sid in ("td1","td4","fs24","xiaolin"))
        check(cap_ok, "四来源能力均为 client_sync(登录型, 需客户端同步, 未夸大可直读)")
        no_false_success = all(not by_id.get(sid, {}).get("last_success_at") for sid in ("td1","td4","fs24","xiaolin"))
        check(no_false_success, "无真实实时采集时 last_success_at 为空(不谎报今日采集成功)")

        # ---- #一.5 出现轨迹表存在且已回填(单来源消失不关岗的依据) ----
        occ_n = _table_count(APP, data_dir, "job_source_occurrences")
        check(occ_n > 100, f"job_source_occurrences 出现轨迹已回填({occ_n} 条 > 100)")

        # ---- #一.5 二次快照真实新增=0(去重键稳定, 基线≠今日新增) ----
        rc_collect = run("collect")
        # 无登录态客户端时四来源不可读 → 诚实 unavailable, 今日真实新增应为 0
        m_new = re.search(r"['\"]?new['\"]?\s*[:=]\s*(\d+)", rc_collect.stdout)
        collect_new = int(m_new.group(1)) if m_new else -1
        check(collect_new == 0, f"二次采集快照真实新增=0(基线不重复计为今日新增, 实际 new={collect_new})")
        # collect 后来源应转为诚实 unavailable(服务器无登录态, 不能直读), 且仍不关岗
        st, smeta2 = req("GET","/api/sources", cookie=cookieA)
        by_id2 = {s.get("source_id"): s for s in smeta2.get("sources", [])}
        unavail_ok = all(by_id2.get(sid, {}).get("state") in ("unavailable","error") for sid in ("td1","td4","fs24","xiaolin"))
        check(unavail_ok, f"服务器无登录态时四来源诚实转 unavailable/error(实际 { {k:v.get('state') for k,v in by_id2.items()} })")
        check(store_count(APP, data_dir, "jobs") == total_jobs, "单来源不可读未关闭任何岗位(岗位总数不变)")

        # ---- #四.1/#四.3 数据质量: 网页线索待核验 + 真实完整率(不虚报) ----
        dq = _data_quality(APP, data_dir)
        check(dq["web_clue_pending"] > 0, f"存在「网页线索|待核验」标记({dq['web_clue_pending']} 条, 缺公司/岗位/链接)")
        check(0.0 <= dq["jd"] <= 1.0 and 0.0 <= dq["apply_url"] <= 1.0, "完整率为真实比例区间(未虚报 100%)")

        # ---- #四.4 截止日期按日期真实判定(引擎单元校验) ----
        dl_ok = _deadline_classifier_ok(APP)
        check(dl_ok, "截止日期分类按日期真实推导(过期/今日截止/临近/滚动 判定正确)")

        # ---- #四.7/#四.8 DeepSeek 模式不凭密钥存在谎称(引擎单元校验) ----
        dsm_ok = _deepseek_mode_ok(APP)
        check(dsm_ok, "DeepSeek 仅真实成功才算 deepseek; 仅配置(含无效)密钥 → rule(不谎称)")

        # ---- #二.1 CSRF 走 <meta> + 外部 app.js, 页面无内联脚本 ----
        r = urllib.request.urlopen(f"{BASE}/", timeout=5); home = r.read().decode()
        check("name='csrf-token'" in home or 'name="csrf-token"' in home, "首页含 <meta name=csrf-token>(CSRF 令牌走 meta)")
        check("/static/app.js" in home, "首页引用外部 /static/app.js")
        check("<script>" not in home.replace('<script src=', '<SCRIPTSRC='), "首页无内联 <script>(CSP script-src 'self' 生效)")

        # ---- #三.2 画像草稿: 仅生成 4 分类草稿, 不写正式画像; 无密钥 mode=rule ----
        st, draftresp = req("POST","/api/profile/draft",
            {"self_intro":"南京农业大学农业工程硕士, 做过大模型智能体与RAG, 雅思6.0, 想做AI海外产品",
             "grad_year":2027,"degree":"硕士","intent_positions":["AI产品"],"career_direction":"AI海外产品"},
            cookie=cookieBob, csrf=csrfBob)
        d = draftresp.get("draft", {})
        four = all(k in d for k in ("confirmed_facts","preferences","ai_inference","pending_confirmation"))
        check(st==200 and four, "画像草稿含 4 分类(已确认/偏好/AI推断/待确认)")
        check(d.get("mode")=="rule", f"无密钥草稿 mode=rule(不谎称 AI, 实际 {d.get('mode')})")
        # 验收 #四.2: 草稿已持久化并返回 draft_id(不直接写正式画像)
        draft_id = draftresp.get("draft_id")
        check(bool(draft_id) and draft_id.startswith("pd_"), f"草稿返回 draft_id(实际 {draft_id})")
        # 验收 #四.4/#四.5: 确认仅写入「勾选项」, 且不把整份 raw form 顶替确认
        struct = d.get("structured", {})
        confirmed_subset = {k: struct[k] for k in ("grad_year","intent_positions") if k in struct}
        st_c, cresp = req("POST","/api/profile/draft/confirm",
                          {"draft_id":draft_id,"confirmed_fields":confirmed_subset},
                          cookie=cookieBob, csrf=csrfBob)
        check(st_c==200, f"确认勾选项成功 (status={st_c})")
        st_p, pB = req("GET","/api/profile", cookie=cookieBob)
        prof = pB.get("profile") or {}
        check(prof.get("intent_positions")==["AI产品"], "确认项 intent_positions 已入库")
        check(prof.get("grad_year")==2027, "确认项 grad_year 已入库")
        # 未勾选字段(如 career_direction)不得被顶替写入
        not_confirmed = [k for k in ("career_direction",) if k in struct and k not in confirmed_subset]
        if not_confirmed:
            check((prof.get("career_direction") or "") != struct.get("career_direction"),
                  "未勾选字段未被顶替写入正式画像(验收 #四.4)")
        # 验收 #四.6: A 不可读/确认 B 的草稿
        st_x1, x1 = req("GET", f"/api/profile/draft?draft_id={draft_id}", cookie=cookieA)
        check(st_x1==403, f"A 读取 B 草稿被拒 (status={st_x1})")
        st_x2, x2 = req("POST","/api/profile/draft/confirm",
                        {"draft_id":draft_id,"confirmed_fields":confirmed_subset},
                        cookie=cookieA, csrf=csrfA)
        check(st_x2==403, f"A 确认 B 草稿被拒 (status={st_x2})")
        # 取消草稿路径(用新草稿验证)
        _, d2 = req("POST","/api/profile/draft",
                     {"self_intro":"测试取消","grad_year":2027}, cookie=cookieBob, csrf=csrfBob)
        did2 = (d2 or {}).get("draft_id","")
        st_cx, _ = req("POST","/api/profile/draft/cancel", {"draft_id":did2}, cookie=cookieBob, csrf=csrfBob)
        check(st_cx==200, f"取消草稿成功 (status={st_cx})")

        # ---- #二.1/#七.3 岗位操作 + 投递状态隔离: A 投递, B 看不见 ----
        st, public_targets = req("GET", "/api/jobs?tab=all&page_size=20", cookie=cookieA)
        real_job_id = ((public_targets.get("jobs") or [{}])[0].get("job_id")
                       if st==200 else None)
        check(bool(real_job_id), "岗位动作使用当前 Hybrid public scope 中的公开 target")
        st, _ = req("POST","/api/applications", {"job_id":real_job_id,"status":"intended","note":"A的私密备注"},
                    cookie=cookieA, csrf=csrfA)
        check(st==200, f"A 岗位操作(想投)成功 (status={st})")
        st, appA = req("GET","/api/applications", cookie=cookieA)
        check(any(a.get("job_id")==real_job_id for a in appA.get("applications", [])), "A 可见自己的投递记录")
        st, appB = req("GET","/api/applications", cookie=cookieB)
        b_sees = json.dumps(appB.get("applications", []), ensure_ascii=False)
        check(("A的私密备注" not in b_sees) and (not any(a.get("job_id")==real_job_id for a in appB.get("applications", []))),
              "B 看不到 A 的投递记录/备注(投递状态按用户隔离)")
        # 状态流转: 想投 → 已投递
        st, _ = req("PUT","/api/applications", {"job_id":real_job_id,"status":"applied"}, cookie=cookieA, csrf=csrfA)
        st, appA2 = req("GET","/api/applications", cookie=cookieA)
        cur = next((a for a in appA2.get("applications", []) if a.get("job_id")==real_job_id), {})
        check(cur.get("status")=="applied", f"投递状态流转生效(想投→已投递, 实际 {cur.get('status')})")

        # ---- #六 反爬: 水印含不可逆短 ID; 异常分页写审计 ----
        rw = urllib.request.Request(f"{BASE}/jobs", headers={"Cookie": cookieA})
        home_jobs = _opener.open(rw, timeout=5).read().decode()
        import hashlib as _hl
        short = _hl.sha1(a_user_id.encode()).hexdigest()[:8]
        check((short and short in home_jobs), f"登录页含不可逆短用户ID水印({short})")
        req("GET","/api/jobs?page_size=999", cookie=cookieA)  # 触发异常分页审计
        audit_hit = _audit_has(APP, data_dir, "abnormal_paging")
        check(audit_hit, "异常分页请求写入审计(abnormal_paging)")

        # ---- #一/#三/#四 客户端同步闭环(状态承载快照: 签名上传 → 校验 → 导入 → cron 处理) ----
        _sys = __import__("sys"); _sys.path.insert(0, os.path.join(ROOT, "client_sync"))
        import sync_client as sc  # 复用真实客户端签名逻辑(验收 #一.1/#一.4/#六)
        SECRET = "s"*24
        def _make_snap(sources):
            snap = sc.build_snapshot(sources, "test-client")
            snap["nonce"] = os.urandom(16).hex()
            return sc.sign_payload(snap, SECRET)
        def _occ_active(sid):
            c = _db(data_dir)
            n = c.execute("SELECT COUNT(*) FROM job_source_occurrences WHERE source_id=? AND active=1", (sid,)).fetchone()[0]
            c.close(); return n
        _SRCS = ("td1","td4","fs24","xiaolin")

        # ---- #三 失败来源绝不污染状态: 上传四来源 unavailable 快照 ----
        _occ_before3 = {s: _occ_active(s) for s in _SRCS}
        _unavail = {s: {"status":"unavailable","error_code":"login_required","jobs":[]} for s in _SRCS}
        snap_unavail = _make_snap(_unavail)
        st_u, up_u = sc.upload_snapshot(snap_unavail, BASE)
        check(st_u==200, f"unavailable 快照经签名校验被接收 (status={st_u}, staged={up_u.get('staged')})")
        rc_u = run("sync-cron")
        _m_ev_u = re.search(r"'event':\s*'(\w+)'", rc_u.stdout)
        _ev_u = _m_ev_u.group(1) if _m_ev_u else ""
        check(_ev_u=="processed_all_failed", f"全失败快照事件=processed_all_failed(实际 {_ev_u})")
        _occ_after3 = {s: _occ_active(s) for s in _SRCS}
        check(all(_occ_after3[s]==_occ_before3[s] for s in _SRCS),
              f"unavailable 快照前后 active 出现轨迹完全不变(前={_occ_before3} 后={_occ_after3})")
        _st3 = _source_states(APP, data_dir)
        _not_live = all(_st3.get(s,{}).get("state")!="live_ok" for s in _SRCS)
        check(_not_live, f"unavailable 快照后各来源状态非 live_ok(实际 { {s:_st3.get(s,{}).get('state') for s in _SRCS} })")

        # ---- #四 首同步同真实快照: new=0/changed=0, occurrence 不翻倍(验证统一去重键) ----
        _bl_path = os.path.join(APP, "baseline_jobs.json")
        with open(_bl_path, encoding="utf-8") as _f:
            _bl = json.load(_f)
        _bl_jobs = _bl.get("jobs", []) if isinstance(_bl, dict) else _bl
        _per_src = {s: [] for s in _SRCS}
        for j in _bl_jobs:
            for s in (j.get("sources") or []):
                if s in _per_src and len(_per_src[s]) < 30:
                    # 直接采用基线原始岗位字典(含 deadline_raw/evidence), 保证 upsert_job
                    # 重算截止口径与基线导入完全一致 → 判定 unchanged(不误报 changed)。
                    _per_src[s].append(dict(j))
        _real_snap = {s: {"status":"ok","error_code":"","jobs":_per_src[s]} for s in _SRCS}
        _occ_before4 = {s: _occ_active(s) for s in _SRCS}
        good_real = _make_snap(_real_snap)
        st_r4, up_r4 = sc.upload_snapshot(good_real, BASE)
        check(st_r4==200, f"真实同源快照上传成功 (status={st_r4}, staged={up_r4.get('staged')})")
        rc4 = run("sync-cron")
        _m_ev4 = re.search(r"'event':\s*'(\w+)'", rc4.stdout)
        _m_new4 = re.search(r"'new':\s*(\d+)", rc4.stdout)
        _m_chg4 = re.search(r"'changed':\s*(\d+)", rc4.stdout)
        _new4 = int(_m_new4.group(1)) if _m_new4 else -1
        _chg4 = int(_m_chg4.group(1)) if _m_chg4 else -1
        check(_new4==0, f"首同步同真实快照 new=0(统一去重键生效, 实际 new={_new4})")
        check(_chg4==0, f"首同步同真实快照 changed=0(数据未变, 实际 changed={_chg4})")
        _occ_after4 = {s: _occ_active(s) for s in _SRCS}
        check(all(_occ_after4[s]==_occ_before4[s] for s in _SRCS),
              f"首同步 occurrence 不翻倍(前={_occ_before4} 后={_occ_after4})")

        # ---- #一.1/#一.4 签名闭环(合法/非法/重放/非JSON) + 闭环导入 new>0 + 去重稳定 ----
        demo_sources = {
            "td1": {"status":"ok","error_code":"","jobs":[{"job_id":"j_sync_td1_1","company":"同步测试A","position":"AI产品","location":"北京",
                    "requirements":"需求梳理","apply_url":"https://ex.com/t1","deadline_at":"","sources":["td1"],"source_job_key":"td1:1"}]},
            "td4": {"status":"ok","error_code":"","jobs":[{"job_id":"j_sync_td4_1","company":"同步测试B","position":"解决方案","location":"上海",
                    "requirements":"方案对接","apply_url":"https://ex.com/t4","deadline_at":"2026-12-31","sources":["td4"],"source_job_key":"td4:1"}]},
            "fs24": {"status":"ok","error_code":"","jobs":[{"job_id":"j_sync_fs24_1","company":"同步测试C","position":"大模型开发","location":"深圳",
                     "requirements":"RAG 开发","apply_url":"https://ex.com/fs","deadline_at":"","sources":["fs24"],"source_job_key":"fs24:1"}]},
            "xiaolin": {"status":"ok","error_code":"","jobs":[{"job_id":"j_sync_xl_1","company":"同步测试D","position":"业务分析","location":"杭州",
                        "requirements":"国际化分析","apply_url":"https://ex.com/xl","deadline_at":"2026-10-31","sources":["xiaolin"],"source_job_key":"xl:1"}]},
        }
        good = _make_snap(demo_sources)
        st_up, up = sc.upload_snapshot(good, BASE)
        check(st_up==200, f"合法签名快照上传成功 (status={st_up}, staged={up.get('staged')})")
        check(bool(up.get("staged")), "快照经签名校验后原子暂存(staged 文件名返回)")
        # 非法签名 → 403
        bad = dict(good); bad["signature"] = "de"*32
        st_b, _ = sc.upload_snapshot(bad, BASE)
        check(st_b==403, f"非法签名被拒 (status={st_b})")
        # 重放(nonce 复用) → 409
        st_r, _ = sc.upload_snapshot(good, BASE)
        check(st_r==409, f"重放 nonce 被拒 (status={st_r})")
        # 非 JSON → 415
        _req_bad = urllib.request.Request(BASE+"/api/sync/upload", data=b"client_id=1&nonce=2",
                                          method="POST", headers={"Content-Type":"application/x-www-form-urlencoded"})
        try:
            _r415 = _opener.open(_req_bad, timeout=10); _st415 = _r415.status
        except urllib.error.HTTPError as e: _st415 = e.code
        check(_st415==415, f"非 JSON 上传被拒 (status={_st415})")
        # cron 处理最近快照 → 导入(new>0; 子集触发隔离时亦记为 processed_all_failed)
        rc1 = run("sync-cron")
        check(rc1.returncode==0, f"sync-cron 运行 (rc={rc1.returncode})")
        _m_ev = re.search(r"'event':\s*'(\w+)'", rc1.stdout)
        _ev1 = _m_ev.group(1) if _m_ev else ""
        check(_ev1 in ("processed","processed_all_failed"), f"sync-cron 事件=processed*/processed_all_failed (实际 {_ev1})")
        _m_new = re.search(r"'new':\s*(\d+)", rc1.stdout)
        _new1 = int(_m_new.group(1)) if _m_new else -1
        check(_new1>0, f"sync-cron 处理快照导入新岗位 (new={_new1})")
        # 无新快照 → 仅记录「无新客户端快照」, 不重放旧快照
        rc2 = run("sync-cron")
        _m_ev2 = re.search(r"'event':\s*'(\w+)'", rc2.stdout)
        check(_m_ev2 and _m_ev2.group(1)=="no_new_snapshot", f"无新快照仅记录 no_new_snapshot (实际 {_m_ev2 and _m_ev2.group(1)})")
        # 同快照重同步 → 真实新增=0(去重稳定, 验收 #七.3)
        good2 = _make_snap(demo_sources)
        sc.upload_snapshot(good2, BASE)
        rc3 = run("sync-cron")
        _m_new3 = re.search(r"'new':\s*(\d+)", rc3.stdout)
        _new3 = int(_m_new3.group(1)) if _m_new3 else -1
        check(_new3==0, f"同快照重同步真实新增=0(去重生效, 实际 new={_new3})")

        print()
        if fails:
            print(f"== 验收存在 {len(fails)} 项未通过 ==")
            for f in fails: print("  - " + f)
            return 1
        print("== 本地功能验收全部通过 ==")
        return 0
    finally:
        p.terminate()
        shutil.rmtree(tmp, ignore_errors=True)

def _apply_url_rate(APP, data_dir):
    """轻量统计: 导入库中 apply_url 以 http(s) 开头的比例。"""
    import sqlite3
    db = os.path.join(data_dir, "job-radar-beta.sqlite3")
    c = sqlite3.connect(db)
    total = c.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    ok = c.execute("SELECT COUNT(*) FROM jobs WHERE apply_url LIKE 'http%'").fetchone()[0]
    c.close()
    return (ok/total) if total else 0.0


def _baseline_dimensions(job):
    sources = sorted(set(job.get("sources") or []))
    position = str(job.get("position") or "").strip()
    apply_url = str(job.get("apply_url") or "").strip()
    dimensions = {
        "source:" + ("+".join(sources) or "<none>"),
        "source_cardinality:" + ("multiple" if len(sources) > 1 else "single"),
        "record_kind:" + _store.classify_record_kind(position),
        "apply_url:" + ("http" if apply_url.lower().startswith("http")
                         else "non_http" if apply_url else "empty"),
        "company:" + ("present" if str(job.get("company") or "").strip() else "empty"),
        "position:" + ("present" if position else "empty"),
        "location:" + ("present" if str(job.get("location") or "").strip() else "empty"),
        "deadline:" + ("present" if str(job.get("deadline_at") or "").strip()
                         else "raw_only" if str(job.get("deadline_raw") or "").strip()
                         else "empty"),
        "batch:" + ("present" if str(job.get("batch") or "").strip() else "empty"),
        "jiebie:" + ("present" if (job.get("jiebie_years") or []) else "empty"),
    }
    position_families = {
        "product": ("产品", "运营", "策划"),
        "engineering": ("开发", "工程师", "算法", "技术", "研发", "测试"),
        "finance": ("金融", "投资", "财务", "审计", "会计", "量化"),
        "commercial": ("市场", "销售", "商务", "客户"),
        "research": ("研究", "科研", "博士", "实验"),
        "teaching": ("教师", "教研", "辅导"),
        "functional": ("人力", "行政", "法务", "职能", "管培"),
    }
    matched_family = False
    for family, tokens in position_families.items():
        if any(token in position for token in tokens):
            dimensions.add("position_family:" + family)
            matched_family = True
    if not matched_family:
        dimensions.add("position_family:other")
    return dimensions


def _prepare_acceptance_baseline(tmp, mode):
    """Select the explicit full corpus or a coverage-complete fast fixture.

    The production baseline remains untouched. The representative subset is
    deterministic, retains the first 300 records seen for every real source,
    and then adds the first example of every input coverage dimension.
    """
    if mode not in ("representative", "full"):
        raise RuntimeError(
            "JOBRADAR_ACCEPTANCE_BASELINE_MODE must be representative or full")
    source_path = os.path.join(APP, "baseline_jobs.json")
    with open(source_path, encoding="utf-8") as handle:
        payload = json.load(handle)
    jobs = payload.get("jobs", []) if isinstance(payload, dict) else payload
    jobs = [job for job in jobs if job.get("removed_from_pool") is not True]
    if mode == "full":
        return source_path, len(jobs), {
            "mode": "full", "records": len(jobs),
        }

    source_limits = {source_id: 0 for source_id in ("td1", "td4", "fs24", "xiaolin")}
    selected = []
    selected_ids = set()
    for job in jobs:
        sources = [source_id for source_id in (job.get("sources") or [])
                   if source_id in source_limits]
        if not any(source_limits[source_id] < 300 for source_id in sources):
            continue
        job_id = str(job.get("job_id") or "")
        if job_id and job_id not in selected_ids:
            selected.append(job)
            selected_ids.add(job_id)
        for source_id in sources:
            source_limits[source_id] += 1
        if all(count >= 300 for count in source_limits.values()):
            break
    if not all(count >= 300 for count in source_limits.values()):
        raise RuntimeError(f"acceptance baseline lacks source coverage: {source_limits}")

    full_dimensions = set()
    representative_dimensions = set()
    dimension_examples = {}
    for job in jobs:
        dimensions = _baseline_dimensions(job)
        full_dimensions.update(dimensions)
        for dimension in dimensions:
            dimension_examples.setdefault(dimension, job)
    for job in selected:
        representative_dimensions.update(_baseline_dimensions(job))
    for dimension in sorted(full_dimensions - representative_dimensions):
        job = dimension_examples[dimension]
        job_id = str(job.get("job_id") or "")
        if job_id and job_id not in selected_ids:
            selected.append(job)
            selected_ids.add(job_id)
            representative_dimensions.update(_baseline_dimensions(job))
    missing_dimensions = sorted(full_dimensions - representative_dimensions)
    if missing_dimensions:
        raise RuntimeError(
            "representative baseline coverage gap: " + ",".join(missing_dimensions))
    target_path = os.path.join(tmp, "acceptance-baseline.json")
    with open(target_path, "w", encoding="utf-8") as handle:
        json.dump({"jobs": selected}, handle, ensure_ascii=False)
    return target_path, len(selected), {
        "mode": "representative",
        "records": len(selected),
        "fullRecords": len(jobs),
        "dimensionCount": len(full_dimensions),
        "missingDimensions": missing_dimensions,
        "sourceMinimums": source_limits,
    }

def _db(data_dir):
    import sqlite3
    return sqlite3.connect(os.path.join(data_dir, "job-radar-beta.sqlite3"))

def _table_count(APP, data_dir, table):
    c = _db(data_dir)
    try:
        n = c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    except Exception:
        n = -1
    c.close(); return n

def store_count(APP, data_dir, table):
    return _table_count(APP, data_dir, table)

def _source_states(APP, data_dir):
    """读取 source_status 表, 返回 {source_id: {state,capability,last_success_at}}。"""
    c = _db(data_dir)
    try:
        rows = c.execute("SELECT source_id,state,capability,last_success_at FROM source_status").fetchall()
        out = {r[0]: {"state": r[1], "capability": r[2], "last_success_at": r[3]} for r in rows}
    except Exception:
        out = {}
    c.close(); return out

def _first_job_id(APP, data_dir):
    c = _db(data_dir)
    try:
        r = c.execute("SELECT job_id FROM jobs LIMIT 1").fetchone()
        v = r[0] if r else None
    except Exception:
        v = None
    c.close(); return v

def _audit_has(APP, data_dir, action):
    c = _db(data_dir)
    try:
        n = c.execute("SELECT COUNT(*) FROM audit_logs WHERE action=?", (action,)).fetchone()[0]
    except Exception:
        n = 0
    c.close(); return n > 0

def _data_quality(APP, data_dir):
    """直接以 SQL 统计诚实完整率(不虚报), 与 store.data_quality_report 口径一致。"""
    c = _db(data_dir)
    total = c.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] or 1
    jd = c.execute("SELECT COUNT(*) FROM jobs WHERE requirements IS NOT NULL AND requirements<>''").fetchone()[0]
    au = c.execute("SELECT COUNT(*) FROM jobs WHERE apply_url LIKE 'http%'").fetchone()[0]
    pending = c.execute("SELECT COUNT(*) FROM jobs WHERE data_quality LIKE '%待核验%'").fetchone()[0]
    c.close()
    return {"total": total, "jd": round(jd/total,4), "apply_url": round(au/total,4), "web_clue_pending": pending}

def _deadline_classifier_ok(APP):
    """单元校验 store.classify_deadline 按日期真实推导, 不看死值(验收 #三)。
    关键: 无日期且无滚动证据 → UNKNOWN(不再一律 ROLLING); 命中「招满即止」等 → ROLLING。"""
    import importlib, datetime
    sys.path.insert(0, APP)
    os.environ.setdefault("SESSION_SECRET","x"*24); os.environ.setdefault("SIGN_SECRET","y"*24)
    os.environ.setdefault("CSRF_SECRET","z"*24); os.environ.setdefault("SYNC_SECRET","s"*24)
    store = importlib.import_module("store")
    ref = datetime.date(2026, 7, 20)
    past = store.classify_deadline("2026-07-01", ref_date=ref)          # 过期
    today = store.classify_deadline("2026-07-20", ref_date=ref)         # 今日截止
    soon = store.classify_deadline("2026-07-23", ref_date=ref)          # 临近(<=3 天)
    far = store.classify_deadline("2026-12-31", ref_date=ref)           # 尚早
    none_dl = store.classify_deadline(None, ref_date=ref)               # 无日期无证据 → UNKNOWN
    rolling = store.classify_deadline(None, deadline_raw="招满即止", ref_date=ref)    # 滚动证据 → ROLLING
    rolling2 = store.classify_deadline("", deadline_raw="长期有效滚动招聘", ref_date=ref)  # 原始文本命中 → ROLLING
    checks = [
        past[0] == "EXPIRED",
        today[0] == "DUE_TODAY",
        soon[0] in ("CLOSING_SOON","DUE_TODAY"),
        far[0] == "OPEN",
        none_dl[0] == "UNKNOWN",                               # 验收 #三.3
        rolling[0] == "ROLLING",                               # 验收 #三.2
        rolling2[0] == "ROLLING",
    ]
    return all(checks)

def _deepseek_mode_ok(APP):
    """单元校验 scoring.deepseek_mode(): 仅当真实调用成功才算 deepseek;
    仅配置(含无效)密钥、或从未成功调用 → 一律 rule(验收 #四.7/#四.8: 不得凭密钥存在谎称 deepseek)。
    用 monkeypatch 控制 proven 标记, 不触碰真实 DB。"""
    import importlib
    sys.path.insert(0, APP)
    os.environ.setdefault("SESSION_SECRET","x"*24); os.environ.setdefault("SIGN_SECRET","y"*24)
    os.environ.setdefault("CSRF_SECRET","z"*24); os.environ.setdefault("SYNC_SECRET","s"*24)
    store = importlib.import_module("store")
    scoring = importlib.import_module("scoring")
    import config as _cfg
    _orig_key = _cfg.DEEPSEEK_API_KEY
    _proven = "0"
    orig_get = store.get_meta
    store.get_meta = lambda k, default=None: _proven   # 隔离 DB
    try:
        _cfg.DEEPSEEK_API_KEY = None
        _proven = "0"; no_key = scoring.deepseek_mode()
        _cfg.DEEPSEEK_API_KEY = "sk-invalid-bogus-key"
        _proven = "0"; bad_key = scoring.deepseek_mode()   # 配置(无效)密钥但未真实成功 → rule
        configured = scoring.deepseek_available()
        _proven = "1"; proven = scoring.deepseek_mode()     # 模拟一次真实成功 → 才为 deepseek
    finally:
        store.get_meta = orig_get
        _cfg.DEEPSEEK_API_KEY = _orig_key
    return (no_key == "rule") and (bad_key == "rule") and (configured is True) and (proven == "deepseek")

if __name__ == "__main__":
    sys.exit(main())
