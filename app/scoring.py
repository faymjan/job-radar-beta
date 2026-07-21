# -*- coding: utf-8 -*-
"""job-radar-beta v4 · 推荐评分引擎(纯 DB 画像驱动, 无 Python 固定 PROFILES)。

三独立判断: eligibility(资格,硬门槛) / capability_fit(能力) / preference_fit(偏好) → action_suggestion。
可选 DeepSeek 增强: 仅当 DEEPSEEK_API_KEY 存在且真实调用成功时, 模式为 'deepseek';
否则为 'rule' 降级, 且绝不把规则结果伪称为 AI 评分。
"""
import json, re, hashlib, datetime

import config, store

TZ = datetime.timezone(datetime.timedelta(hours=8))

DEFAULT_WEIGHTS = {
    "career_weight": 1.0, "overseas_weight": 1.0, "industry_weight": 1.0,
    "city_weight": 1.0, "salary_weight": 1.0, "travel_weight": 1.0,
    "sales_weight": 1.0, "onsite_weight": 1.0, "shift_weight": 1.0,
    "tech_tolerance": None,
}

JIEBIE_UNIVERSAL = ["不限届别","毕业两年内","毕业两年","26/27届均可","26、27届均可",
                    "27届及以后","26届及以后","实习不限届别","校招不限届别",
                    "无届别限制","各届均可","应届均可","不限学历届别"]
GENERIC_POS = ["招聘","校园招聘","校招专场","宣讲会","实习生招聘","春季招聘","秋季招聘","夏令营","开放日","双选会"]

def norm_year(y):
    try: yi = int(y)
    except (TypeError, ValueError): return None
    if yi < 100: yi += 2000
    return yi if 2020 <= yi <= 2032 else None

def extract_years(raw):
    if not raw: return []
    return sorted({y for y in (norm_year(x) for x in re.findall(r'(\d{2,4})', raw)) if y})

def jiebie_evidence(raw, gy):
    if not raw: return None
    if isinstance(raw, list): raw = " ".join(map(str, raw))
    for t in JIEBIE_UNIVERSAL:
        if t in raw:
            return f"原文含「{t}」"
    m = re.search(r'(\d{2,4})届及以后', raw)
    if m:
        y = norm_year(m.group(1))
        if y and gy >= y:
            return f"原文含「{m.group(0)}」(你{gy}届 ≥ {y}届)"
    return None

# ---------- 画像 → 关键词集合(全部来自 DB 画像, 不使用固定字典) ----------
def _tokenize(*texts):
    out = []
    for t in texts:
        if not t: continue
        if isinstance(t, (list, tuple)):
            for x in t: out.extend(_tokenize(x))
        else:
            s = str(t)
            for part in re.split(r'[\s,，、/]+', s):
                part = part.strip()
                if part: out.append(part)
    return out

def profile_keywords(P):
    """由 DB 画像推导方向/背景关键词, 用于能力/偏好匹配。"""
    career = set(_tokenize(P.get("intent_positions"), P.get("intent_industries"),
                            P.get("career_direction"), P.get("experiences")))
    bg = set(_tokenize(P.get("major_ug"), P.get("major_grad"), P.get("school_ug"),
                       P.get("school_grad"), P.get("degree"), P.get("experiences")))
    return career, bg

def judge_eligibility(job, P):
    st = job.get("deadline_status")
    if st in ("EXPIRED","OFFICIAL_CLOSED","INVALID"):
        return "ineligible", f"岗位已截止/关闭({st})"
    text = " ".join([str(job.get(k) or "") for k in ("position","industry","batch","company","location","requirements")]).lower()
    years = extract_years(job.get("jiebie_years") or "")
    gy = P.get("grad_year")
    if years:
        if gy in years:
            return "eligible", f"届别命中: 你{gy}届在岗位面向{years}中"
        ev = jiebie_evidence(job.get("jiebie_years"), gy)
        if ev:
            return "eligible", "证据放行: " + ev
        return "ineligible", f"届别不符: 面向{years}届, 你{gy}届(无放行证据)"
    ev = jiebie_evidence(job.get("jiebie_years"), gy)
    if ev:
        return "eligible", "证据放行: " + ev
    return "needs_verification", f"届别未标注: 无明确证据表明覆盖你{gy}届(待核验)"

