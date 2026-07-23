# -*- coding: utf-8 -*-
"""岗位精选 · AI 对话式筛选(v4.3)。

用户像聊天一样描述诉求(「我想找福利待遇好、少加班的算法岗, base 杭州/上海」),
系统理解 → 过滤 → 结合公司风评排序 → 给出解释性推荐。

学习机制:
- user_feedback(applied_failed / not_interested / liked / hide_company)持续影响后续排序;
- 对话历史保留, 多轮可以追加条件(「再看看不需要加班的」)。

诚实纪律:
- 风评相关内容一律标注「公开反馈/AI 整理, 仅供参考」;
- 意图理解结果在回复中明示(让用户确认 AI 没有误解);
- 找不到就说找不到, 不硬凑。
"""
import json, re, urllib.request

import config, store, reputation

# ---------- 意图词表 ----------
CITIES = ["北京", "上海", "深圳", "广州", "杭州", "成都", "南京", "武汉", "西安", "苏州",
          "长沙", "合肥", "厦门", "天津", "重庆", "青岛", "大连", "东莞", "佛山", "珠海",
          "无锡", "宁波", "郑州", "福州", "济南", "长春", "沈阳", "昆明", "贵阳", "南昌", "石家庄", "太原", "兰州", "哈尔滨"]

POSITION_WORDS = ["后端", "前端", "全栈", "算法", "机器学习", "深度学习", "大模型", "NLP", "CV",
                  "数据分析", "数据开发", "数据科学", "产品", "产品经理", "运营", "测试", "测开",
                  "运维", "SRE", "安全", "硬件", "嵌入式", "FPGA", "芯片", "IC", "结构", "电气",
                  "机械", "材料", "化工", "生物", "医药", "医学", "财务", "会计", "金融", "量化",
                  "风控", "法务", "人力", "HR", "设计", "视觉", "交互", "游戏策划", "游戏开发",
                  "客户端", "安卓", "Android", "iOS", "Java", "C++", "Python", "Go", "Golang",
                  "自动驾驶", "智驾", "仿真", "控制", "工艺", "研发", "管培", "销售", "市场", "审计", "咨询"]

NATURE_WORDS = {"国企": ["国企"], "央企": ["央企", "一汽", "东风", "国网"], "外企": ["外企", "外资"],
                "大厂": ["大厂", "头部互联网"], "银行": ["银行"], "券商": ["证券", "券商"],
                "基金": ["基金", "私募", "量化"], "车企": ["汽车", "车企"], "新能源": ["新能源", "光伏", "储能", "电池"],
                "半导体": ["半导体", "芯片", "集成电路"], "游戏": ["游戏"], "快消": ["快消"], "医药": ["医药", "药企", "医疗"]}

# 少加班/福利类偏好 → 风评维度
CHILL_WORDS = ["不加班", "少加班", "wlb", "965", "955", "双休", "躺平", "轻松", "work-life", "worklife", "平衡"]
RICH_WORDS = ["福利好", "待遇好", "福利", "待遇", "高薪", "工资高", "薪酬", "钱多多", "回报"]
STABLE_WORDS = ["稳定", "安稳", "编制", "户口", "不裁员"]

OPEN_STATUSES = ("OPEN", "CLOSING_SOON", "DUE_TODAY", "ROLLING", "UNKNOWN")


def extract_intent(message):
    """规则意图抽取(始终可用)。返回结构化 intent。"""
    msg = (message or "").strip()
    low = msg.lower()
    intent = {"cities": [], "positions": [], "natures": [], "exclude": [],
              "prefer_chill": False, "prefer_rich": False, "prefer_stable": False,
              "raw": msg}
    for c in CITIES:
        if c in msg:
            intent["cities"].append(c)
    for w in POSITION_WORDS:
        if w.lower() in low and w not in intent["positions"]:
            intent["positions"].append(w)
    for label, words in NATURE_WORDS.items():
        if any(w in msg for w in words) or label in msg:
            intent["natures"].append(label)
    if any(w in low for w in CHILL_WORDS) or any(w in msg for w in ["不加班", "少加班", "双休"]):
        intent["prefer_chill"] = True
    if any(w in msg for w in RICH_WORDS):
        intent["prefer_rich"] = True
    if any(w in msg for w in STABLE_WORDS):
        intent["prefer_stable"] = True
    # 排除: 「不要X」「不想X」「排除X」「别来X」后的短词
    for m in re.findall(r"(?:不要|不想|别|排除|不去)([\u4e00-\u9fa5A-Za-z]{2,8})", msg):
        intent["exclude"].append(m)
    return intent


