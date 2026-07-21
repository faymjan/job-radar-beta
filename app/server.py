# -*- coding: utf-8 -*-
"""job-radar-beta v4.1 · HTTP 服务(标准库, 无外部依赖)。

路由: 页面(服务端渲染) + JSON API + 静态资源。
安全:
- CORS 仅放行 https://jobradar.rice.vin; 会话 Cookie 设 Secure/HttpOnly/SameSite;
  登录响应体不含 session_id(仅经 HttpOnly Cookie 下发); 写操作校验 CSRF。
- 授权(验收 #10/#13): /jobs /today /profile /applications /job/<id> /sources 及所有 job 详情
  均要求登录; 未登录页面跳转 /login, API 返回 401; 未授权用户拿不到岗位数据/apply_url/来源。
- 限流与冻结(验收 #11): 登录/注册/邀请赎回/分页读取均走 SQLite 计数限流, 连续失败触发冻结。
- 审计(验收 #14): 异常分页、批量访问尝试、连续失败均写审计。
"""
import json, os, re, urllib.parse, secrets, time, hmac, hashlib, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import config, store, auth, scoring, pages

SECURE_COOKIE = os.environ.get("SECURE_COOKIE", "1") != "0"

def _job_public(job):
    """Stable v2 representation; never includes user data from another account."""
    if not job: return None
    out = dict(job)
    for key, fallback in (("sources", []), ("jiebie_years", [])):
        if isinstance(out.get(key), str):
            try: out[key] = json.loads(out[key] or "[]")
            except Exception: out[key] = fallback
    return out

def _send_json(h, code, obj, extra=None):
    body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    h.send_response(code)
    h.send_header("Content-Type", "application/json; charset=utf-8")
    h.send_header("X-Robots-Tag", "noindex, nofollow, noarchive, nosnippet")
    h.send_header("Cache-Control", "private, no-store")   # v4.2.1: 动态JSON不缓存
    h.send_header("Pragma", "no-cache")
    h.send_header("X-Frame-Options", "DENY")
    h.send_header("Content-Security-Policy", "frame-ancestors 'none'")
    h.send_header("Access-Control-Allow-Origin", config.ALLOWED_ORIGIN)
    h.send_header("Access-Control-Allow-Credentials", "true")
    h.send_header("Access-Control-Allow-Headers", "Content-Type, X-CSRF-Token")
    h.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, OPTIONS")
    h.send_header("Content-Length", str(len(body)))
    if extra:
        for k, v in extra.items(): h.send_header(k, v)
    h.end_headers(); h.wfile.write(body)

def _draft_public(d):
    """把 profile_drafts 行转成对外负载; 不暴露任何超出草稿本身的敏感字段。"""
    structured = json.loads(d.get("structured") or "{}")
    return {
        "mode": d.get("mode"),
        "status": d.get("status"),
        "raw_summary": d.get("raw_summary", ""),
        "structured": structured,
        "created_at": d.get("created_at"),
    }

