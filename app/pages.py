# -*- coding: utf-8 -*-
"""job-radar-beta v4.1.1 · 服务端渲染的响应式网页。

- CSRF: 服务端把当前会话 csrf_token 注入 <meta name="csrf-token">, 外部 app.js 读取; 不使用被 CSP 拦截的内联脚本。
- 水印(验收 #六.3): 显示名 + 不可逆短用户标识(sha1(uid)[:8]), 便于追溯同名账号, 不作安全边界。
- 岗位卡片: 公司+地点在前, 岗位在后; 展示资格/能力/偏好三判断、行动建议、截止日期与剩余天数。
- 公司分组(验收 #二.6): 按公司分组, 移动端/桌面端快速浏览。
- 画像草稿(验收 #三.2): self_intro 提交后仅生成草稿, 需用户确认才进入正式画像。
- 全部内容经 esc 转义后输出。
"""
import html as _html
import json, hashlib
import urllib.parse

import config

def esc(x):
    return _html.escape(str(x if x is not None else ""), quote=True)

def _json_load(v):
    """安全解析 DB 中存储的 JSON 字符串列(matches 表 capability_evidence 等)。"""
    if v is None or v == "":
        return {}
    if isinstance(v, (dict, list)):
        return v
    try:
        return json.loads(v)
    except Exception:
        return {}

APP_STATUS_LABELS = {
    "intended": "想投", "applied": "已投递", "written": "笔试",
    "interview": "面试", "offer": "Offer", "rejected": "拒绝", "ignored": "暂不考虑",
}
APP_STATUS_ORDER = ["intended", "applied", "written", "interview", "offer", "rejected", "ignored"]
ACTION_COLORS = {
    "优先投递": "a-prior", "值得尝试": "a-try", "作为备选": "a-backup",
    "待核验": "a-pending", "不建议": "a-no",
}
REC_LEVEL_ORDER = ["优先投递", "值得尝试", "作为备选", "待核验", "不建议"]

def short_uid(uid):
    """不可逆短用户标识(用于水印追溯同名账号)。"""
    if not uid: return ""
    return hashlib.sha1(str(uid).encode("utf-8")).hexdigest()[:8]

def _watermark(user):
    """登录用户可见水印(仅展示, 非安全边界): 显示名 + 不可逆短标识。"""
    if not user:
        return ""
    label = esc(user.get("display_name") or user.get("email") or "user")
    uid = user.get("user_id", "")
    tag = short_uid(uid)
    return f"<div class='watermark' aria-hidden='true'>{label} · #{tag} · 仅受邀账号可见</div>"

def _layout(title, body, user=None, csrf="", current="", body_class=""):
    uname = esc(user["display_name"]) if user else ""
    is_admin = bool(user and user.get("role") in ("admin", "superadmin"))
    nav = ""
    if user:
        def nl(href, label, key):
            cur = " aria-current='page' class='active'" if current == key else ""
            return f"<a href='{href}'{cur}>{label}</a>"
        nav = f"""<nav class='nav' aria-label='主导航'>
          {nl('/jobs-next','招聘信息','jobs')}{nl('/for_me','为我推荐','recommend')}
          {nl('/applications','投递进度','applications')}{nl('/profile','我的画像','profile')}
        </nav>
        <div class='account'>
          <button class='account-trigger' type='button' aria-expanded='false' aria-controls='account-menu'>{uname}<span aria-hidden='true'>⌄</span></button>
          <div class='account-menu' id='account-menu' hidden>
            <a href='/'>工作台首页</a><a href='/jobs-next'>招聘信息总表</a>{("<a href='/sources'>数据管理</a>") if is_admin else ''}<button type='button' id='logout'>退出登录</button>
          </div>
        </div>"""
    else:
        nav = """<nav class='nav public-nav' aria-label='公开导航'>
          <a href='/jobs-next'>岗位库</a><a href='/jobs-next/companies'>公司库</a>
          <a href='/jobs-next/recommendations'>为我精选</a><a href='/jobs-next/profile'>求职画像</a>
        </nav><div class='public-actions'><a href='/login'>登录</a><a class='register-link' href='/login?tab=reg'>注册</a></div>"""
    return f"""<!DOCTYPE html>
<html lang='zh-CN'><head>
<meta charset='utf-8'>
<meta name='viewport' content='width=device-width,initial-scale=1'>
<meta name='robots' content='noindex,nofollow,noarchive,nosnippet'>
<meta name='csrf-token' content='{esc(csrf)}'>
<title>{esc(title)} · job-radar-beta</title>
<script src='/static/theme-init.js'></script>
<link rel='stylesheet' href='/static/style.css'>
</head><body class='{esc(body_class)}'>
<a class='skip-link' href='#main-content'>跳到主内容</a>
<header class='top'><a class='brand' href='/' aria-label='所向有信首页'><span class='brand-mark' aria-hidden='true'>向</span><span>所向有信</span></a>{nav}<button class='theme-toggle' id='theme-toggle' type='button' aria-label='切换深浅主题' title='切换深浅主题'><span aria-hidden='true'>◐</span></button><button class='menu-toggle' type='button' aria-label='打开菜单' aria-expanded='false'>☰</button></header>
<main class='container' id='main-content'>{body}</main>
<nav class='mobile-nav' aria-label='移动端导航'>{('<a href="/jobs-next">信息</a><a href="/for_me">推荐</a><a href="/applications">进度</a><a href="/profile">我的</a>') if user else ''}</nav>
<div id='toast' class='toast' role='status' aria-live='polite' hidden></div>
<footer class='foot'>所向有信 · 招聘信息逐岗拆分 · 数据按账号隔离</footer>
{_watermark(user)}
<script src='/static/app.js'></script>
</body></html>"""

def _page_head(kicker, title, description="", actions=""):
    """统一业务页标题区：邮件式层级 + 可选的右侧操作。"""
    return f"""<section class='page-head'>
      <div class='page-head-copy'><p class='page-kicker'>{esc(kicker)}</p><h1>{esc(title)}</h1>{("<p class='page-description'>"+esc(description)+"</p>") if description else ''}</div>
      {("<div class='page-actions'>"+actions+"</div>") if actions else ''}
    </section>"""

