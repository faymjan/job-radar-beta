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

def _layout(title, body, user=None, csrf="", current=""):
    uname = esc(user["display_name"]) if user else ""
    nav = ""
    if user:
        def nl(href, label, key):
            cur = " aria-current='page' class='active'" if current == key else ""
            return f"<a href='{href}'{cur}>{label}</a>"
        nav = f"""<nav class='nav' aria-label='主导航'>
          {nl('/jobs','找职位','jobs')}{nl('/for_me','为我推荐','recommend')}
          {nl('/applications','投递进度','applications')}{nl('/profile','我的','profile')}
        </nav>
        <div class='account'>
          <button class='account-trigger' type='button' aria-expanded='false' aria-controls='account-menu'>{uname}<span aria-hidden='true'>⌄</span></button>
          <div class='account-menu' id='account-menu' hidden>
            <a href='/profile'>我的画像</a><a href='/sources'>来源状态</a><button type='button' id='logout'>退出登录</button>
          </div>
        </div>"""
    else:
        nav = "<nav class='nav'><a href='/login'>登录 / 注册</a></nav>"
    return f"""<!DOCTYPE html>
<html lang='zh-CN'><head>
<meta charset='utf-8'>
<meta name='viewport' content='width=device-width,initial-scale=1'>
<meta name='robots' content='noindex,nofollow,noarchive,nosnippet'>
<meta name='csrf-token' content='{esc(csrf)}'>
<title>{esc(title)} · job-radar-beta</title>
<link rel='stylesheet' href='/static/style.css'>
</head><body>
<header class='top'><a class='brand' href='/jobs' aria-label='JobRadar 首页'>JobRadar</a>{nav}<button class='menu-toggle' type='button' aria-label='打开菜单' aria-expanded='false'>☰</button></header>
<main class='container' id='main-content'>{body}</main>
<nav class='mobile-nav' aria-label='移动端导航'>{('<a href="/jobs">职位</a><a href="/for_me">推荐</a><a href="/applications">进度</a><a href="/profile">我的</a>') if user else ''}</nav>
<div id='toast' class='toast' role='status' aria-live='polite' hidden></div>
<footer class='foot'>JobRadar · 仅限受邀账号 · 数据按账号隔离</footer>
{_watermark(user)}
<script src='/static/app.js'></script>
</body></html>"""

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
      <div class='filter-head'><h2>筛选职位</h2><button class='icon-btn filter-close' type='button' aria-label='关闭筛选'>×</button></div>
      <label>关键词<input name='company' value='{v('company')}' placeholder='公司名称'></label>
      <label>地点<input name='location' value='{v('location')}' placeholder='城市或地区'></label>
      <label>岗位方向<input name='position' value='{v('position')}' placeholder='岗位或技能'></label>
      {jiebie}
      <label>推荐级别<select name='rec_level'><option value=''>不限</option>{rec_opts}</select></label>
      <label>截止状态<select name='deadline_status'><option value=''>不限</option>{dl}</select></label>
      <label>投递状态<select name='app_status'>{ap}</select></label>
      <input type='hidden' name='sort' value='{v('sort')}'>
      <div class='filter-actions'><a class='btn ghost' href='{esc(action)}'>重置</a><button class='btn' type='submit'>查看 {esc(total or 0)} 个结果</button></div>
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
    tag_html = "".join(f"<span class='tag'>{x}</span>" for x in tags)
    label = f"{m.get('company','')} {m.get('position','')}"
    card = f"""
    <article class='card job-card' data-detail='/job/{jid}'>
      <a class='c-main' href='/job/{jid}' aria-label='查看{esc(label)}详情'>
        <div class='pos'>{esc(m['position'])}</div>
        <div class='c-top'><span class='co'>{esc(m['company'])}</span>{("<span aria-hidden='true'>·</span><span class='loc'>"+esc(m.get('location'))+"</span>") if m.get('location') else ''}</div>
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
        <section class='hero'>
          <h1>校招岗位雷达 · 灰度内测</h1>
          <p>AI 个性化校招岗位推荐。当前为受邀灰度内测,需邀请码注册。</p>
          <a class='btn' href='/login'>登录 / 注册</a>
        </section>
        <section class='note'>本服务不公开注册;岗位推荐基于你填写的画像动态计算,不承诺任何录取或投中。</section>
        """
        return _layout("首页", body)
    t = today_run or {}
    summary = f"今日采集: 新增 <b>{t.get('new_jobs',0)}</b> / 变更 <b>{t.get('changed_jobs',0)}</b> 岗位 · 评分模式 <b>{esc(t.get('mode','rule'))}</b>" if t else "今日尚无采集运行"
    src_line = ""
    if sources:
        parts = [f"{esc(s.get('source_id',''))}:{esc(s.get('state','?'))}" for s in sources]
        if parts:
            src_line = "<div class='summary'>来源状态: " + " · ".join(parts) + "</div>"
    cards = _cards_grouped((top_matches or [])[:12]) if (top_matches or []) else "<p class='muted'>暂无推荐。请先到「我的画像」完善信息,并等待每日采集评分。</p>"
    body = f"""
      <h1>你好,{esc(user['display_name'])}</h1>
      <div class='summary'>{summary}</div>
      {src_line}
      <h2>今日优先推荐</h2>
      <div class='cards'>{cards}</div>
    """
    return _layout("首页", body, user=user, csrf=user.get("csrf_token",""))