def _send_html(h, html, code=200):
    body = html.encode("utf-8")
    h.send_response(code)
    h.send_header("Content-Type", "text/html; charset=utf-8")
    h.send_header("X-Robots-Tag", "noindex, nofollow, noarchive, nosnippet")   # v4.2.1: HTML也不索引
    h.send_header("Cache-Control", "private, no-store")   # v4.2.1: 动态HTML不缓存
    h.send_header("Pragma", "no-cache")
    h.send_header("X-Frame-Options", "DENY")
    h.send_header("Content-Security-Policy",
                  "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                  "img-src 'self' data:; frame-ancestors 'none'")
    h.send_header("Access-Control-Allow-Origin", config.ALLOWED_ORIGIN)
    h.send_header("Content-Length", str(len(body)))
    h.end_headers(); h.wfile.write(body)

def _client_ip(req):
    # v4.2.1: 仅当 TCP 对端为可信反代(127.0.0.1/::1)时信任 X-Forwarded-For;
    # 否则使用对端地址, 防止客户端伪造 XFF 改变限流身份。
    peer = req.client_address[0]
    if peer in ("127.0.0.1", "::1"):
        fwd = req.headers.get("X-Forwarded-For", "")
        if fwd:
            return fwd.split(",")[0].strip()
    return peer

def _session_of(req):
    cookie = req.headers.get("Cookie", "")
    m = [p.strip() for p in cookie.split(";") if p.strip().startswith("sid=")]
    return m[0].split("=", 1)[1].strip() if m else None

def _cookie_header(signed_sid, max_age=86400):
    parts = [f"sid={signed_sid}", "Path=/", "HttpOnly", "SameSite=Lax", f"Max-Age={max_age}"]
    if SECURE_COOKIE:
        parts.append("Secure")
    return "; ".join(parts)

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", config.ALLOWED_ORIGIN)
        self.send_header("Access-Control-Allow-Credentials", "true")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-CSRF-Token")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, OPTIONS")
        self.end_headers()

    def _body_raw(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        raw = self.rfile.read(n) if n else b""
        try:
            parsed = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            parsed = {}
        return raw, parsed

    def _body(self):
        _, p = self._body_raw()
        return p

    # ---- 鉴权辅助 ----
    def _require_session(self):
        sid = _session_of(self)
        if not sid: return None, _send_json(self, 401, {"error": "no_session"})
        s = store.get_session(sid)
        if not s: return None, _send_json(self, 403, {"error": "session_invalid"})
        return s, None

    def _require_csrf(self, s):
        csrf = self.headers.get("X-CSRF-Token", "")
        if not auth.verify_csrf(csrf, s.get("csrf_token")):
            return _send_json(self, 403, {"error": "csrf_invalid"})
        return None

    def _optional_session(self):
        sid = _session_of(self)
        if not sid: return None
        return store.get_session(sid)

    def _require_session_or_redirect(self):
        """页面用: 未登录跳转 /login; 返回 (session_or_None, redirected_bool)。"""
        sid = _session_of(self)
        if not sid:
            self._redirect("/login")
            return None, True
        s = store.get_session(sid)
        if not s:
            self._redirect("/login")
            return None, True
        return s, False

    def _rate(self, bucket, key):
        """检查限流并消费一次计数; 超限返回 (False, retry_after) 并审计失败(喂冻结)。
        v4.2.1: 允许后立即 rate_record 消费一次计数, 修复读取端点计数长期为0。"""
        allowed, retry = store.rate_allowed(bucket, key)
        if not allowed:
            store.rate_note_failure(bucket, key, ip=_client_ip(self))
            return False, retry
        store.rate_record(bucket, key)   # 消费一次计数(滑动窗口)
        return True, 0

    def _redirect(self, location):
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _norm_profile_fields(self, fields):
        """把画像表单字段规整为 DB 存储形态(列表/字典/布尔)。"""
        for jk in ("intent_positions","intent_industries","intent_cities","excluded_positions"):
            v = fields.get(jk)
            if isinstance(v, str):
                fields[jk] = [x.strip() for x in v.split(",") if x.strip()]
        for bk in ("accept_sales","accept_travel","accept_onsite","accept_shift"):
            fields[bk] = 1 if fields.get(bk) else 0
        exp = fields.get("experiences")
        if isinstance(exp, str):
            fields["experiences"] = [x.strip() for x in exp.split("\n") if x.strip()]
        elif exp is None:
            fields["experiences"] = []
        lang = fields.get("languages")
        if isinstance(lang, str):
            try: fields["languages"] = json.loads(lang) if lang.strip() else {}
            except Exception: fields["languages"] = {}
        elif lang is None:
            # 客户端未显式提交 languages 时移除该键, 使 upsert_profile 能从 self_intro 兜底抽取
            # (若强制置 {} 会覆盖自我介绍中的语言信息, 令自动抽取成为死代码)。
            fields.pop("languages", None)
        w = fields.get("pref_weights")
        if isinstance(w, str):
            try: fields["pref_weights"] = json.loads(w) if w.strip() else {}
            except Exception: fields["pref_weights"] = {}
        elif w is None:
            fields["pref_weights"] = {}
        return fields

    # ---------------- GET ----------------
    def do_GET(self):
        try:
            u = urllib.parse.urlparse(self.path)
            if u.path == "/robots.txt":
                # v4.2.1: 标准根路径 robots.txt(未登录也返回200, 不跳转)
                body = b"User-agent: *\nDisallow: /\n"
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers(); self.wfile.write(body)
                return
            if u.path == "/api/health":
                ok, detail = store.health_check_rw()
                mode = scoring.deepseek_mode()   # 仅真实成功才算 deepseek, 不凭密钥存在谎称(验收 #四.8)
                # v4.2.1: 最小化 health(不返回 db 路径/deploy_kind/deepseek_configured 等内部状态)
                return _send_json(self, 200 if ok else 500,
                    {"ok": ok, "mode": mode, "version": config.MODEL_VERSION})
            if u.path == "/api/meta":
                mode = scoring.deepseek_mode()   # 同上, 不凭密钥存在谎称(验收 #四.8)
                # v4.2.1: 最小化 meta(不返回 deepseek_configured/allowed_origin 等非必要状态)
                return _send_json(self, 200, {"domain": config.DOMAIN,
                    "mode": mode, "model_version": config.MODEL_VERSION})
            if u.path == "/api/robots.txt":
                return _send_json(self, 200, {"robots": "User-agent: *\nDisallow: /api/\nDisallow: /static/\n"})
            if u.path.startswith("/static/"):
                return self._static(u.path)
            # ---- API(除公开探活外均需登录) ----
            if u.path.startswith("/api/"):
                s, err = self._require_session()
                if err: return
                uid = s["user_id"]
                if u.path == "/api/v2/session":
                    user = store.get_user_by_id(uid)
                    return _send_json(self, 200, {"user":{"displayName":user.get("display_name","") if user else ""},"csrfToken":s.get("csrf_token","")})
                if u.path == "/api/v2/jobs":
                    q = urllib.parse.parse_qs(u.query)
                    try: page = max(1, int(q.get("page", ["1"])[0] or 1))
                    except ValueError: page = 1
                    try: req_ps = int(q.get("pageSize", q.get("page_size", ["20"]))[0] or 20)
                    except ValueError: req_ps = 20
                    ok, retry = self._rate("api_jobs", uid)
                    if not ok: return _send_json(self, 429, {"error":{"code":"rate_limited","message":"请求过于频繁"},"retryAfter":retry})
                    page_size = max(1, min(req_ps, config.ABUSE_PAGE_SIZE))
                    filters = {k: q.get(k, [""])[0] for k in ("keyword","company","location","position","jiebie","deadline_status","source","sort","app_status","rec_level")}
                    filters["_uid"] = uid
                    jobs, total, page, page_size = store.search_jobs(filters, page, page_size)
                    app_map = store.get_application_status_map(uid)
                    items = []
                    for row in jobs:
                        item = _job_public(row); item["applicationStatus"] = app_map.get(row["job_id"], "")
                        items.append(item)
                    return _send_json(self, 200, {"items":items,"page":page,"pageSize":page_size,"total":total,"totalPages":max(1,(total+page_size-1)//page_size)})
                if u.path == "/api/v2/job-filters":
                    return _send_json(self, 200, {"deadlineStatuses":["OPEN","CLOSING_SOON","DUE_TODAY","ROLLING","UNKNOWN","EXPIRED","OFFICIAL_CLOSED"],"applicationStatuses":list(store.VALID_APP_STATUSES),"sources":[{"value":x["id"],"label":x["name"]} for x in config.SOURCES],"pageSizes":[20,40]})
                if u.path.startswith("/api/v2/jobs/"):
                    job_id = urllib.parse.unquote(u.path[len("/api/v2/jobs/"):])
                    ok, retry = self._rate("api_job_detail", uid)
                    if not ok: return _send_json(self, 429, {"error":{"code":"rate_limited","message":"请求过于频繁"},"retryAfter":retry})
                    job = store.get_job(job_id)
                    if not job: return _send_json(self, 404, {"error":{"code":"job_not_found","message":"岗位不存在"}})
                    match = store.get_user_match(uid, job_id)
                    app = next((a for a in store.get_applications(uid) if a["job_id"] == job_id), None)
                    return _send_json(self, 200, {"job":_job_public(job),"match":match,"application":app})
                if u.path == "/api/v2/applications":
                    return _send_json(self, 200, {"items":store.get_applications(uid)})
                if u.path == "/api/v2/profile":
                    profile = store.get_profile(uid)
                    return _send_json(self, 200, {"profile":profile,"hasProfile":profile is not None})
                if u.path == "/api/jobs":
                    q = urllib.parse.parse_qs(u.query)
                    tab = q.get("tab", ["for_me"])[0]
                    page = int(q.get("page", ["1"])[0] or 1)
                    req_ps = int(q.get("page_size", ["20"])[0] or 20)
                    ok, retry = self._rate("api_jobs", uid)
                    if not ok:
                        return _send_json(self, 429, {"error": "rate_limited", "retry_after": retry})
                    if req_ps > config.ABUSE_PAGE_SIZE:
                        store.audit(uid, "user", "abnormal_paging",
                                    detail=f"请求 page_size={req_ps} 超过上限 {config.ABUSE_PAGE_SIZE}")
                    page_size = max(1, min(req_ps, config.ABUSE_PAGE_SIZE))
                    filters = {
                        "tab": tab,
                        "company": q.get("company", [""])[0], "location": q.get("location", [""])[0],
                        "position": q.get("position", [""])[0], "rec_level": q.get("rec_level", [""])[0],
                        "deadline_status": q.get("deadline_status", [""])[0], "app_status": q.get("app_status", [""])[0],
                    }
                    matches, total, page, page_size = store.search_matches(uid, filters=filters, page=page, page_size=page_size)
                    return _send_json(self, 200, {"jobs": matches, "tab": tab,
                                                  "page": page, "page_size": page_size, "total": total})
                if u.path == "/api/today":
                    ok, retry = self._rate("api_today", uid)
                    if not ok:
                        return _send_json(self, 429, {"error": "rate_limited", "retry_after": retry})
                    return _send_json(self, 200, {"diffs": store.get_today_diffs(), "run": store.get_latest_daily_run(),
                                                  "sources": store.get_source_statuses()})
                if u.path == "/api/profile":
                    p = store.get_profile(uid)
                    return _send_json(self, 200, {"profile": p, "has_profile": p is not None})
                if u.path == "/api/profile/draft":
                    # GET: 按 draft_id 取回本人草稿(防跨用户读取, 验收 #四.6); 缺 draft_id 则返回最近草稿
                    q = urllib.parse.parse_qs(u.query)
                    did = q.get("draft_id", [""])[0]
                    if did:
                        d = store.get_profile_draft(did, uid)
                        if d == "FORBIDDEN":
                            return _send_json(self, 403, {"error": "forbidden_draft"})
                        if d is None:
                            return _send_json(self, 404, {"error": "draft_not_found"})
                        return _send_json(self, 200, {"draft_id": did, "draft": _draft_public(d)})
                    # 无 draft_id: 返回该用户最近一条未完成草稿
                    c = store.conn()
                    r = c.execute("SELECT draft_id FROM profile_drafts WHERE user_id=? AND status='drafted' ORDER BY created_at DESC LIMIT 1", (uid,)).fetchone()
                    c.close()
                    if not r:
                        return _send_json(self, 404, {"error": "no_draft"})
                    d = store.get_profile_draft(r["draft_id"], uid)
                    return _send_json(self, 200, {"draft_id": r["draft_id"], "draft": _draft_public(d)})
                if u.path == "/api/applications":
                    return _send_json(self, 200, {"applications": store.get_applications(uid)})
                if u.path == "/api/sources":
                    ok, retry = self._rate("api_sources", uid)
                    if not ok:
                        return _send_json(self, 429, {"error": "rate_limited", "retry_after": retry})
                    return _send_json(self, 200, {"sources": store.get_source_statuses(),
                                                  "last_run": store.get_latest_daily_run(),
                                                  "total_jobs": store.count_jobs(),
                                                  "active_jobs": store.count_active_jobs()})
                if u.path.startswith("/api/job/"):
                    job_id = urllib.parse.unquote(u.path[len("/api/job/"):])
                    ok, retry = self._rate("api_job_detail", uid)
                    if not ok:
                        return _send_json(self, 429, {"error": "rate_limited", "retry_after": retry})
                    # 连续详情读取探测(验收 #六.4): 接近限流上限即审计
                    if store.rate_count("api_job_detail", uid, config.RATE_LIMITS["api_job_detail"]["window"]) >= 40:
                        store.audit(uid, "user", "consecutive_detail_read",
                                    detail=f"窗口内详情读取接近上限(疑似批量遍历)")
                    j = store.get_job(job_id)
                    if not j: return _send_json(self, 404, {"error": "job_not_found"})
                    return _send_json(self, 200, {"job": j})
                if u.path == "/api/recommend":
                    ok, retry = self._rate("api_jobs", uid)
                    if not ok:
                        return _send_json(self, 429, {"error": "rate_limited", "retry_after": retry})
                    return _send_json(self, 200, {"matches": store.get_user_matches(uid, tab="for_me", page_size=10)})
                return _send_json(self, 404, {"error": "not_found"})
            # ---- 页面(受保护页未登录跳转 /login) ----
            if u.path in ("/", "/index.html"):
                s = self._optional_session()
                user = store.get_user_by_id(s["user_id"]) if s else None
                run = store.get_latest_daily_run()
                sources = store.get_source_statuses()
                csrf = s.get("csrf_token", "") if s else ""
                top = store.get_user_matches(user["user_id"], tab="for_me", page_size=12) if user else []
                return _send_html(self, pages.render_index(user, run, top, sources))
            if u.path == "/login":
                return _send_html(self, pages.render_login())
            # 受保护页面: 必须登录
            s, redirected = self._require_session_or_redirect()
            if redirected: return
            user = store.get_user_by_id(s["user_id"])
            csrf = s.get("csrf_token", "")
            if u.path == "/jobs-next" or u.path.startswith("/jobs-next/"):
                if not config.ENABLE_JOBS_NEXT:
                    return _send_html(self, pages._layout("未启用", "<h1>JobRadar Next 未启用</h1><p><a href='/jobs'>返回旧版职位页</a></p>", user=user), code=404)
                return self._next_app(csrf)
            if u.path == "/jobs":
                q = urllib.parse.parse_qs(u.query)
                page = int(q.get("page", ["1"])[0] or 1)
                req_ps = int(q.get("page_size", ["20"])[0] or 20)
                ok, retry = self._rate("api_jobs", s["user_id"])
                if not ok:
                    return _send_html(self, pages._layout("限流", "<p>请求过于频繁, 请稍后再试。</p>", user=user), code=429)
                if req_ps > config.ABUSE_PAGE_SIZE:
                    store.audit(s["user_id"], "user", "abnormal_paging",
                                detail=f"页面请求 page_size={req_ps} 超过上限")
                page_size = max(1, min(req_ps, config.ABUSE_PAGE_SIZE))
                filters = {k: q.get(k, [""])[0] for k in ("company","location","position","jiebie","rec_level","deadline_status","app_status","sort")}
                jobs, total, page, page_size = store.search_jobs(filters=filters, page=page, page_size=page_size)
                return _send_html(self, pages.render_jobs(user, jobs, page, total, page_size, filters=filters))
            if u.path in ("/for_me", "/closing_soon"):
                tab = "for_me" if u.path == "/for_me" else "closing_soon"
                q = urllib.parse.parse_qs(u.query)
                page = int(q.get("page", ["1"])[0] or 1)
                req_ps = int(q.get("page_size", ["30"])[0] or 30)
                ok, retry = self._rate("api_jobs", s["user_id"])
                if not ok:
                    return _send_html(self, pages._layout("限流", "<p>请求过于频繁, 请稍后再试。</p>", user=user), code=429)
                page_size = max(1, min(req_ps, config.ABUSE_PAGE_SIZE))
                filters = {k: q.get(k, [""])[0] for k in ("company","location","position","rec_level","deadline_status","app_status")}
                filters["tab"] = tab
                matches, total, page, page_size = store.search_matches(s["user_id"], filters=filters, page=page, page_size=page_size)
                return _send_html(self, pages.render_matches(user, matches, page, total, page_size, tab, filters=filters))
            if u.path == "/today":
                ok, retry = self._rate("api_today", s["user_id"])
                if not ok:
                    return _send_html(self, pages._layout("限流", "<p>请求过于频繁, 请稍后再试。</p>", user=user), code=429)
                return _send_html(self, pages.render_today(user, store.get_today_diffs(), store.get_latest_daily_run(), store.get_source_statuses()))
            if u.path == "/profile":
                return _send_html(self, pages.render_profile(user, store.get_profile(user["user_id"])))
            if u.path == "/applications":
                return _send_html(self, pages.render_applications(user, store.get_applications(user["user_id"])))
            if u.path == "/sources":
                ok, retry = self._rate("api_sources", s["user_id"])
                if not ok:
                    return _send_html(self, pages._layout("限流", "<p>请求过于频繁, 请稍后再试。</p>", user=user), code=429)
                return _send_html(self, pages.render_sources(user, store.get_source_statuses(), store.get_latest_daily_run()))
            if u.path.startswith("/job/"):
                ok, retry = self._rate("api_job_detail", s["user_id"])
                if not ok:
                    return _send_html(self, pages._layout("限流", "<p>请求过于频繁, 请稍后再试。</p>", user=user), code=429)
                job_id = urllib.parse.unquote(u.path[len("/job/"):])
                j = store.get_job(job_id)
                if not j: return _send_html(self, pages._layout("未找到", "<p>岗位不存在</p>", user=user), code=404)
                app = store.get_applications(s["user_id"])
                app_map = {a["job_id"]: a for a in app}
                return _send_html(self, pages.render_job(user, j, app=app_map.get(job_id)))
            return _send_html(self, pages._layout("404", "<h1>404</h1><p>页面不存在</p>", user=user))
        except Exception as e:
            import traceback; traceback.print_exc()
            return _send_json(self, 500, {"error": f"server:{e}"})

    # ---------------- POST / PUT ----------------
    def do_POST(self):
        return self._write()

    def do_PUT(self):
        return self._write()

    def _write(self):
        try:
            u = urllib.parse.urlparse(self.path)
            ip = _client_ip(self)
            # ---- 客户端同步上传: 体大小预检(验收 #六: 先看 Content-Length, 超限直接 413,
            #      绝不读取整包再返 413, 避免大请求耗尽内存) ----
            if u.path == "/api/sync/upload":
                try:
                    _cl = int(self.headers.get("Content-Length", "0") or 0)
                except ValueError:
                    _cl = 0
                _max_b = config.SYNC_MAX_BODY_MB * 1024 * 1024
                if _cl > _max_b:
                    return _send_json(self, 413,
                                     {"error": "payload_too_large", "max_mb": config.SYNC_MAX_BODY_MB})
                # 非 JSON 直接拒绝(避免后续解析浪费)
                _ctype = self.headers.get("Content-Type", "") or ""
                if "application/json" not in _ctype:
                    return _send_json(self, 415, {"error": "unsupported_media_type"})
                ok, retry = self._rate("sync_upload", ip)
                if not ok:
                    return _send_json(self, 429, {"error": "rate_limited", "retry_after": retry})
                raw, p = self._body_raw()
                return self._handle_sync_upload(raw, p, ip)
            # ---- 其余 POST: 正常读取 body ----
            raw, p = self._body_raw()
            # ---- 公开: 登录 / 注册 ----
            if u.path == "/api/login":
                ok, retry = self._rate("login", ip)
                if not ok:
                    return _send_json(self, 429, {"error": "rate_limited", "retry_after": retry})
                email = str(p.get("email", "")).strip().lower()
                pwd = str(p.get("password", ""))
                if not email or not pwd:
                    return _send_json(self, 400, {"error": "email_password_required"})
                user = store.get_user_by_email(email)
                if not user or not store.verify_password(user["user_id"], pwd):
                    store.rate_record("login", ip)  # 失败额外计数(防爆破; _rate 已消费一次)
                    store.rate_note_failure("login", ip, ip=ip)
                    store.audit(None, None, "login_fail", detail=f"email={email}")
                    return _send_json(self, 401, {"error": "invalid_credentials"})  # 真实验证失败, 不区分账号/密码
                # v4.2.1: 登录成功不再手动 rate_record(_rate 已消费)
                signed, csrf = store.create_session(user["user_id"],
                    str(p.get("device_id","web"))[:40], ip, self.headers.get("User-Agent",""))
                return _send_json(self, 200, {"ok": True, "user_id": user["user_id"], "csrf_token": csrf},
                                  extra={"Set-Cookie": _cookie_header(signed)})
            if u.path == "/api/register":
                ok, retry = self._rate("register", ip)
                if not ok:
                    return _send_json(self, 429, {"error": "rate_limited", "retry_after": retry})
                code = str(p.get("invite_code", "")).strip()
                email = str(p.get("email", "")).strip().lower()
                pwd = str(p.get("password", ""))
                name = str(p.get("display_name", "")).strip()
                if len(pwd) < 8:
                    return _send_json(self, 400, {"error": "password_too_short"})
                # 原子赎回: 邀请校验 + 用户创建 + 标记已用 在同一事务内完成(验收 #15)
                ph, salt = auth.hash_password(pwd)
                uid, ok_redeem = store.redeem_invite_atomic(code, email, name, ph, salt)
                if not ok_redeem:
                    store.rate_record("register", ip)  # 失败额外计数(防爆破; _rate 已消费一次)
                    store.rate_note_failure("register", ip, ip=ip)
                    inv = store.get_invite(code)
                    if inv is None:
                        return _send_json(self, 400, {"error": "invite_invalid"})
                    if inv["redeemed_at"]:
                        return _send_json(self, 409, {"error": "invite_already_used"})
                    if inv["email"] and inv["email"] != email:
                        return _send_json(self, 400, {"error": "invite_email_mismatch"})
                    if store.get_user_by_email(email):
                        return _send_json(self, 409, {"error": "email_taken"})
                    return _send_json(self, 400, {"error": "invite_invalid"})
                # v4.2.1: 注册成功不再手动 rate_record(_rate 已消费)
                store.audit(uid, "user", "register_via_invite", target_user_id=uid, detail=f"invite={code}")
                signed, csrf = store.create_session(uid, "web", ip, self.headers.get("User-Agent",""))
                return _send_json(self, 200, {"ok": True, "user_id": uid, "csrf_token": csrf},
                                  extra={"Set-Cookie": _cookie_header(signed)})
            if u.path == "/api/logout":
                sid = _session_of(self)
                if sid: store.revoke_session(sid)
                return _send_json(self, 200, {"ok": True},
                                  extra={"Set-Cookie": "sid=; Path=/; HttpOnly; Max-Age=0" + ("; Secure" if SECURE_COOKIE else "")})
            # ---- 需登录 + CSRF 的写操作 ----
            s, err = self._require_session()
            if err: return
            e = self._require_csrf(s)
            if e: return
            uid = s["user_id"]
            ok, retry = self._rate("api_write", uid)
            if not ok:
                return _send_json(self, 429, {"error": "rate_limited", "retry_after": retry})
            if u.path == "/api/v2/applications" and self.command == "POST":
                job_id = str(p.get("jobId", "")); status = str(p.get("status", "intended"))
                if not store.get_job(job_id): return _send_json(self, 404, {"error":{"code":"job_not_found","message":"岗位不存在"}})
                store.add_application(uid, job_id, status=status, note=str(p.get("note", "")))
                store.audit(uid,"user","application_add",target_user_id=uid,detail=f"job={job_id}")
                return _send_json(self, 201, {"application":next(a for a in store.get_applications(uid) if a["job_id"]==job_id)})
            if u.path.startswith("/api/v2/applications/") and self.command == "PUT":
                job_id = urllib.parse.unquote(u.path[len("/api/v2/applications/"):])
                if not store.get_job(job_id): return _send_json(self, 404, {"error":{"code":"job_not_found","message":"岗位不存在"}})
                status = p.get("status"); note = p.get("note")
                if status is None and note is None: return _send_json(self, 400, {"error":{"code":"nothing_to_update","message":"没有可更新内容"}})
                if not store.update_application(uid,job_id,status=status,note=note): store.add_application(uid,job_id,status=status or "intended",note=note or "")
                store.audit(uid,"user","application_update",target_user_id=uid,detail=f"job={job_id} status={status}")
                return _send_json(self, 200, {"application":next(a for a in store.get_applications(uid) if a["job_id"]==job_id)})
            if u.path == "/api/v2/profile" and self.command == "PUT":
                fields = self._norm_profile_fields(dict(p))
                pv = store.upsert_profile(uid, fields); scoring.rescore_user(uid)
                store.audit(uid,"user","profile_update",target_user_id=uid,detail=f"profile_version={pv}")
                return _send_json(self, 200, {"profile":store.get_profile(uid)})
            if u.path == "/api/profile/draft":
                # 验收 #四.2: 仅生成画像草稿(4 分类), 持久化到 profile_drafts, 绝不写入正式画像; 需用户确认
                fields = {k: p.get(k) for k in
                    ["grad_year","degree","school_ug","major_ug","school_grad","major_grad",
                     "intent_positions","intent_industries","intent_cities","salary_floor",
                     "tech_tolerance","accept_sales","accept_travel","accept_onsite","accept_shift",
                     "excluded_positions","career_direction","self_intro","experiences","languages","pref_weights"]}
                fields = self._norm_profile_fields(fields)
                draft = scoring.draft_profile_from_self_intro(fields)
                draft_id = "pd_" + secrets.token_hex(16)
                store.save_profile_draft(uid, draft_id, draft["mode"], draft["raw_summary"], draft["structured"])
                store.audit(uid, "user", "profile_draft", target_user_id=uid, detail=f"draft={draft_id} mode={draft['mode']}")
                # v4.2.1: _rate 已消费 api_write 计数
                # 响应不携带 raw_self_intro 全文(DB 仅存截断摘要); 前端用 draft_id 复核
                return _send_json(self, 200, {"ok": True, "draft_id": draft_id,
                    "draft": {k: v for k, v in draft.items() if k != "raw_self_intro"}})
            if u.path == "/api/profile/draft/confirm":
                # 验收 #四.4/#四.5: 仅把用户逐项确认的字段写入正式画像; 绝不接受“整份 raw form 顶替确认”
                draft_id = str(p.get("draft_id", ""))
                if not draft_id:
                    return _send_json(self, 400, {"error": "missing_draft_id"})
                confirmed_fields = p.get("confirmed_fields") or {}
                if not isinstance(confirmed_fields, dict):
                    return _send_json(self, 400, {"error": "bad_confirmed_fields"})
                res, pv = store.confirm_profile_draft(draft_id, uid, confirmed_fields)
                if res == "forbidden":
                    return _send_json(self, 403, {"error": "forbidden_draft"})
                if res == "notfound":
                    return _send_json(self, 404, {"error": "draft_not_found"})
                if res == "empty":
                    return _send_json(self, 400, {"error": "no_confirmed_fields"})
                store.audit(uid, "user", "profile_draft_confirm", target_user_id=uid, detail=f"draft={draft_id} version={pv}")
                # v4.2.1: _rate 已消费 api_write 计数
                scoring.rescore_user(uid)  # 确认入库即重评本人
                return _send_json(self, 200, {"ok": True, "profile_version": pv})
            if u.path == "/api/profile/draft/cancel":
                # 验收 #四.3: 用户取消草稿
                draft_id = str(p.get("draft_id", ""))
                if not draft_id:
                    return _send_json(self, 400, {"error": "missing_draft_id"})
                res = store.cancel_profile_draft(draft_id, uid)
                if res == "forbidden":
                    return _send_json(self, 403, {"error": "forbidden_draft"})
                if res == "notfound":
                    return _send_json(self, 404, {"error": "draft_not_found"})
                store.audit(uid, "user", "profile_draft_cancel", target_user_id=uid, detail=f"draft={draft_id}")
                # v4.2.1: _rate 已消费 api_write 计数
                return _send_json(self, 200, {"ok": True})
            if u.path == "/api/profile":
                fields = {k: p.get(k) for k in
                    ["grad_year","degree","school_ug","major_ug","school_grad","major_grad",
                     "intent_positions","intent_industries","intent_cities","salary_floor",
                     "tech_tolerance","accept_sales","accept_travel","accept_onsite","accept_shift",
                     "excluded_positions","career_direction","self_intro","experiences","languages","pref_weights"]}
                fields = self._norm_profile_fields(fields)
                pv = store.upsert_profile(uid, fields)
                store.audit(uid, "user", "profile_update", target_user_id=uid, detail=f"profile_version={pv}")
                # v4.2.1: _rate 已消费 api_write 计数
                scoring.rescore_user(uid)  # 改画像即重评本人
                return _send_json(self, 200, {"ok": True, "profile_version": pv})
            if u.path == "/api/applications":
                job_id = str(p.get("job_id", ""))
                if not store.get_job(job_id):
                    return _send_json(self, 404, {"error": "job_not_found"})
                if self.command == "PUT":
                    status = str(p.get("status", "")) or None
                    note = p.get("note")
                    if status is None and note is None:
                        return _send_json(self, 400, {"error": "nothing_to_update"})
                    updated = store.update_application(uid, job_id, status=status, note=note)
                    if not updated:
                        store.add_application(uid, job_id, status=status or "intended", note=note or "")
                    store.audit(uid, "user", "application_update", target_user_id=uid,
                                detail=f"job={job_id} status={status}")
                    # v4.2.1: _rate 已消费 api_write 计数
                    return _send_json(self, 200, {"ok": True})
                # POST: 新增投递(想投等)
                store.add_application(uid, job_id, status=str(p.get("status","intended")), note=str(p.get("note","")))
                store.audit(uid, "user", "application_add", target_user_id=uid, detail=f"job={job_id}")
                # v4.2.1: _rate 已消费 api_write 计数
                return _send_json(self, 200, {"ok": True})
            return _send_json(self, 404, {"error": "not_found"})
        except Exception as e:
            import traceback; traceback.print_exc()
            return _send_json(self, 500, {"error": f"server:{e}"})

    # ---- 客户端同步上传处理(验收 #一.4 / #三 / #六) ----
    # client_id / nonce 严格字符集与长度, 来源仅允许白名单, 显式时区感知的 nonce 过期。
    _ALLOWED_SOURCES = ("td1", "td4", "fs24", "xiaolin")
    _CID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,40}$")          # client_id 字符集 + 长度上限
    _NONCE_RE = re.compile(r"^[A-Za-z0-9]{16,64}$")          # nonce 必须为 16~64 位十六进制(由 os.urandom().hex())
    _TZ = datetime.timezone(datetime.timedelta(hours=8))

    def _handle_sync_upload(self, raw, p, ip):
        """处理 /api/sync/upload。已通过 Content-Length 预检 + 限流 + JSON 校验。"""
        if not isinstance(p, dict):
            return _send_json(self, 400, {"error": "bad_payload"})
        client_id = str(p.get("client_id", "")).strip()
        ts = p.get("timestamp")
        nonce = str(p.get("nonce", "")).strip()
        sig = str(p.get("signature", "")).strip()
        sources = p.get("sources")
        # 字段齐备 + 字符集/长度严格校验(验收 #六)
        if not client_id or not isinstance(ts, int) or not nonce or not isinstance(sources, dict) or not sig:
            return _send_json(self, 400, {"error": "missing_fields"})
        if not self._CID_RE.match(client_id):
            return _send_json(self, 400, {"error": "client_id_invalid"})
        if not self._NONCE_RE.match(nonce):
            return _send_json(self, 400, {"error": "nonce_invalid"})
        # 来源白名单(验收 #六: 仅 td1/td4/fs24/xiaolin)
        for sid in sources.keys():
            if sid not in self._ALLOWED_SOURCES:
                return _send_json(self, 400, {"error": "unknown_source", "source": sid})
        # 时间戳新鲜度窗口(防过期重放)
        now = int(time.time())
        if abs(now - int(ts)) > config.SYNC_TS_TOLERANCE:
            return _send_json(self, 400, {"error": "timestamp_out_of_window"})
        # 签名校验(确定性规范化: 去除 signature 后 sort_keys 重序列化, 与客户端一致)
        payload = {k: v for k, v in p.items() if k != "signature"}
        canon = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        expect = hmac.new(config.SYNC_SECRET.encode("utf-8"),
                          f"{client_id}|{ts}|{nonce}|{hashlib.sha256(canon.encode('utf-8')).hexdigest()}".encode("utf-8"),
                          hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expect, sig):
            # 严禁在日志中记录 SYNC_SECRET / Cookie / 快照全文
            store.audit(None, "system", "sync_upload_sigfail",
                        detail=f"client={client_id} nonce_prefix={nonce[:8]} ip={ip}")
            return _send_json(self, 403, {"error": "signature_mismatch"})
        # 签名通过 → 防重放(写入 nonce; 冲突即重放)。过期时间使用【显式时区感知】datetime(验收 #六)
        exp_at = (datetime.datetime.now(self._TZ) + datetime.timedelta(seconds=config.SYNC_NONCE_TTL)).strftime("%Y-%m-%dT%H:%M:%S+08:00")
        if not store.use_nonce(nonce, exp_at):
            return _send_json(self, 409, {"error": "replay_detected"})
        # 校验通过 → 临时文件 + 原子重命名(验收 #一.4: 绝不让半截快照以已完成面貌出现)
        generated_at = p.get("generated_at") or time.strftime("%Y%m%dT%H%M%S")
        staged = {k: p[k] for k in ("client_id", "timestamp", "generated_at", "sources") if k in p}
        fname = f"snapshot_{client_id}_{ts}_{nonce}.json".replace("/", "_")
        final = store.stage_snapshot(fname, staged)
        # 日志仅记录元数据, 严禁记录 SYNC_SECRET / Cookie / 快照全文
        store.audit(None, "system", "sync_upload_ok",
                    detail=f"client={client_id} ts={ts} nonce_prefix={nonce[:8]} bytes={len(raw)} file={os.path.basename(final)}")
        return _send_json(self, 200, {"ok": True, "staged": os.path.basename(final)})

    def _static(self, path):
        rel = path[len("/static/"):]
        full = os.path.normpath(os.path.join(os.path.dirname(__file__), "static", rel))
        base = os.path.normpath(os.path.join(os.path.dirname(__file__), "static"))
        if not full.startswith(base) or not os.path.isfile(full):
            return _send_json(self, 404, {"error": "not_found"})
        ct = {"css": "text/css", "js": "application/javascript", "png": "image/png",
              "svg": "image/svg+xml"}.get(full.rsplit(".",1)[-1], "application/octet-stream")
        with open(full, "rb") as f: data = f.read()
        self.send_response(200); self.send_header("Content-Type", ct)
        self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)

    def _next_app(self, csrf):
        index = os.path.join(config.PROJECT_DIR, "app", "static", "next", "index.html")
        if not os.path.isfile(index):
            return _send_html(self, pages._layout("JobRadar Next", "<h1>JobRadar Next 尚未构建</h1><p>请在 frontend 目录运行 npm install && npm run build。</p>"), code=503)
        with open(index, "r", encoding="utf-8") as fh: body = fh.read()
        body = body.replace("</head>", f"<meta name='csrf-token' content='{pages.esc(csrf)}'></head>")
        return _send_html(self, body)

def serve():
    config.require_secrets()
    store.init_db()
    # 首次启动: 若岗位池为空且存在真实基线文件, 自动导入(只建基线, 不计入今日新增)
    if store.count_jobs() == 0 and os.path.isfile(config.BASELINE_PATH):
        try:
            import tasks
            new_n, unchanged_n, skipped = tasks.import_baseline()
            print(f"[job-radar-beta] 自动导入真实基线池: new={new_n} unchanged={unchanged_n} skipped={skipped}", flush=True)
        except Exception as e:
            print(f"[job-radar-beta] 基线导入跳过(将需手动 import-baseline): {e}", flush=True)
    srv = ThreadingHTTPServer((config.APP_BIND_HOST, config.APP_PORT), Handler)
    print(f"[job-radar-beta] serving on {config.APP_BIND_HOST}:{config.APP_PORT} db={config.DB_PATH}", flush=True)
    srv.serve_forever()