def _filter_form(filters, action, extra=None, total=None):
    """通用过滤条(公司/地点/岗位方向/届别/推荐级别/截止状态/投递状态)。GET 提交, 可书签/可 curl。"""
    f = filters or {}
    def v(k): return esc(f.get(k, ""))
    rec_opts = "".join(f"<option value='{esc(r)}' {'selected' if f.get('rec_level')==r else ''}>{esc(r)}</option>" for r in REC_LEVEL_ORDER)
    deadline_opts = [("OPEN","正常开放"),("CLOSING_SOON","3天内截止"),("DUE_TODAY","今日截止"),
                     ("ROLLING","长期有效"),("UNKNOWN","截止未知"),("EXPIRED","已截止"),("OFFICIAL_CLOSED","已关闭")]
    dl = "".join(f"<option value='{esc(d[0])}' {'selected' if f.get('deadline_status')==d[0] else ''}>{esc(d[1])}</option>" for d in deadline_opts)
    app_opts = [("","不限"),("none","未投递")] + [(k, APP_STATUS_LABELS[k]) for k in APP_STATUS_ORDER]
    ap = "".join(f"<option value='{esc(a[0])}' {'selected' if f.get('app_status')==a[0] else ''}>{esc(a[1])}</option>" for a in app_opts)
    jiebie = f"<label>届别<input name='jiebie' value='{v('jiebie')}'></label>" if extra and "jiebie" in extra else ""
    return f"""<form class='filters' id='job-filters' method='get' action='{esc(action)}'>
      <div class='filter-head'><h2>筛选招聘信息</h2><button class='icon-btn filter-close' type='button' aria-label='关闭筛选'>×</button></div>
      <label>公司<input name='company' value='{v('company')}' placeholder='输入公司名称'></label>
      <label>地点<input name='location' value='{v('location')}' placeholder='城市或地区'></label>
      <label>招聘岗位 / 技能<input name='position' value='{v('position')}' placeholder='例如：产品经理、AI 算法'></label>
      {jiebie}
      <label>推荐级别<select name='rec_level'><option value=''>不限</option>{rec_opts}</select></label>
      <label>截止状态<select name='deadline_status'><option value=''>不限</option>{dl}</select></label>
      <label>投递状态<select name='app_status'>{ap}</select></label>
      <input type='hidden' name='sort' value='{v('sort')}'>
      <div class='filter-actions'><a class='btn ghost' href='{esc(action)}'>重置</a><button class='btn' type='submit'>查看 {esc(total or 0)} 条信息</button></div>
    </form>"""

def _job_card(m, app_status=""):
    """岗位卡片: 公司+地点在前, 岗位在后; 三判断 + 行动 + 截止。"""
    jid = esc(m["job_id"])
    action = m.get("action_suggestion", "") or "—"
    dl = m.get("days_left")
    dl_txt = "长期/无明确" if dl is None else f"剩 {dl} 天"
    deadline_raw = m.get("deadline_status", "")
    deadline = esc({"ROLLING":"长期有效","UNKNOWN":"截止日期未知","OPEN":"正常开放","CLOSING_SOON":"即将截止","DUE_TODAY":"今日截止","EXPIRED":"已截止","OFFICIAL_CLOSED":"已关闭"}.get(deadline_raw, deadline_raw))
    app_cur = app_status or m.get("app_status", "")
    app_sel = "<option value=''>标记状态…</option>" + "".join(
        f"<option value='{k}' {'selected' if app_cur==k else ''}>{APP_STATUS_LABELS[k]}</option>" for k in APP_STATUS_ORDER)
    low_conf = m.get("info_confidence") == "低" or not m.get("location")
    tags = [m.get("industry"), m.get("batch")]
    tags = [esc(x) for x in tags if x][:3]
    action_html = f"<span class='act {ACTION_COLORS.get(action, 'a-backup')}'>{esc(action)}</span>" if action != "—" else ""
    tag_html = action_html + "".join(f"<span class='tag'>{x}</span>" for x in tags)
    label = f"{m.get('company','')} {m.get('position','')}"
    card = f"""
    <article class='card job-card' data-detail='/job/{jid}'>
      <a class='c-main' href='/job/{jid}' aria-label='查看{esc(label)}详情'>
        <div class='c-title'><span class='co'>{esc(m['company'])}</span><span aria-hidden='true'>·</span><span class='pos'>{esc(m['position'])}</span></div>
        <div class='c-top'>{("<span class='loc'>"+esc(m.get('location'))+"</span>") if m.get('location') else "<span class='loc'>地点待核验</span>"}</div>
      </a>
      <div class='job-tags'>{tag_html}</div>
      <div class='meta'>
        <span class='deadline'><span aria-hidden='true'>◷</span> {deadline}{(' · '+dl_txt) if dl is not None else ''}</span>
        {("<span class='quality'><span aria-hidden='true'>△</span> 信息待核验</span>") if low_conf else ''}
      </div>
      <div class='op'>
        <label class='sr-only' for='status-{jid}'>更新{esc(label)}投递状态</label><select id='status-{jid}' class='app-sel' data-job='{jid}' aria-label='更新{esc(label)}投递状态'>{app_sel}</select>
        <a class='btn sm ghost' href='/job/{jid}' aria-label='查看{esc(label)}详情'>查看详情</a>
      </div>
    </article>"""
    return card

def _group_by_company(matches):
    groups = {}
    for m in matches:
        groups.setdefault(m.get("company") or "未命名公司", []).append(m)
    return groups

def _cards_grouped(matches):
    groups = _group_by_company(matches)
    out = []
    for company in sorted(groups.keys()):
        items = groups[company]
        out.append(f"<section class='company-block'><h3 class='cb-title'>{esc(company)} <span class='cb-n'>{len(items)}</span></h3>")
        out.append("<div class='grid'>" + "".join(_job_card(m) for m in items) + "</div></section>")
    if not out:
        out.append("<p class='muted'>暂无匹配岗位。请先完善画像,或放宽筛选条件。</p>")
    return "".join(out)