def render_login(error=""):
    body = f"""
    <h1>登录 / 注册</h1>
    <div id='msg' class='msg'>{esc(error)}</div>
    <div class='tabs'>
      <button class='tab active' data-tab='login'>已有账号登录</button>
      <button class='tab' data-tab='reg'>邀请码注册</button>
    </div>
    <form id='f-login' class='card'>
      <label>邮箱<input name='email' type='email' required></label>
      <label>密码<input name='password' type='password' required></label>
      <button class='btn' type='submit'>登录</button>
    </form>
    <form id='f-reg' class='card' style='display:none'>
      <label>邀请码<input name='invite_code' required></label>
      <label>邮箱<input name='email' type='email' required></label>
      <label>显示名<input name='display_name' required></label>
      <label>设置密码<input name='password' type='password' required minlength='8'></label>
      <button class='btn' type='submit'>注册并设置密码</button>
    </form>
    """
    return _layout("登录", body)

def render_jobs(user, jobs, page=1, total=0, page_size=20, filters=None):
    pager_html = _pager("/jobs", page, total, page_size, filters)
    f = filters or {}; active = [(k,v) for k,v in f.items() if v and k not in ('sort','group')]
    chips = "".join(f"<span class='filter-chip'>{esc(v)} <span aria-hidden='true'>×</span></span>" for _,v in active)
    cards = "<div class='job-list'>"+"".join(_job_card(j) for j in jobs)+"</div>" if jobs else "<div class='empty-state'><h2>没有找到符合条件的岗位</h2><p>尝试减少筛选条件，或清除全部筛选。</p><a class='btn' href='/jobs'>清除筛选</a></div>"
    sort = esc(f.get('sort','recommended'))
    body = f"""<div class='jobs-page-head'><h1>找职位</h1><p>发现适合你的校招、实习和应届岗位</p>
      <div class='quick-filters'><a href='/for_me'>为我推荐</a><a href='/today'>今日更新</a><a href='/jobs?deadline_status=CLOSING_SOON'>3天内截止</a><a href='/jobs?deadline_status=ROLLING'>长期有效</a></div></div>
      <div class='mobile-search'><label class='sr-only' for='mobile-keyword'>搜索公司、岗位或技能</label><input id='mobile-keyword' placeholder='搜索公司、岗位或技能'><button class='filter-open btn ghost' type='button'>筛选 {len(active) or ''}</button></div>
      <div class='jobs-workspace'>
        <aside class='filter-panel'>{_filter_form(f, '/jobs', extra=['jiebie'], total=total)}</aside>
        <section class='results' id='job-results' aria-labelledby='results-title'><div class='results-toolbar'><div><h2 id='results-title'>共 {total:,} 个岗位</h2><p>持续更新并核验岗位信息</p></div><label>排序<select id='sort-select'><option value='recommended' {'selected' if sort=='recommended' else ''}>推荐优先</option><option value='updated' {'selected' if sort=='updated' else ''}>最近更新</option><option value='deadline' {'selected' if sort=='deadline' else ''}>即将截止</option><option value='complete' {'selected' if sort=='complete' else ''}>信息最完整</option><option value='company' {'selected' if sort=='company' else ''}>公司名称</option></select></label></div>
        <div class='active-filters'>{chips}{("<a href='/jobs'>清除全部</a>") if active else ''}</div>{cards}{pager_html}</section>
        <aside class='detail-preview' aria-label='职位详情预览'><div class='preview-empty'><span aria-hidden='true'>▤</span><h2>选择一个职位查看详情</h2><p>不会离开当前筛选结果</p></div><iframe title='职位详情预览' hidden></iframe></aside>
      </div><div class='drawer-backdrop' hidden></div>"""
    return _layout("找职位", body, user=user, csrf=user.get("csrf_token",""), current="jobs")