def _deepseek_intent(message):
    """复杂表述时借助 DeepSeek 抽取意图(失败返回 None, 静默降级规则)。"""
    if not config.DEEPSEEK_API_KEY:
        return None
    prompt = (
        "你是校招求职助手的意图解析器。请把用户的求职诉求解析为 JSON, 只输出 JSON:\n"
        '{"cities":[城市], "positions":[岗位关键词], "natures":[公司性质如 国企/外企/大厂/游戏/新能源], '
        '"prefer_chill":是否想少加班, "prefer_rich":是否看重福利待遇, "prefer_stable":是否看重稳定, '
        '"exclude":[想排除的词], "note":"15字内需求总结"}\n'
        f"用户说: {message[:400]}")
    try:
        req = urllib.request.Request(
            f"{config.DEEPSEEK_BASE}/chat/completions",
            data=json.dumps({"model": config.DEEPSEEK_MODEL,
                             "messages": [{"role": "user", "content": prompt}],
                             "temperature": 0.1, "max_tokens": 350}).encode("utf-8"),
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {config.DEEPSEEK_API_KEY}"}, method="POST")
        with urllib.request.urlopen(req, timeout=25) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        text = payload["choices"][0]["message"]["content"].strip().strip("`").removeprefix("json").strip()
        data = json.loads(text)
        return {"cities": [str(x) for x in data.get("cities", [])][:6],
                "positions": [str(x) for x in data.get("positions", [])][:8],
                "natures": [str(x) for x in data.get("natures", [])][:6],
                "exclude": [str(x) for x in data.get("exclude", [])][:6],
                "prefer_chill": bool(data.get("prefer_chill")),
                "prefer_rich": bool(data.get("prefer_rich")),
                "prefer_stable": bool(data.get("prefer_stable")),
                "note": str(data.get("note", ""))[:30],
                "raw": message, "via": "deepseek"}
    except Exception:
        return None


def merge_intent(rule, ds):
    """DeepSeek 意图与规则意图合并(并集, 布尔取或)。"""
    if not ds:
        return rule
    out = dict(rule)
    for k in ("cities", "positions", "natures", "exclude"):
        seen = list(out.get(k, []))
        for v in ds.get(k, []):
            if v not in seen:
                seen.append(v)
        out[k] = seen
    for k in ("prefer_chill", "prefer_rich", "prefer_stable"):
        out[k] = bool(out.get(k)) or bool(ds.get(k))
    if ds.get("note"):
        out["note"] = ds["note"]
    out["via"] = "deepseek"
    return out


def _intent_where(intent):
    """把意图转成 SQL 条件与参数。"""
    where, params = [], []
    if intent.get("cities"):
        ors = " OR ".join("location LIKE ?" for _ in intent["cities"])
        where.append(f"({ors})")
        params += ["%" + c + "%" for c in intent["cities"]]
    if intent.get("positions"):
        ors = " OR ".join("(position LIKE ? OR requirements LIKE ?)" for _ in intent["positions"])
        where.append(f"({ors})")
        for p in intent["positions"]:
            params += ["%" + p + "%", "%" + p + "%"]
    for ex in intent.get("exclude", []):
        where.append("position NOT LIKE ? AND company NOT LIKE ?")
        params += ["%" + ex + "%", "%" + ex + "%"]
    return where, params


def _rank_job(job, intent, penalties):
    """排序分: 完整度 + 风评匹配 + 反馈学习。"""
    score = (job.get("completeness") or 0) * 0.5
    rep = reputation.get_reputation(job.get("company") or "")
    why_rep = None
    if rep:
        rep_score = 0.0
        if intent.get("prefer_chill"):
            rep_score += (6 - int(rep.get("overtime", 3))) * 6      # 加班越少分越高
        if intent.get("prefer_rich"):
            rep_score += int(rep.get("benefits", 3)) * 6
        if intent.get("prefer_stable"):
            rep_score += int(rep.get("culture", 3)) * 3
        if not (intent.get("prefer_chill") or intent.get("prefer_rich") or intent.get("prefer_stable")):
            rep_score += (int(rep.get("benefits", 3)) + int(rep.get("culture", 3))) * 2
        score += rep_score
        why_rep = rep
    # 公司性质偏好: 命中风评 tags 或行业关键词时加成
    for nat in intent.get("natures", []):
        blob = " ".join([job.get("industry") or "", job.get("company") or "",
                         " ".join((why_rep or {}).get("tags", []))])
        if any(w in blob for w in NATURE_WORDS.get(nat, [nat])):
            score += 12
    pen = penalties["companies"].get(job.get("company") or "", 0)
    score += pen * 8
    if penalties["companies"].get(job.get("company") or "", 0) <= -99:
        score -= 1000  # hide_company: 不再出现
    for word, w in penalties["positions"].items():
        if word and word in (job.get("position") or ""):
            score += w * 5
    # 临截止加成: 有明确截止且快的排前一点(营造紧迫感但不过度)
    if job.get("deadline_status") in ("CLOSING_SOON", "DUE_TODAY"):
        score += 6
    elif job.get("deadline_status") in ("EXPIRED", "OFFICIAL_CLOSED"):
        score -= 1000
    return score, why_rep


def search_with_intent(uid, intent, limit=None):
    """按意图检索并排序。返回 [(job, score, rep)]。"""
    import completeness as comp
    limit = limit or config.CURATE_MAX_ITEMS
    c = store.conn()
    where = [comp.visible_where(), "deadline_status NOT IN ('EXPIRED','OFFICIAL_CLOSED')"]
    params = []
    iw, ip = _intent_where(intent)
    where += iw
    params += ip
    sql = "SELECT * FROM jobs WHERE " + " AND ".join(where) + \
          " ORDER BY completeness DESC LIMIT 300"
    rows = c.execute(sql, params).fetchall()
    c.close()
    penalties = store.feedback_penalties(uid)
    scored = []
    for r in rows:
        job = dict(r)
        s, rep = _rank_job(job, intent, penalties)
        if s > -500:
            scored.append((job, s, rep))
    scored.sort(key=lambda x: -x[1])
    return scored[:limit]


def _fmt_job_line(i, job, rep):
    line = f"{i}. {job.get('company','?')} · {job.get('position','?')}"
    if job.get("location"):
        line += f"({job['location']})"
    if rep and rep.get("summary"):
        line += f" —— {rep['summary']}"
    return line


def build_reply(intent, scored):
    """生成解释性回复(明示理解到的条件, 找不到直说)。"""
    parts = []
    conds = []
    if intent.get("positions"):
        conds.append("岗位方向: " + "、".join(intent["positions"][:4]))
    if intent.get("cities"):
        conds.append("城市: " + "、".join(intent["cities"][:4]))
    prefs = []
    if intent.get("prefer_chill"):
        prefs.append("少加班")
    if intent.get("prefer_rich"):
        prefs.append("福利待遇好")
    if intent.get("prefer_stable"):
        prefs.append("稳定")
    if prefs:
        conds.append("偏好: " + "、".join(prefs))
    if intent.get("exclude"):
        conds.append("排除: " + "、".join(intent["exclude"][:3]))
    if conds:
        parts.append("我理解你在找: " + "; ".join(conds) + "。")
    else:
        parts.append("我先按「信息完整、仍在招」为你挑了一批, 你可以继续补充方向、城市或偏好。")
    if not scored:
        parts.append("目前池子里没有同时满足这些条件的岗位。可以放宽城市/方向再试试, 或换个说法。")
        return "\n".join(parts)
    parts.append(f"为你筛出 {len(scored)} 个最匹配的岗位:")
    for i, (job, s, rep) in enumerate(scored[:5], 1):
        parts.append(_fmt_job_line(i, job, rep))
    if len(scored) > 5:
        parts.append(f"(另有 {len(scored)-5} 个见下方列表)")
    used_rep = any(rep for _, _, rep in scored)
    if used_rep and (intent.get("prefer_chill") or intent.get("prefer_rich")):
        parts.append("排序参考了公司风评(公开反馈整理, 仅供参考)。觉得哪个不合适, 点「不感兴趣」或直接告诉我, 我会记住并调整。")
    else:
        parts.append("觉得哪个不合适, 点「不感兴趣」或直接告诉我, 我会记住并持续调整推荐。")
    return "\n".join(parts)


def chat(uid, message):
    """一轮对话: 存用户消息 → 意图 → 检索排序 → 存助手消息。返回 {reply, jobs, intent}。"""
    store.add_curate_message(uid, "user", message)
    intent = extract_intent(message)
    ds = _deepseek_intent(message)
    intent = merge_intent(intent, ds)
    scored = search_with_intent(uid, intent)
    reply = build_reply(intent, scored)
    jobs = []
    for job, s, rep in scored:
        item = {k: job.get(k) for k in
                ("job_id", "company", "position", "location", "industry", "batch",
                 "deadline_status", "days_left", "deadline_at", "apply_url", "requirements")}
        for key in ("jiebie_years", "sources"):
            v = job.get(key)
            if isinstance(v, str):
                try:
                    v = json.loads(v or "[]")
                except Exception:
                    v = []
            item[key] = v
        if rep:
            item["reputation"] = {"benefits": rep.get("benefits"), "overtime": rep.get("overtime"),
                                  "culture": rep.get("culture"), "tags": rep.get("tags", []),
                                  "summary": rep.get("summary"), "disclaimer": rep.get("disclaimer")}
        jobs.append(item)
    store.add_curate_message(uid, "assistant", reply,
                             meta={"intent": {k: v for k, v in intent.items() if k != "raw"},
                                   "job_ids": [j["job_id"] for j in jobs]})
    return {"reply": reply, "jobs": jobs, "intent": {k: v for k, v in intent.items() if k != "raw"}}