def render_index(user, today_run, top_matches, sources=None):
    if not user:
        body = """
        <section class='hero hero-public'>
          <p class='page-kicker'>所向有信 · 全网岗位工作台</p>
          <h1>把分散的招聘信息<br>拆成看得懂的单岗位</h1>
          <p>按岗位、公司、地点、方向、届别与截止时间逐列筛选，再基于你的画像给出可追溯的匹配建议。</p>
          <a class='btn' href='/login'>登录 / 注册</a>
        </section>
        <section class='note'>当前为受邀内测。岗位推荐来自你确认的画像与可核验岗位数据，不以虚构百分比代替事实。</section>
        """
        return _layout("首页", body)
    t = today_run or {}
    new_jobs = t.get('new_jobs', 0) if t else 0
    changed_jobs = t.get('changed_jobs', 0) if t else 0
    is_admin = user.get("role") == "admin"
    healthy = sum(1 for s in (sources or []) if s.get('state') in ('baseline_loaded', 'live_ok'))
    src_line = ""
    if is_admin and sources:
        parts = [f"<span class='status-pill'>{esc(s.get('source_id',''))}<b>{esc(s.get('state','?'))}</b></span>" for s in sources]
        if parts:
            src_line = "<div class='source-strip'><span>信息源</span>" + "".join(parts) + "<a href='/sources'>查看状态 →</a></div>"
    cards = _cards_grouped((top_matches or [])[:12]) if (top_matches or []) else """<div class='empty-state empty-state-compact'>
      <span class='empty-mark' aria-hidden='true'>01</span><div><h3>还没有生成优先推荐</h3><p>先确认求职画像，系统才会按你的目标筛选；你也可以直接浏览全部招聘信息。</p></div>
      <div class='empty-actions'><a class='btn ghost' href='/profile'>完善我的画像</a><a class='btn' href='/jobs-next'>浏览招聘信息</a></div>
    </div>"""
    body = f"""
      {_page_head('所向有信 · 求职工作台', '你好，'+str(user['display_name']), '今天先处理高优先级招聘信息，再检查截止日期和投递进度。', "<a class='btn ghost' href='/today'>查看今日更新</a><a class='btn' href='/jobs-next'>打开招聘信息总表</a>")}
      <section class='metric-grid {"" if is_admin else "metric-grid-3"}' aria-label='今日工作台摘要'>
        <article class='metric metric-blue'><span>今日新增</span><strong>{esc(new_jobs)}</strong><small>条招聘信息</small></article>
        <article class='metric metric-orange'><span>今日变更</span><strong>{esc(changed_jobs)}</strong><small>条招聘信息</small></article>
        <article class='metric metric-green'><span>优先推荐</span><strong>{len(top_matches or [])}</strong><small>条结果</small></article>
        {("<article class='metric'><span>正常数据源</span><strong>"+str(healthy)+"</strong><small>/ "+str(len(sources or []))+"</small></article>") if is_admin else ''}
      </section>
      {src_line}
      <section class='content-section'><div class='section-head'><div><p class='section-index'>01</p><h2>今日优先推荐</h2><p>按公司分组，便于比较同一公司的不同岗位</p></div><a href='/for_me'>查看完整推荐 →</a></div>
        <div class='cards'>{cards}</div>
      </section>
    """
    return _layout("首页", body, user=user, csrf=user.get("csrf_token",""))

def render_login(error=""):
    invite_required = config.REGISTRATION_MODE == "invite"
    registration_available = config.REGISTRATION_MODE != "closed"
    registration_label = "邀请码注册" if invite_required else "创建账号"
    registration_tab = (f"<button class='tab' data-tab='reg' role='tab'>{registration_label}</button>"
                        if registration_available else "")
    invite_field = ("<label>邀请码<input name='invite_code' placeholder='输入收到的邀请码' required></label>"
                    if invite_required else "")
    registration_form = (f"<form id='f-reg' class='auth-form' style='display:none'>{invite_field}"
                         "<label>邮箱<input name='email' type='email' autocomplete='email' placeholder='name@example.com' required></label>"
                         "<label>显示名<input name='display_name' autocomplete='name' placeholder='用于工作台显示' required></label>"
                         "<label>设置密码<input name='password' type='password' autocomplete='new-password' placeholder='至少 8 位' required minlength='8'></label>"
                         "<button class='btn' type='submit'>创建独立求职空间</button></form>"
                         if registration_available else
                         "<p class='auth-note'>当前暂不开放新账号注册。</p>")
    body = f"""
    <section class='auth-shell'><div class='auth-intro'><p class='page-kicker'>所向有信 · 全网岗位工作台</p><h1>把招聘信息整理成<br>可以行动的下一步</h1><p>逐岗拆分来源信息，统一筛选、匹配与投递跟进，让你的求职判断始终有据可查。</p><ul><li><b>岗位清楚</b><span>职责、地点、届别与截止时间逐项可读</span></li><li><b>推荐有据</b><span>结合确认过的画像，不用虚构分数代替事实</span></li><li><b>记录独立</b><span>收藏、材料和投递进度按账号隔离</span></li></ul></div>
    <div class='auth-panel'><div class='auth-heading'><span class='brand-mark' aria-hidden='true'>向</span><div><h2>欢迎回来</h2><p>登录后继续你的求职工作流</p></div></div>
      <div id='msg' class='msg'>{esc(error)}</div>
      <div class='tabs' role='tablist'><button class='tab active' data-tab='login' role='tab'>已有账号</button>{registration_tab}</div>
      <form id='f-login' class='auth-form'><label>邮箱<input name='email' type='email' autocomplete='email' placeholder='name@example.com' required></label><label>密码<input name='password' type='password' autocomplete='current-password' placeholder='输入账号密码' required></label><button class='btn' type='submit'>登录开始使用</button></form>
      {registration_form}
      <p class='auth-note'>登录即表示你将进入独立账号空间，个人画像与投递记录不会与其他账号共享。</p>
    </div></section>
    """
    return _layout("登录", body, body_class="auth-body")