def render_matches(user, matches, page, total, page_size, tab, filters=None):
    title = "为我推荐" if tab == "for_me" else "即将截止"
    pager_html = _pager(f"/{tab}", page, total, page_size, filters)
    cards = _cards_grouped(matches) if matches else "<p class='muted'>暂无匹配岗位。请先完善画像,或放宽筛选。</p>"
    body = f"""<h1>{title}</h1>
      <p class='muted'>按账号隔离的个性化推荐; 按公司分组。</p>
      {_filter_form(filters, f'/{tab}')}
      <div class='cards'>{cards}</div>
      {pager_html}"""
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
    p = f"<nav class='pager' aria-label='职位分页'><span>显示 {start}–{end} / 共 {total} 个岗位</span><div>"
    if page > 1:
        p += f" <a class='pg' href='{esc(link(page-1))}'>上一页</a>"
    if page < total_pages:
        p += f" <a class='pg' href='{esc(link(page+1))}'>下一页</a>"
    p += f" <label>每页<select class='page-size'><option value='20' {'selected' if page_size==20 else ''}>20</option><option value='40' {'selected' if page_size==40 else ''}>40</option></select></label></div></nav>"
    return p

def render_today(user, diffs, run=None, sources=None):
    items = ""
    for d in diffs:
        items += f"""<li><span class='tag tag-{esc(d['change_type'])}'>{esc(d['change_type'])}</span>
          <b>{esc(d['company'])}</b> · {esc(d['position'])} <span class='muted'>{esc(d['location'])}</span></li>"""
    if not items:
        items = "<li class='muted'>今日暂无更新。运行每日采集后将在此显示新增/变更岗位。</li>"
    src_line = ""
    if sources:
        parts = [f"{esc(s.get('source_id',''))}:{esc(s.get('state','?'))}(连失{esc(s.get('consecutive_failures',0))})" for s in sources]
        src_line = "<div class='summary'>来源状态: " + " · ".join(parts) + "</div>"
    run_line = ""
    if run:
        run_line = f"<div class='summary'>最近采集: {esc(run.get('collected_at',''))} · 新增{esc(run.get('new_jobs',0))}/变更{esc(run.get('changed_jobs',0))} · 模式{esc(run.get('mode','rule'))}</div>"
    body = f"<h1>今日更新</h1>{run_line}{src_line}<ul class='diff'>{items}</ul>"
    return _layout("今日更新", body, user=user, csrf=user.get("csrf_token",""))