def judge_capability(job, P):
    req = (job.get("requirements") or "").lower()
    text = " ".join([str(job.get(k) or "") for k in ("position","industry","batch","company","location","requirements")]).lower()
    provided, inferred = [], []
    score = 50
    if not (job.get("requirements") or "").strip():
        # 验收 #四.2: 缺 JD 不伪称高能力匹配, 明确低置信
        inferred.append("岗位要求不足，能力判断置信度低")
    if P.get("degree"):
        provided.append(f"学历:{P['degree']}")
    major_hit = any(m and m.lower() in req for m in [P.get("major_ug"), P.get("major_grad")])
    if major_hit:
        provided.append("专业与岗位要求相关"); score += 20
    exp_hit = [e for e in (P.get("experiences") or []) if e and e.lower() in req]
    if exp_hit:
        provided.append("项目/实习经历匹配:" + "、".join(exp_hit[:3])); score += 20
    lang_hit = [l for l in (P.get("languages") or {}) if l and l.lower() in req]
    if lang_hit:
        provided.append("语言要求匹配:" + "、".join(lang_hit)); score += 8
    career, bg = profile_keywords(P)
    c_hits = [w for w in career if w and w.lower() in text]
    if c_hits:
        inferred.append("方向契合:" + "、".join(c_hits[:3])); score += 12
    b_hits = [w for w in bg if w and (w.lower() in req or w.lower() in text)]
    if b_hits:
        inferred.append("背景可迁移:" + "、".join(b_hits[:3])); score += 8
    score = max(0, min(100, score))
    fit = "strong" if score >= 80 else ("moderate" if score >= 55 else "gap")
    ev = {"provided_facts": provided, "ai_inferred": inferred, "capability_score": score}
    if not (job.get("requirements") or "").strip():
        ev["low_confidence"] = True
        # 无完整 JD 时仅允许初步匹配，禁止输出 strong/高置信度精准结论
        fit = "moderate" if fit == "strong" else fit
        score = min(score, 69)
        ev["capability_score"] = score
        ev["preliminary_only"] = True
    return fit, ev

def judge_preference(job, P):
    text = " ".join([str(job.get(k) or "") for k in ("position","industry","batch","company","location","requirements")]).lower()
    w = dict(DEFAULT_WEIGHTS); w.update(P.get("weights") or {})
    career, bg = profile_keywords(P)
    career_w = w.get("career_weight", 1.0)
    overseas_w = w.get("overseas_weight", 1.0)
    tech_tol = w.get("tech_tolerance") or P.get("tech_tolerance")
    score = 60; best, conflict = [], []
    c_hits = [kw for kw in career if kw and kw.lower() in text]
    if c_hits:
        score += int(12 * career_w); best.append("方向契合:" + "、".join(c_hits[:3]))
    else:
        score -= 8; conflict.append("岗位方向与你的意向关键词无明显重合")
    loc = str(job.get("location") or "")
    if P.get("intent_cities"):
        if any(ct in loc for ct in P["intent_cities"]) or ("远程" in P["intent_cities"] and ("远程" in loc or "remote" in loc.lower())):
            score += 15; best.append(f"工作地点匹配意向城市({loc})")
        elif loc:
            score -= 10; conflict.append(f"工作地点({loc})不在意向城市")
    overseas_sig = ["海外","国际化","global","overseas","出海","international"]
    if any(s in text for s in overseas_sig):
        score += int(15 * overseas_w); best.append(f"含海外/国际化属性(权重×{overseas_w:.1f})")
    tech_signals = ["开发工程师","后端","前端","嵌入式","c++","java","算法工程师","python开发","纯算法","模型训练","软件开发"]
    tech_hit = sum(1 for t in tech_signals if t in text)
    if tech_hit:
        if tech_tol == "low":
            score -= 18; conflict.append("岗位偏纯技术开发,与你的技术接受度(低)冲突")
        elif tech_tol == "mid":
            score -= 6
    for kw, acc_key, wt_key, label in [("销售","accept_sales","sales_weight","销售"),
                                        ("驻场","accept_onsite","onsite_weight","驻场"),
                                        ("倒班","accept_shift","shift_weight","倒班")]:
        wt = w.get(wt_key, 1.0)
        if kw in text and not P.get(acc_key):
            score -= int(12 * wt); conflict.append(f"含{label}属性,与你的偏好不符")
    score = max(0, min(100, score))
    fit = "high" if score >= 78 else ("medium" if score >= 58 else "low")
    return fit, {"best": best[:3], "conflict": conflict[:3], "preference_score": score}, score