def render_jobs(user, jobs, page=1, total=0, page_size=20, filters=None):
    pager_html = _pager("/jobs", page, total, page_size, filters)
    f = filters or {}; active = [(k,v) for k,v in f.items() if v and k not in ('sort','group')]
    chips = "".join(f"<span class='filter-chip'>{esc(v)} <span aria-hidden='true'>×</span></span>" for _,v in active)
    cards = "<div class='job-list'>"+"".join(_job_card(j) for j in jobs)+"</div>" if jobs else "<div class='empty-state'><h2>没有找到符合条件的招聘信息</h2><p>尝试减少筛选条件，或清除全部筛选。</p><a class='btn' href='/jobs'>清除筛选</a></div>"
    sort = esc(f.get('sort','recommended'))
    body = f"""<div class='jobs-page-head'><div><p class='page-kicker'>LEGACY WORKSPACE · 可回退版本</p><h1>招聘信息库</h1><p>这里按招聘信息计数，不将未拆分的合集冒充独立岗位</p></div><a class='btn' href='/jobs-next'>试用新版招聘信息总表</a>
      <div class='quick-filters'><a href='/for_me'>为我推荐</a><a href='/today'>今日更新</a><a href='/jobs?deadline_status=CLOSING_SOON'>3天内截止</a><a href='/jobs?deadline_status=ROLLING'>长期有效</a></div></div>
      <div class='mobile-search'><label class='sr-only' for='mobile-keyword'>搜索公司、岗位或技能</label><input id='mobile-keyword' placeholder='搜索公司、岗位或技能'><button class='filter-open btn ghost' type='button'>筛选 {len(active) or ''}</button></div>
      <div class='jobs-workspace'>
        <aside class='filter-panel'>{_filter_form(f, '/jobs', extra=['jiebie'], total=total)}</aside>
        <section class='results' id='job-results' aria-labelledby='results-title'><div class='results-toolbar'><div><h2 id='results-title'>共 {total:,} 条招聘信息</h2><p>持续更新、拆分并核验招聘信息</p></div><label>排序<select id='sort-select'><option value='recommended' {'selected' if sort=='recommended' else ''}>推荐优先</option><option value='updated' {'selected' if sort=='updated' else ''}>最近更新</option><option value='deadline' {'selected' if sort=='deadline' else ''}>即将截止</option><option value='complete' {'selected' if sort=='complete' else ''}>信息最完整</option><option value='company' {'selected' if sort=='company' else ''}>公司名称</option></select></label></div>
        <div class='active-filters'>{chips}{("<a href='/jobs'>清除全部</a>") if active else ''}</div>{cards}{pager_html}</section>
        <aside class='detail-preview' aria-label='职位详情预览'><div class='preview-empty'><span aria-hidden='true'>▤</span><h2>选择一个职位查看详情</h2><p>不会离开当前筛选结果</p></div><iframe title='职位详情预览' hidden></iframe></aside>
      </div><div class='drawer-backdrop' hidden></div>"""
    return _layout("找职位", body, user=user, csrf=user.get("csrf_token",""), current="jobs")

def render_matches(user, matches, page, total, page_size, tab, filters=None):
    title = "为我推荐" if tab == "for_me" else "即将截止"
    pager_html = _pager(f"/{tab}", page, total, page_size, filters)
    cards = _cards_grouped(matches) if matches else """<div class='empty-state empty-state-compact'>
      <span class='empty-mark' aria-hidden='true'>0</span><div><h3>当前条件下没有推荐结果</h3><p>完善画像可以提高匹配准确度；已有画像时，可减少左侧筛选条件。</p></div>
      <div class='empty-actions'><a class='btn ghost' href='/profile'>调整我的画像</a><a class='btn' href='/jobs-next'>浏览全部信息</a></div>
    </div>"""
    body = f"""{_page_head('个性化招聘信息雷达', title, '结果仅基于当前账号确认的画像，并按公司分组展示。', "<a class='btn ghost' href='/profile'>调整我的画像</a><a class='btn' href='/jobs-next'>查看全部招聘信息</a>")}
      <div class='mobile-recommend-tools'><span>{total:,} 条匹配信息</span><button class='filter-open btn ghost' type='button'>筛选招聘信息</button></div>
      <div class='recommend-layout'><aside class='filter-panel'>{_filter_form(filters, f'/{tab}', total=total)}</aside><section class='recommend-results'><div class='section-head compact'><div><p class='section-index'>RESULTS</p><h2>{total:,} 条匹配招聘信息</h2><p>同一岗位名称会分别展示不同公司的结果</p></div></div><div class='cards'>{cards}</div>{pager_html}</section></div>"""
    return _layout(title, body, user=user, csrf=user.get("csrf_token",""), current="recommend")

def _pager(base, page, total, page_size, filters=None):
    total_pages = (total + page_size - 1) // page_size if total else 1
    qs = []
    for k, v in (filters or {}).items():
        if v:
            qs.append(f"{_html.escape(k, quote=True)}={_html.escape(str(v), quote=True)}")
    qs.append(f"page_size={page_size}")
    def link(p):
        return f"{base}?" + "&".join(qs + [f"page={p}"])
    start = (page-1)*page_size+1 if total else 0; end = min(page*page_size,total)
    p = f"<nav class='pager' aria-label='招聘信息分页'><span>显示 {start}–{end} / 共 {total} 条招聘信息</span><div>"
    if page > 1:
        p += f" <a class='pg' href='{esc(link(page-1))}'>上一页</a>"
    if page < total_pages:
        p += f" <a class='pg' href='{esc(link(page+1))}'>下一页</a>"
    p += f" <label>每页<select class='page-size'><option value='20' {'selected' if page_size==20 else ''}>20</option><option value='40' {'selected' if page_size==40 else ''}>40</option></select></label></div></nav>"
    return p