def render_profile(user, profile, draft=None):
    p = profile or {}
    def v(k): return esc(p.get(k, ""))
    exps = p.get("experiences") or []
    langs = p.get("languages") or {}
    weights = p.get("pref_weights") or {}
    body = f"""
    <h1>我的画像</h1>
    <div id='msg' class='msg'></div>
    <form id='f-profile' class='card'>
      <label>毕业年份<input name='grad_year' type='number' value='{v('grad_year')}'></label>
      <label>学历<input name='degree' value='{v('degree')}'></label>
      <label>本科院校<input name='school_ug' value='{v('school_ug')}'></label>
      <label>本科专业<input name='major_ug' value='{v('major_ug')}'></label>
      <label>研究生院校<input name='school_grad' value='{v('school_grad')}'></label>
      <label>研究生专业<input name='major_grad' value='{v('major_grad')}'></label>
      <label>项目/实习经历(每行一条)<textarea name='experiences' rows='4'>{esc(chr(10).join(exps))}</textarea></label>
      <label>语言能力(JSON, 如 {{"英语":"雅思7.0"}} )<textarea name='languages' rows='3'>{esc(json.dumps(langs, ensure_ascii=False))}</textarea></label>
      <label>意向岗位(逗号分隔)<input name='intent_positions' value='{esc(', '.join(p.get('intent_positions',[]) or []))}'></label>
      <label>意向行业(逗号分隔)<input name='intent_industries' value='{esc(', '.join(p.get('intent_industries',[]) or []))}'></label>
      <label>意向城市(逗号分隔)<input name='intent_cities' value='{esc(', '.join(p.get('intent_cities',[]) or []))}'></label>
      <label>薪资底线<input name='salary_floor' type='number' value='{v('salary_floor')}'></label>
      <label>技术接受度
        <select name='tech_tolerance'>
          {''.join(f"<option value='{o}' {'selected' if p.get('tech_tolerance')==o else ''}>{o}</option>" for o in ['low','mid','high'])}
        </select></label>
      <label>排除岗位(逗号分隔)<input name='excluded_positions' value='{esc(', '.join(p.get('excluded_positions',[]) or []))}'></label>
      <label>职业方向<input name='career_direction' value='{v('career_direction')}'></label>
      <label>偏好权重(JSON, 可选 career_weight/overseas_weight 等)<textarea name='pref_weights' rows='3'>{esc(json.dumps(weights, ensure_ascii=False))}</textarea></label>
      <label>自我介绍
        <textarea name='self_intro' rows='5'>{v('self_intro')}</textarea></label>
      <div class='row'>
        <button class='btn' type='button' id='btn-draft'>先用 AI 生成画像草稿</button>
        <button class='btn sm' type='submit'>直接保存画像</button>
      </div>
    </form>
    <div id='draft-panel' class='card' style='display:none'></div>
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
        rows += f"""<li><b>{esc(a['company'])}</b> · {esc(a['position'])} <span class='tag'>{esc(APP_STATUS_LABELS.get(st,st))}</span>
          <span class='muted'>{esc(a.get('location',''))}</span>
          <span class='muted'>更新 {esc(a.get('updated_at',''))}</span>
          {esc(a.get('note','')) and ('<span class="note">'+esc(a.get('note',''))+'</span>') or ''}
          <a class='btn sm ghost' href='/job/{esc(a['job_id'])}'>详情</a></li>"""
    if not rows:
        rows = "<li class='muted'>暂无投递记录。在岗位卡片或详情页标记状态后会出现在这里。</li>"
    body = f"<h1>投递记录</h1><ul class='diff'>{rows}</ul>"
    return _layout("投递记录", body, user=user, csrf=user.get("csrf_token",""), current="applications")

def render_job(user, job, app=None):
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
      <section class='detail-section'><h2>信息来源</h2><p>{src_line}</p>{('<p>'+apply_instruction+'</p>') if apply_instruction else ''}</section>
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
    body = f"""
    <h1>来源状态</h1>
    <p class='muted'>登录型来源(腾讯文档/飞书)需浏览器登录态, 服务器端不可直读时如实显示 unavailable/client_sync, 绝不回填合成数据、绝不因此关闭岗位。本服务不谎称「服务端自动监控」。</p>
    {run_line}
    <table class='tbl'><thead><tr><th>来源</th><th>状态</th><th>能力</th><th>说明</th><th>最近成功</th><th>最近尝试</th><th>最近成功快照</th><th>连续失败</th><th>条数</th></tr></thead>
    <tbody>{rows}</tbody></table>
    """
    return _layout("来源状态", body, user=user, csrf=user.get("csrf_token",""))