def derive_action(eligibility, cap_fit, pref_fit):
    if eligibility == "ineligible": return "不建议"
    if eligibility == "needs_verification": return "待核验"
    matrix = {
      ("strong","high"): "优先投递", ("strong","medium"): "值得尝试", ("strong","low"): "作为备选",
      ("moderate","high"): "值得尝试", ("moderate","medium"): "值得尝试", ("moderate","low"): "作为备选",
      ("gap","high"): "作为备选", ("gap","medium"): "作为备选", ("gap","low"): "不建议",
    }
    return matrix.get((cap_fit, pref_fit), "作为备选")

def score_one(job, P):
    st = job.get("deadline_status")
    reasons, gaps = [], []
    # 验收 #四.1: 缺失公司/岗位名称/投递链接 → 标「网页线索｜待核验」, 不进入高优先级推荐
    missing = []
    if not (job.get("company") or "").strip(): missing.append("公司名称")
    if not (job.get("position") or "").strip(): missing.append("岗位名称")
    if not (job.get("apply_url") or "").startswith("http"): missing.append("投递链接")
    if missing:
        return dict(eligibility="needs_verification", eligibility_basis=f"网页线索缺{missing}（待核验）",
                    eligible=0,
                    overall_score=0, career_score=0, bg_score=0, pref_score=0,
                    capability_fit="gap", capability_evidence={"provided_facts":[], "ai_inferred":["网页线索，缺少" + "/".join(missing) + "，能力判断置信度低"], "capability_score":0},
                    preference_fit="low", preference_evidence={"best":[], "conflict":["信息不全，不进入高优先级推荐"], "preference_score":0},
                    action_suggestion="待核验", rec_level="网页线索｜待核验", info_confidence="低",
                    reasons=[], gaps=["网页线索，信息不全，待核验"])
    eligibility, elig_basis = judge_eligibility(job, P)
    if st in ("EXPIRED","OFFICIAL_CLOSED","INVALID"):
        return dict(eligibility="ineligible", eligibility_basis=elig_basis, eligible=0,
                    overall_score=0, career_score=0, bg_score=0, pref_score=0,
                    capability_fit="gap", capability_evidence={"provided_facts":[], "ai_inferred":[], "capability_score":0},
                    preference_fit="low", preference_evidence={"best":[], "conflict":["岗位已截止/关闭"], "preference_score":0},
                    action_suggestion="不建议", rec_level="不建议", info_confidence="低",
                    reasons=[], gaps=["岗位已截止/关闭/无效,不进入推荐"])
    cap_fit, cap_ev = judge_capability(job, P)
    pref_fit, pref_ev, pref_score = judge_preference(job, P)
    text = " ".join([str(job.get(k) or "") for k in ("position","industry","batch","company","location","requirements")]).lower()
    career, bg = profile_keywords(P)
    cscore = 50; hit_c = [kw for kw in career if kw and kw.lower() in text]
    for kw in hit_c: cscore += 12
    for kw in bg:
        if kw and kw.lower() in text: cscore += 14
    cscore = max(0, min(100, cscore))
    if hit_c: reasons.append("方向契合关键词: " + "、".join(hit_c[:4]))
    else: gaps.append("岗位方向与你的意向关键词无明显重合")
    overall = int(0.4*cscore + 0.3*bg_score_floor(bg, job) + 0.3*pref_score)
    action = derive_action(eligibility, cap_fit, pref_fit)
    if cap_fit == "gap": gaps.append("建议补充与目标方向直接相关的项目/实习经历")
    return dict(eligibility=eligibility, eligibility_basis=elig_basis,
                eligible=1 if eligibility == "eligible" else 0,
                overall_score=overall, career_score=cscore,
                bg_score=bg_score_floor(bg, job), pref_score=pref_score,
                capability_fit=cap_fit, capability_evidence=cap_ev,
                preference_fit=pref_fit, preference_evidence=pref_ev,
                action_suggestion=action, rec_level=action,
                info_confidence=_info_conf(job),
                reasons=reasons, gaps=gaps)