def render_today(user, diffs, run=None, sources=None):
    items = ""
    for d in diffs:
        items += f"""<tr><td data-label='变化'><span class='tag tag-{esc(d['change_type'])}'>{esc(d['change_type'])}</span></td><td data-label='公司'><b>{esc(d['company'])}</b></td><td data-label='岗位'>{esc(d['position'])}</td><td data-label='地点'>{esc(d['location']) or '未标注'}</td></tr>"""
    empty = not items
    src_line = ""
    if sources:
        parts = [f"{esc(s.get('source_id',''))}:{esc(s.get('state','?'))}(连失{esc(s.get('consecutive_failures',0))})" for s in sources]
        src_line = "<div class='summary'>来源状态: " + " · ".join(parts) + "</div>"
    run_line = ""
    if run:
        run_line = f"<div class='summary'>最近采集: {esc(run.get('collected_at',''))} · 新增{esc(run.get('new_jobs',0))}/变更{esc(run.get('changed_jobs',0))} · 模式{esc(run.get('mode','rule'))}</div>"
    head = _page_head('招聘信息 · 每日更新', '今日新增与变更', '把招聘信息变化拆成公司、招聘岗位与地点，方便快速判断。', "<a class='btn' href='/jobs-next'>进入招聘信息总表</a>")
    content = ("<div class='empty-state empty-state-table'><span class='empty-mark' aria-hidden='true'>✓</span><div><h3>今天还没有新增或变更</h3><p>这里仅展示当天发生变化的招聘信息，完整岗位库仍可继续筛选。</p></div><div class='empty-actions'><a class='btn' href='/jobs-next'>查看全部招聘信息</a></div></div>" if empty else f"<div class='table-scroll'><table class='tbl responsive-table'><thead><tr><th>变化</th><th>公司</th><th>招聘岗位 / 方向</th><th>地点</th></tr></thead><tbody>{items}</tbody></table></div>")
    body = f"{head}{run_line}{src_line}<section class='table-card'><div class='table-title'><div><p class='section-index'>TODAY</p><h2>招聘信息更新清单</h2></div><span>{len(diffs)} 条记录</span></div>{content}</section>"
    return _layout("今日更新", body, user=user, csrf=user.get("csrf_token",""))

def render_profile(user, profile, draft=None):
    p = profile or {}
    def v(k): return esc(p.get(k, ""))
    exps = p.get("experiences") or []
    langs = p.get("languages") or {}
    weights = p.get("pref_weights") or {}
    body = f"""
    {_page_head('个人求职画像', '让推荐更接近你真实的选择', '所有事实与偏好均由你确认；AI 只生成可编辑草稿，不会直接覆盖正式画像。')}
    <div id='msg' class='msg sticky-msg'></div>
    <div class='profile-layout'><aside class='profile-guide'><p class='section-index'>PROFILE</p><h2>画像如何使用</h2><ol><li><b>事实</b><span>学历、院校、经历与语言</span></li><li><b>目标</b><span>岗位、行业、城市与薪资</span></li><li><b>边界</b><span>排除岗位与技术接受度</span></li></ol><p class='guide-note'>保存后会重新计算当前账号的推荐，不影响其他用户。</p></aside>
    <div class='profile-main'><form id='f-profile' class='profile-form'>
      <fieldset><legend><span>01</span>教育背景</legend><p class='fieldset-help'>用于判断届别、学历和专业要求</p><div class='form-grid'>
        <label>毕业年份<input name='grad_year' type='number' value='{v('grad_year')}' placeholder='例如：2027'></label><label>学历<input name='degree' value='{v('degree')}' placeholder='本科 / 硕士'></label>
        <label>本科院校<input name='school_ug' value='{v('school_ug')}'></label><label>本科专业<input name='major_ug' value='{v('major_ug')}'></label>
        <label>研究生院校<input name='school_grad' value='{v('school_grad')}'></label><label>研究生专业<input name='major_grad' value='{v('major_grad')}'></label>
      </div></fieldset>
      <fieldset><legend><span>02</span>能力与经历</legend><p class='fieldset-help'>一条一行，方便将经历与岗位要求逐项对照</p><div class='form-grid single'>
        <label>项目 / 实习经历<textarea name='experiences' rows='5'>{esc(chr(10).join(exps))}</textarea></label>
        <label>语言能力 <small>JSON，例如 {{"英语":"雅思7.0"}}</small><textarea name='languages' rows='3'>{esc(json.dumps(langs, ensure_ascii=False))}</textarea></label>
      </div></fieldset>
      <fieldset><legend><span>03</span>求职目标</legend><p class='fieldset-help'>多个条件使用逗号分隔</p><div class='form-grid'>
        <label>意向岗位<input name='intent_positions' value='{esc(', '.join(p.get('intent_positions',[]) or []))}' placeholder='产品经理，AI 解决方案'></label><label>职业方向<input name='career_direction' value='{v('career_direction')}'></label>
        <label>意向行业<input name='intent_industries' value='{esc(', '.join(p.get('intent_industries',[]) or []))}'></label><label>意向城市<input name='intent_cities' value='{esc(', '.join(p.get('intent_cities',[]) or []))}'></label>
        <label>薪资底线<input name='salary_floor' type='number' value='{v('salary_floor')}'></label><label>技术接受度<select name='tech_tolerance'>{''.join(f"<option value='{o}' {'selected' if p.get('tech_tolerance')==o else ''}>{o}</option>" for o in ['low','mid','high'])}</select></label>
        <label class='span-2'>排除岗位<input name='excluded_positions' value='{esc(', '.join(p.get('excluded_positions',[]) or []))}'></label>
      </div></fieldset>
      <fieldset><legend><span>04</span>补充与权重</legend><p class='fieldset-help'>可直接保存，也可先让 AI 整理成待确认草稿</p><div class='form-grid single'>
        <label>偏好权重 <small>JSON，可选 career_weight / overseas_weight 等</small><textarea name='pref_weights' rows='3'>{esc(json.dumps(weights, ensure_ascii=False))}</textarea></label>
        <label>自我介绍<textarea name='self_intro' rows='6'>{v('self_intro')}</textarea></label>
      </div></fieldset>
      <div class='profile-actions'><button class='btn ghost' type='button' id='btn-draft'>先用 AI 生成画像草稿</button><button class='btn' type='submit'>保存并更新推荐</button></div>
    </form><div id='draft-panel' class='card draft-panel' style='display:none'></div></div></div>
    """
    return _layout("我的画像", body, user=user, csrf=user.get("csrf_token",""), current="profile")

def render_draft_panel(draft):
    """画像草稿面板(验收 #三.2): 4 分类 + 确认保存。"""
    mode = esc(draft.get("mode", "rule"))
    def ul(items, empty="无"):
        if not items: return f"<li class='muted'>{empty}</li>"
        return "".join(f"<li>{esc(x)}</li>" for x in items)
    html = f"""
      <h2>画像草稿 <span class='tag'>{mode=='deepseek' and 'DeepSeek 生成' or '规则推断'}</span></h2>
      <p class='muted'>以下为草稿, 请核对。确认后将写入正式画像并触发重评。</p>
      <h3>① 用户确认的事实</h3><ul class='draft'>{ul(draft.get('confirmed_facts'))}</ul>
      <h3>② 用户偏好</h3><ul class='draft'>{ul(draft.get('preferences'))}</ul>
      <h3>③ AI 推断 {mode=='deepseek' and '(DeepSeek)' or '(规则)'}</h3><ul class='draft'>{ul(draft.get('ai_inference'))}</ul>
      <h3>④ 待你确认</h3><ul class='draft warn'>{ul(draft.get('pending_confirmation'), empty='无')}</ul>
      <div class='row'>
        <button class='btn' type='button' id='btn-confirm-draft'>确认并保存为正式画像</button>
      </div>
    """
    return html

def render_applications(user, apps):
    rows = ""
    for a in apps:
        st = a.get("status","")
        rows += f"""<tr><td data-label='公司'><b>{esc(a['company'])}</b></td><td data-label='岗位'><a class='table-link' href='/job/{esc(a['job_id'])}'>{esc(a['position'])}</a></td><td data-label='地点'>{esc(a.get('location','')) or '未标注'}</td><td data-label='状态'><span class='tag status-{esc(st)}'>{esc(APP_STATUS_LABELS.get(st,st))}</span></td><td data-label='备注' class='note-cell'>{esc(a.get('note','')) or '—'}</td><td data-label='更新'>{esc(a.get('updated_at',''))}</td><td data-label='操作'><a class='btn sm ghost' href='/job/{esc(a['job_id'])}'>查看</a></td></tr>"""
    empty = not rows
    head = _page_head('投递管道', '投递进度', '把公司、岗位、状态、备注和更新时间放在同一张跟进表中。', "<a class='btn' href='/jobs-next'>继续查找岗位</a>")
    content = ("<div class='empty-state empty-state-table'><span class='empty-mark' aria-hidden='true'>→</span><div><h3>还没有投递记录</h3><p>在招聘信息列表或详情页标记“想投”“已投递”等状态后，会自动进入这张跟进表。</p></div><div class='empty-actions'><a class='btn' href='/jobs-next'>开始查找招聘信息</a></div></div>" if empty else f"<div class='table-scroll'><table class='tbl responsive-table applications-table'><thead><tr><th>公司</th><th>岗位</th><th>地点</th><th>状态</th><th>备注</th><th>最近更新</th><th><span class='sr-only'>操作</span></th></tr></thead><tbody>{rows}</tbody></table></div>")
    body = f"{head}<section class='table-card'><div class='table-title'><div><p class='section-index'>PIPELINE</p><h2>全部投递记录</h2></div><span>{len(apps)} 条记录</span></div>{content}</section>"
    return _layout("投递记录", body, user=user, csrf=user.get("csrf_token",""), current="applications")