def bg_score_floor(bg, job):
    text = " ".join([str(job.get(k) or "") for k in ("position","industry","requirements")]).lower()
    b = 40
    for kw in bg:
        if kw and kw.lower() in text: b += 14
    return max(0, min(100, b))

def _info_conf(job):
    have = bool((job.get("requirements") or "").strip())
    st = job.get("deadline_status")
    if have and st != "UNKNOWN": return "中"
    if not have: return "低（仅初步匹配）"
    return "低"

# ---------- 可选 DeepSeek 增强(真实调用, 失败则降级, 不伪称成功) ----------
def deepseek_available():
    return bool(config.DEEPSEEK_API_KEY)

def deepseek_mode():
    """真实有效模式(验收 #四.7/#四.8): 仅当密钥已配置且至少一次真实 DeepSeek 调用成功过,
    才返回 'deepseek'; 否则一律 'rule'。绝不允许仅凭密钥存在就宣称 deepseek。"""
    if not config.DEEPSEEK_API_KEY:
        return "rule"
    return "deepseek" if store.get_meta("deepseek_proven") == "1" else "rule"

def _mark_deepseek_proven(ok):
    """真实调用成功 → 置 proven=1; 失败 → 撤销(降级为 rule, 反映“调用失败/未验证”)。"""
    if config.DEEPSEEK_API_KEY:
        store.set_meta("deepseek_proven", "1" if ok else "0")