def render_job(user, job, app=None):
    is_admin = bool(user and user.get("role") == "admin")
    srcs = job.get("sources")
    if isinstance(srcs, str):
        try: srcs = json.loads(srcs)
        except Exception: srcs = []
    if not isinstance(srcs, list): srcs = []
    src_line = "、".join(esc(s) for s in srcs) if srcs else "未知"
    jb = job.get("jiebie_years")
    if isinstance(jb, str):
        try: jb = json.loads(jb)
        except Exception: jb = []
    jb_line = "、".join(str(y) for y in (jb or [])) if jb else "未标注"
    apply_raw = job.get("apply_url") or ""
    apply = esc(apply_raw)
    valid_apply = apply_raw.lower().startswith(("http://", "https://"))
    domain = urllib.parse.urlparse(apply_raw).netloc.removeprefix("www.") if valid_apply else ""
    apply_instruction = esc(job.get("apply_instruction") or "")
    dq = job.get("data_quality") or ""
    dq_html = "<p class='quality'><span aria-hidden='true'>△</span> 部分岗位信息仍待补充</p>" if dq else ""
    # 操作区
    cur = (app or {}).get("status", "") if app else ""
    app_sel = "<option value=''>标记状态…</option>" + "".join(
        f"<option value='{k}' {'selected' if cur==k else ''}>{APP_STATUS_LABELS[k]}</option>" for k in APP_STATUS_ORDER)
    match = None
    if user:
        match = store_get_match(user["user_id"], job["job_id"])
    judges = ""
    if match:
        cap_ev = _json_load(match.get("capability_evidence"))
        pref_ev = _json_load(match.get("preference_evidence"))
        reasons = _json_load(match.get("reasons")) or []
        gaps = _json_load(match.get("gaps")) or []
        cap_score = cap_ev.get("capability_score", "") if isinstance(cap_ev, dict) else ""
        pref_score = pref_ev.get("preference_score", "") if isinstance(pref_ev, dict) else ""
        cap_inf = (cap_ev.get("ai_inferred") or []) if isinstance(cap_ev, dict) else []
        pref_best = (pref_ev.get("best") or []) if isinstance(pref_ev, dict) else []
        pref_conf = (pref_ev.get("conflict") or []) if isinstance(pref_ev, dict) else []
        judges = f"""
        <div class='card'>
          <h3>资格判断</h3><p>{esc(match.get('eligibility'))} — {esc(match.get('eligibility_basis'))}</p>
          <h3>能力判断</h3><p>fit={esc(match.get('capability_fit'))} (score={cap_score})</p>
          <p class='muted'>{'; '.join(esc(x) for x in cap_inf) if cap_inf else ''}</p>
          <h3>偏好判断</h3><p>fit={esc(match.get('preference_fit'))} (score={pref_score})</p>
          <p class='muted'>{(('✔ ' + '、'.join(esc(x) for x in pref_best)) if pref_best else '') + (' ⚠ ' + '、'.join(esc(x) for x in pref_conf) if pref_conf else '')}</p>
          <h3>行动建议</h3><p class='act {ACTION_COLORS.get(match.get('action_suggestion',''),'a-backup')}'>{esc(match.get('action_suggestion'))}</p>
          <h3>推荐理由 / 缺口</h3><ul class='draft'>{''.join(f'<li>{esc(r)}</li>' for r in reasons) or '<li class="muted">—</li>'}</ul>
          <ul class='draft warn'>{''.join(f'<li>{esc(g)}</li>' for g in gaps) or '<li class="muted">—</li>'}</ul>
          <p class='muted'>信息置信度: {esc(match.get('info_confidence'))}</p>
        </div>"""
    deadline_label = {"ROLLING":"长期有效","UNKNOWN":"截止日期未知","OPEN":"正常开放","CLOSING_SOON":"即将截止","DUE_TODAY":"今日截止","EXPIRED":"已截止","OFFICIAL_CLOSED":"已关闭"}.get(job.get('deadline_status'), job.get('deadline_status') or '截止日期未知')
    ext = f"<a class='btn primary external-apply' data-job='{esc(job['job_id'])}' href='{apply}' target='_blank' rel='noopener noreferrer'>去官网投递 ↗</a><span class='external-hint'>将打开 {esc(domain)}</span>" if valid_apply else "<button class='btn primary' disabled>暂无官网投递链接</button>"
    req = job.get('requirements') or job.get('description') or ''
    source_section = f"<section class='detail-section'><h2>数据来源</h2><p>{src_line}</p></section>" if is_admin else ""
    instruction_section = f"<section class='detail-section'><h2>投递说明</h2><p>{apply_instruction}</p></section>" if apply_instruction else ""
    body = f"""<article class='job-detail-page'>
      <header class='detail-header'><p class='eyebrow'>{esc(job['company'])}</p><h1>{esc(job['position'])}</h1><p class='subtitle'>{esc(job.get('location',''))}{(' · '+esc(job.get('industry'))) if job.get('industry') else ''}</p>{dq_html}
        <div class='detail-actions'>{ext}<button class='btn ghost quick-intend' data-job='{esc(job['job_id'])}' type='button'>加入想投</button></div>
      </header>
      <section class='detail-section'><h2>职位摘要</h2><div class='detail-facts'>
        {("<div class='detail-fact'><span>地点</span>"+esc(job.get('location'))+"</div>") if job.get('location') else ''}
        {("<div class='detail-fact'><span>届别</span>"+jb_line+"</div>") if jb else ''}
        {("<div class='detail-fact'><span>批次</span>"+esc(job.get('batch'))+"</div>") if job.get('batch') else ''}
        <div class='detail-fact'><span>截止状态</span>{esc(deadline_label)}</div>
      </div></section>
      {("<section class='detail-section'><h2>岗位描述与任职要求</h2><p>"+esc(req)+"</p></section>") if req else ''}
      {judges}
      <section class='detail-section'><h2>截止日期</h2><p>{esc(job.get('deadline_at') or deadline_label)}</p></section>
      {instruction_section}{source_section}
      <section class='detail-section'><h2>我的投递状态</h2><label for='detail-status'>更新{esc(job['company'])} {esc(job['position'])}投递状态</label><select id='detail-status' class='app-sel' data-job='{esc(job['job_id'])}'>{app_sel}</select></section>
      <section class='detail-section detail-note'><h2>备注</h2><label for='app-note'>记录面试安排、联系人或待办</label><textarea id='app-note' name='note' rows='4'>{esc((app or {}).get('note','') if app else '')}</textarea><button class='btn sm' type='button' id='btn-app-note'>保存备注</button></section>
      <details class='detail-section data-details'><summary>数据说明</summary><p class='muted'>岗位 ID：{esc(job['job_id'])}</p></details>
      <div class='mobile-action-bar'><button class='btn ghost quick-intend' data-job='{esc(job['job_id'])}' type='button'>加入想投</button>{(f"<a class='btn external-apply' data-job='{esc(job['job_id'])}' href='{apply}' target='_blank' rel='noopener noreferrer'>去官网投递 ↗</a>") if valid_apply else '<button class="btn" disabled>暂无链接</button>'}</div>
    </article>"""
    return _layout("岗位详情", body, user=user, csrf=user.get("csrf_token",""), current="jobs")

def store_get_match(uid, job_id):
    try:
        import store as _store
        return _store.get_user_match(uid, job_id)
    except Exception:
        return None

def render_sources(user, sources, last_run=None):
    rows = ""
    for s in (sources or []):
        st = esc(s.get("state","?"))
        cls = {"baseline_loaded":"tag-new","live_ok":"tag-new","unavailable":"tag-changed","error":"tag-reopened","degraded":""}.get(s.get("state"),"")
        cap = esc(s.get("capability","") or "")
        rows += f"""<tr><td>{esc(s.get('source_id',''))}</td>
          <td><span class='tag {cls}'>{st}</span></td>
          <td>{esc(cap)}</td>
          <td>{esc(s.get('detail',''))}</td>
          <td>{esc(s.get('last_success_at') or '—')}</td>
          <td>{esc(s.get('last_attempt_at') or '—')}</td>
          <td>{esc(s.get('last_successful_snapshot_at') or '—')}</td>
          <td>{esc(s.get('consecutive_failures',0))}</td>
          <td>{esc(s.get('job_count',0))}</td></tr>"""
    if not rows:
        rows = "<tr><td colspan='9' class='muted'>暂无来源状态记录。</td></tr>"
    run_line = ""
    if last_run:
        run_line = f"<div class='summary'>最近采集: {esc(last_run.get('collected_at',''))} · 新增{esc(last_run.get('new_jobs',0))}/变更{esc(last_run.get('changed_jobs',0))} · 模式{esc(last_run.get('mode','rule'))}</div>"
    body = f"""{_page_head('数据可靠性', '信息来源状态', '如实展示每个来源的能力、最近尝试与快照，不用合成数据填补暂时不可读的来源。', "<a class='btn ghost' href='/source-monitor'>Sheet 监控</a><a class='btn ghost' href='/today'>查看今日变更</a>")}
    <section class='notice'><b>登录型来源说明</b><p>腾讯文档、飞书等来源需要浏览器登录态。服务器不可直读时会明确标记 unavailable / client_sync，不因此自动关闭已有岗位。</p></section>
    {run_line}
    <section class='table-card'><div class='table-title'><div><p class='section-index'>SOURCES</p><h2>来源运行明细</h2></div><span>{len(sources or [])} 个来源</span></div><div class='table-scroll'><table class='tbl sources-table'><thead><tr><th>来源</th><th>状态</th><th>能力</th><th>说明</th><th>最近成功</th><th>最近尝试</th><th>最近成功快照</th><th>连续失败</th><th>条数</th></tr></thead><tbody>{rows}</tbody></table></div></section>
    """
    return _layout("来源状态", body, user=user, csrf=user.get("csrf_token",""))


def render_source_monitor(user, dashboard):
    summary = dashboard.get("summary") or {}
    sheet_rows = ""
    for row in dashboard.get("sheets") or []:
        state = row.get("health_state") or "DISCOVERED"
        cls = "tag-new" if state == "HEALTHY" else "tag-reopened"
        delta = "+{}/~{}/-{}".format(
            row.get("added_count") or 0, row.get("changed_count") or 0,
            row.get("removed_count") or 0)
        sheet_rows += f"""<tr>
          <td>{esc(row.get('source_id',''))}</td>
          <td>{esc(row.get('document_title',''))}</td>
          <td>{esc(row.get('sheet_name') or row.get('provider_sheet_id',''))}</td>
          <td><span class='tag {cls}'>{esc(state)}</span></td>
          <td>{esc(row.get('validation_code') or '—')}</td>
          <td>{esc(row.get('physical_row_count') or 0)} / {esc(row.get('structured_record_count') or 0)}</td>
          <td>{esc(delta)}</td>
          <td>{esc(row.get('last_run_at') or '—')}</td></tr>"""
    if not sheet_rows:
        sheet_rows = "<tr><td colspan='8' class='muted'>尚无 Sheet 监控运行。</td></tr>"
    alert_rows = "".join(
        f"<tr><td>{esc(row.get('severity',''))}</td><td>{esc(row.get('source_id') or '—')}</td>"
        f"<td>{esc(row.get('sheet_name') or '—')}</td><td>{esc(row.get('alert_code',''))}</td>"
        f"<td>{esc(row.get('detail',''))}</td><td>{esc(row.get('created_at',''))}</td></tr>"
        for row in (dashboard.get("alerts") or [])
    ) or "<tr><td colspan='6' class='muted'>当前没有开放告警。</td></tr>"
    run_rows = "".join(
        f"<tr><td>{esc(row.get('started_at',''))}</td><td>{esc(row.get('trigger_kind',''))}</td>"
        f"<td>{esc(row.get('status',''))}</td><td>{esc(row.get('discovered_documents',0))}</td>"
        f"<td>{esc(row.get('discovered_sheets',0))}</td><td>{esc(row.get('published_sheets',0))}</td>"
        f"<td>{esc(row.get('quarantined_sheets',0))}</td></tr>"
        for row in (dashboard.get("runs") or [])
    ) or "<tr><td colspan='7' class='muted'>尚无运行记录。</td></tr>"
    pipeline = " → ".join(dashboard.get("pipeline") or [])
    body = f"""{_page_head('SOURCE MONITOR', '文档与 Sheet 健康状态', pipeline, "<a class='btn ghost' href='/sources'>返回来源状态</a>")}
    <section class='metric-grid metric-grid-3' aria-label='监控摘要'>
      <article class='metric'><span>动态文档</span><strong>{esc(summary.get('documents',0))}</strong><small>已发现</small></article>
      <article class='metric metric-green'><span>健康 Sheet</span><strong>{esc(summary.get('healthySheets',0))}</strong><small>/ {esc(summary.get('sheets',0))}</small></article>
      <article class='metric metric-orange'><span>开放告警</span><strong>{esc(summary.get('openAlerts',0))}</strong><small>需处理</small></article>
    </section>
    <section class='table-card'><div class='table-title'><div><p class='section-index'>SHEETS</p><h2>逐 Sheet 健康</h2></div></div><div class='table-scroll'><table class='tbl'><thead><tr><th>来源</th><th>文档</th><th>Sheet</th><th>健康</th><th>校验</th><th>物理/结构化</th><th>增/改/删</th><th>最近运行</th></tr></thead><tbody>{sheet_rows}</tbody></table></div></section>
    <section class='table-card'><div class='table-title'><div><p class='section-index'>ALERTS</p><h2>授权、完整性与 schema 告警</h2></div></div><div class='table-scroll'><table class='tbl'><thead><tr><th>级别</th><th>来源</th><th>Sheet</th><th>代码</th><th>说明</th><th>时间</th></tr></thead><tbody>{alert_rows}</tbody></table></div></section>
    <section class='table-card'><div class='table-title'><div><p class='section-index'>RUNS</p><h2>可审计运行记录</h2></div></div><div class='table-scroll'><table class='tbl'><thead><tr><th>开始</th><th>触发</th><th>状态</th><th>文档</th><th>Sheet</th><th>发布</th><th>隔离</th></tr></thead><tbody>{run_rows}</tbody></table></div></section>"""
    return _layout("来源监控", body, user=user,
                   csrf=user.get("csrf_token", ""))