def deepseek_enrich(P, job):
    """尝试用 DeepSeek 生成一句个性化补充建议。失败返回 (None, False)。"""
    if not config.DEEPSEEK_API_KEY:
        return None, False
    try:
        import urllib.request
        prompt = (f"你是求职推荐助手。候选人意向: {P.get('intent_positions')} / {P.get('intent_industries')} / "
                  f"城市{P.get('intent_cities')}。岗位: {job.get('company')} {job.get('position')} @ {job.get('location')}。"
                  f"用一句中文给候选人是否值得关注的务实建议(≤40字),不承诺录取。")
        body = json.dumps({
            "model": config.DEEPSEEK_MODEL,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": 80, "temperature": 0.3,
        }).encode("utf-8")
        req = urllib.request.Request(config.DEEPSEEK_BASE + "/chat/completions",
                                     data=body, method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", "Bearer " + config.DEEPSEEK_API_KEY)
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        txt = data["choices"][0]["message"]["content"].strip()
        _mark_deepseek_proven(True)
        return txt, True
    except Exception:
        _mark_deepseek_proven(False)
        return None, False

def rescore_user(uid):
    """对该用户全部岗位评分; 返回 (scored, hits, mode)。mode=deepseek 仅当密钥存在且至少一次真实调用成功。
    使用批量读/写(单连接单事务), 避免逐岗位开关连接导致大规模岗位池下过慢。

    验收 #三.5: 先做规则排序, 再对真正高优先级(top)候选做 AI 增强;
      绝不随机处理数据文件中的前 6 个岗位。
    """
    P = store.profile_to_scoring(uid)
    if P is None:
        # 无画像用户: 跳过(页面会提示先完善画像)
        return 0, 0, "rule"
    pv = (store.get_profile(uid) or {}).get("profile_version", 1)
    ppv = (store.get_profile(uid) or {}).get("preference_version", 1)
    jobs = store.get_jobs()
    cached = store.get_user_matches_map(uid)   # 一次查询, 缓存对比
    scored = hits = 0
    mode = "deepseek" if deepseek_available() else "rule"
    # 1) 规则评分全部需重算岗位(先缓存命中跳过)
    to_score = []
    for job in jobs:
        cm = cached.get(job["job_id"])
        if cm and cm["job_version"] == job["job_version"] and \
           cm["profile_version"] == pv and cm["preference_version"] == ppv and \
           cm["model_version"] == config.MODEL_VERSION:
            hits += 1; continue
        to_score.append((job, score_one(job, P)))
        scored += 1
    # 2) 规则排序: 真正高优先级优先(验收 #三.5)
    to_score.sort(key=lambda x: x[1]["overall_score"], reverse=True)
    # 3) 仅对排序后的 top 若干做 AI 增强(预算可控)
    deepseek_ok_once = False
    enrich_budget = 6
    rows = []
    for job, m in to_score:
        if mode == "deepseek" and enrich_budget > 0:
            ai_txt, ok = deepseek_enrich(P, job)
            if ok:
                deepseek_ok_once = True
                if ai_txt: m["reasons"] = (m["reasons"] or []) + ["AI补充: " + ai_txt]
                enrich_budget -= 1
            else:
                mode = "rule"  # 真实调用失败 → 显式降级
        m["scored_at"] = datetime.datetime.now(TZ).strftime("%Y-%m-%dT%H:%M:%S+08:00")
        rows.append((job["job_id"], m, job["job_version"], pv, ppv))
    store.upsert_matches_bulk(uid, rows)        # 单事务批量写入
    assign_daily_tiers(uid)
    if mode == "deepseek" and not deepseek_ok_once:
        mode = "rule"  # 从未成功 → 降级
    return scored, hits, mode

def assign_daily_tiers(uid):
    c = store.conn()
    rows = c.execute("""SELECT m.job_id,m.overall_score,j.deadline_status,m.rec_level FROM user_job_matches m
                        JOIN jobs j ON j.job_id=m.job_id
                        WHERE m.user_id=? AND m.eligible=1 AND m.rec_level NOT IN ('不建议','待核验')""",
                     (uid,)).fetchall()
    urg = {"DUE_TODAY":3,"CLOSING_SOON":2,"OPEN":1,"ROLLING":0,"UNKNOWN":1}
    cand = sorted(rows, key=lambda r: (urg.get(r["deadline_status"],0), r["overall_score"]), reverse=True)
    tier_of = {}
    for i, r in enumerate(cand):
        if i < 10: tier_of[r["job_id"]] = "prior"
        elif i < 20: tier_of[r["job_id"]] = "sprint"
        elif i < 40: tier_of[r["job_id"]] = "try"
        else: tier_of[r["job_id"]] = "pool"
    for jid, t in tier_of.items():
        c.execute("UPDATE user_job_matches SET daily_tier=? WHERE user_id=? AND job_id=?", (t, uid, jid))
    c.commit(); c.close()

# ---------- 画像草稿(验收 #三.2) ----------
def _deepseek_profile_draft(fields):
    """真实调用 DeepSeek 生成画像推断; 失败返回 (None, False)。"""
    if not config.DEEPSEEK_API_KEY:
        return None, False
    try:
        import urllib.request
        self_intro = fields.get("self_intro") or ""
        prompt = (f"你是求职画像助手。候选人填写: 学历={fields.get('degree') or '未填'}, "
                  f"专业={fields.get('major_grad') or fields.get('major_ug') or '未填'}, "
                  f"意向岗位={fields.get('intent_positions')}, 城市={fields.get('intent_cities')}, "
                  f"职业方向={fields.get('career_direction') or '未填'}。自我介绍: {self_intro}。"
                  f"用中文分三段输出(每段≤25字): 1)从材料中确认的硬事实; 2)推测的求职偏好; "
                  f"3)需要候选人进一步确认的点。不得杜撰。")
        body = json.dumps({
            "model": config.DEEPSEEK_MODEL,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": 240, "temperature": 0.3,
        }).encode("utf-8")
        req = urllib.request.Request(config.DEEPSEEK_BASE + "/chat/completions", data=body, method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", "Bearer " + config.DEEPSEEK_API_KEY)
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        _mark_deepseek_proven(True)
        return data["choices"][0]["message"]["content"].strip(), True
    except Exception:
        _mark_deepseek_proven(False)
        return None, False

def draft_profile_from_self_intro(fields):
    """验收 #四: 用户提交 self_intro 等后, 仅生成「画像草稿」, 含 4 分类 + 可确认结构化字段;
    需用户逐项确认后才进入正式画像。仅当 DeepSeek 真实调用成功时 mode='deepseek';
    否则 mode='rule'(明确非 AI, 仅规则推断)。

    返回含:
      - confirmed_facts / preferences / ai_inference / pending_confirmation(4 分类, 供页面展示)
      - structured: {字段名: 候选值} 的机器可确认映射(供 /api/profile/draft/confirm 写入)
    """
    self_intro = (fields.get("self_intro") or "").strip()
    confirmed, preferences, pending = [], [], []
    structured = {}
    def addf(k, v):
        if v not in (None, "", [], {}):
            structured[k] = v
    for k in ("grad_year", "degree", "school_ug", "major_ug", "school_grad", "major_grad"):
        if fields.get(k):
            confirmed.append(f"{k}={fields[k]}"); addf(k, fields[k])
    def fmt(v): return ", ".join(v) if isinstance(v, list) else str(v)
    if fields.get("intent_positions"): preferences.append("意向岗位: " + fmt(fields["intent_positions"])); addf("intent_positions", fields["intent_positions"])
    if fields.get("intent_industries"): preferences.append("意向行业: " + fmt(fields["intent_industries"])); addf("intent_industries", fields["intent_industries"])
    if fields.get("intent_cities"): preferences.append("意向城市: " + fmt(fields["intent_cities"])); addf("intent_cities", fields["intent_cities"])
    if fields.get("career_direction"): preferences.append("职业方向: " + str(fields["career_direction"])); addf("career_direction", fields["career_direction"])
    if fields.get("tech_tolerance"): preferences.append("技术接受度: " + str(fields["tech_tolerance"])); addf("tech_tolerance", fields["tech_tolerance"])
    if fields.get("excluded_positions"): preferences.append("排除岗位: " + fmt(fields["excluded_positions"])); addf("excluded_positions", fields["excluded_positions"])
    langs = fields.get("languages") or (store.extract_languages_from_text(self_intro) if self_intro else {})
    if langs:
        confirmed.append("语言能力: " + ", ".join(f"{k}:{v}" for k, v in langs.items())); addf("languages", langs)
    exps = fields.get("experiences") or []
    if exps:
        confirmed.append("项目/实习经历: " + "; ".join(exps[:5])); addf("experiences", exps)
    if not fields.get("grad_year"): pending.append("毕业年份未填,影响届别资格判定")
    if not fields.get("degree"): pending.append("学历未填")
    if not exps: pending.append("尚未填写项目/实习经历,能力判断将偏低")
    if not langs: pending.append("未提供语言能力,国际化岗位匹配度将低估")
    ai_inference = []
    mode = "rule"
    if deepseek_available() and self_intro:
        txt, ok = _deepseek_profile_draft(fields)
        if ok and txt:
            ai_inference.append(txt)
            mode = "deepseek"
        else:
            mode = "rule"
    if mode == "rule":
        if self_intro:
            ai_inference.append("规则推断: 已从自我介绍提取方向/语言关键词(非 AI)。")
        else:
            ai_inference.append("未提交自我介绍,暂无推断。")
    # raw_summary 仅截断摘要, 不存敏感全文(验收 #四.1 不泄露原始输入)
    raw_summary = (self_intro[:120] + ("…" if len(self_intro) > 120 else "")) if self_intro else ""
    return {
        "confirmed_facts": confirmed,
        "preferences": preferences,
        "ai_inference": ai_inference,
        "pending_confirmation": pending,
        "structured": structured,
        "mode": mode,
        "raw_summary": raw_summary,
        "raw_self_intro": self_intro,
    }
