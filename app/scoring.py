# -*- coding: utf-8 -*-
"""job-radar-beta v4 · 推荐评分引擎(纯 DB 画像驱动, 无 Python 固定 PROFILES)。

三独立判断: eligibility(资格,硬门槛) / capability_fit(能力) / preference_fit(偏好) → action_suggestion。
可选 DeepSeek 增强: 仅当 DEEPSEEK_API_KEY 存在且真实调用成功时, 模式为 'deepseek';
否则为 'rule' 降级, 且绝不把规则结果伪称为 AI 评分。
"""
import json, re, hashlib, datetime, os

import config, store, opening_normalization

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
        if y and gy is not None and gy >= y:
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


def _stable_keywords(values):
    """Order evidence keywords independently of hash seed and host locale."""
    return sorted(values, key=lambda value: str(value).encode("utf-8"))


def _career_hits(career, text, position=""):
    """画像短语与具体岗位双向包含，避免“海外AI产品经理”无法命中“AI产品经理”。"""
    pos = str(position or "").lower().strip()
    hits = []
    for keyword in _stable_keywords(career):
        word = str(keyword or "").lower().strip()
        if not word:
            continue
        if word in text or (len(pos) >= 2 and pos in word) or (len(word) >= 2 and word in pos):
            hits.append(keyword)
    return hits

def _career_text(job):
    """合集内岗位只用岗位名与结构化分类判断方向，避免父合集其它岗位串分。"""
    keys = ("position", "industry", "batch") if job.get("recommendation_target") == "opening" \
        else ("position", "industry", "batch", "company", "location", "requirements")
    return " ".join(str(job.get(key) or "") for key in keys).lower()

def _normalized_role(value):
    return re.sub(r"[\s·•（）()\-_/、,，;；|｜]+", "", str(value or "")).lower()


def _role_family(value):
    """Return the decision-relevant role family, preventing shared nouns from crossing jobs."""
    text = _normalized_role(value)
    families = (
        "产品经理", "产品工程师", "解决方案工程师", "解决方案顾问", "解决方案",
        "商业分析", "数据分析", "算法工程师", "开发工程师", "测试工程师",
        "销售", "市场", "运营", "设计师", "研究员", "顾问", "会计", "财务", "法务",
    )
    return next((family for family in families if _normalized_role(family) in text), "")

def _specific_role_title(job):
    """VIP 只能接收一个可行动的岗位标题，拒绝仍包含多个岗位边界的伪单岗。"""
    title = str(job.get("position") or "").strip()
    if not 2 <= len(title) <= 80:
        return False
    if store.classify_record_kind(title, job.get("company")) != "atomic":
        return False
    if title.count("岗") >= 3 or len(re.findall(r"[、,，;；\n|｜]", title)) >= 2:
        return False
    role_families = re.findall(
        r"产品经理|工程师|分析师|研究员|设计师|管培生|法务|财务|审计|行政|运营|市场|销售|顾问|专员|助理|教研|会计",
        title)
    if len(role_families) >= 2:
        return False
    return True

def _target_direction_match(job, profile):
    """岗位名必须直接命中意向岗位；行业、公司和经历不参与入选门槛。"""
    title = _normalized_role(job.get("position"))
    if not title:
        return None
    intents = [str(value).strip() for value in (profile.get("intent_positions") or []) if str(value).strip()]
    if not intents and profile.get("career_direction"):
        intents = [part.strip() for part in re.split(r"[/、,，;；|｜]+", str(profile["career_direction"]))
                   if len(_normalized_role(part)) >= 4]
    best = None
    for intent in intents:
        normalized = _normalized_role(intent)
        if len(normalized) < 2:
            continue
        if normalized in title or (len(title) >= 4 and title in normalized):
            candidate = (3, intent, 92)
        else:
            intent_family = _role_family(intent)
            title_family = _role_family(job.get("position"))
            if intent_family and title_family and intent_family != title_family:
                continue
            core = re.sub(r"(?:实习生|管培生|培训生|工程师|经理|分析师|顾问|专员|助理|岗位|职位)$", "", normalized)
            # “产品”之类的单一业务名词不足以证明岗位族一致。
            if len(core) < 3 or core in {"产品", "技术", "市场", "数据", "解决方案"} or core not in title:
                continue
            candidate = (2, intent, 80)
        if best is None or candidate[0] > best[0] or (candidate[0] == best[0] and len(intent) > len(best[1])):
            best = candidate
    return best


def _education_baseline(profile):
    """A school and major are enough to begin a low-confidence exploration."""
    school = profile.get("school_grad") or profile.get("school_ug")
    major = profile.get("major_grad") or profile.get("major_ug")
    return bool(str(school or "").strip() and str(major or "").strip())


def _recommendation_readiness(profile):
    """Keep recommendation eligibility separate from profile richness."""
    if not _education_baseline(profile):
        return "insufficient", 0
    has_study_identity = bool(profile.get("degree")) or profile.get("graduation_status") == "CURRENT_STUDENT"
    if not has_study_identity:
        return "exploring", 50
    if profile.get("graduation_cohort_year") or profile.get("grad_year") or _as_list(profile.get("intent_positions")):
        return "ready", 100
    return "improvable", 80


def _exploration_direction(job, profile):
    """Return a bounded evidence-backed direction; unrelated broad roles stay out."""
    major = profile.get("major_grad") or profile.get("major_ug") or "专业"
    evidence = "专业和项目" if _as_list(profile.get("experiences")) else "专业"
    profile_text = " ".join(_tokenize(
        profile.get("major_ug"), profile.get("major_grad"), profile.get("experiences"),
        profile.get("career_direction"), profile.get("self_intro"))).lower()
    technical = any(token in profile_text for token in (
        "计算机", "软件", "人工智能", "ai", "数据", "算法", "智能体", "信息技术", "工程"))
    project_evidence = bool(_as_list(profile.get("experiences")))
    people_and_tech = any(token in profile_text for token in (
        "人与技术", "产品", "解决方案", "顾问", "咨询", "跨部门", "业务"))
    international = profile.get("accept_travel") in (True, 1) or any(
        token in profile_text for token in ("海外", "国际", "出海", "global", "overseas"))
    agriculture = any(token in profile_text for token in (
        "农业", "农学", "种植", "水稻", "农机"))

    allowed = []
    if technical and agriculture:
        allowed.append("industry_intelligence")
    if technical:
        allowed.append("solution_consulting")
    if technical:
        allowed.append("technology_engineering")
    if technical or project_evidence:
        allowed.append("product_strategy")
    if international and (technical or people_and_tech):
        allowed.append("international_business")
    if technical:
        allowed.append("digital_consulting")
    allowed = list(dict.fromkeys(allowed))
    risk = profile.get("risk_appetite")
    direction_limit = {"保守": 3, "平衡": 5, "进取": 6}.get(risk, 5)
    allowed = allowed[:direction_limit]
    direction_key, _ = _career_direction(job, profile)
    title = str(job.get("position") or "")
    job_text = _career_text(job)
    special_title = bool(re.search(
        r"量化|quant|算法研究|研究算法|算法科学家|机器学习研究|财富顾问|理财经理|财富管理|销售|营销",
        title, re.I))
    if direction_key not in allowed:
        if special_title:
            return (1, f"{title}（专项证据核验，当前不进入优先方向）", 35)
        return None
    if direction_key == "technology_engineering" and not any(token in job_text for token in (
            "ai", "人工智能", "软件", "数据", "算法", "机器学习", "计算机", "信息技术",
            "智能", "python", "java", "前端", "后端", "系统", "平台", "云计算")):
        return (1, f"{title}（专项证据核验，当前不进入优先方向）", 35) if special_title else None
    if direction_key == "international_business" and not any(token in job_text for token in (
            "解决方案", "产品", "技术", "软件", "数据", "算法", "人工智能", "ai", "数字化",
            "项目管理", "业务分析", "咨询", "工程")):
        return (1, f"{title}（专项证据核验，当前不进入优先方向）", 35) if special_title else None
    if direction_key == "industry_intelligence" and not any(token in job_text for token in (
            "智能", "数字化", "信息技术", "软件", "数据", "算法", "人工智能", "ai", "自动化")):
        return None
    priority = allowed.index(direction_key)
    base_score = {"保守": 54, "平衡": 60, "进取": 66}.get(risk, 58)
    score = max(44, base_score - priority * 3)
    return (1, f"{job.get('position') or '候选岗位'}（根据{major}{evidence}临时排序，尚未写入画像）", score)


def _hard_excluded(job, profile):
    role_text = str(job.get("position") or "").lower()
    return [str(keyword) for keyword in (profile.get("excluded_positions") or [])
            if str(keyword).strip() and (str(keyword).lower() in role_text
                                        or role_text in str(keyword).lower())]


def _profile_evidence_text(profile, resume_text=""):
    values = [profile.get(key) for key in (
        "degree", "major_ug", "major_grad", "career_direction", "experiences", "self_intro")]
    return " ".join(_tokenize(*values, resume_text)).lower()


def _special_role_evidence(job, profile, resume_text="", confirmed_preferences=None):
    """Keep specialist and high-pressure people roles out of confident tiers without evidence."""
    title = str(job.get("position") or "").lower()
    evidence = _profile_evidence_text(profile, resume_text)
    confirmed_preferences = confirmed_preferences or {}
    if re.search(r"量化|quant", title, re.I):
        math = any(token in evidence for token in (
            "数学", "统计", "概率", "计量", "时间序列", "金融工程", "量化", "因子", "交易"))
        technical = any(token in evidence for token in (
            "python", "算法", "机器学习", "数据分析", "科研", "论文", "模型"))
        if not (math and technical):
            return "insufficient", "量化岗位缺少数学/统计/金融与技术的组合证据"
        return "supported", "已有量化所需的数学或统计与技术组合证据"
    if re.search(r"算法研究|研究算法|research scientist|算法科学家|机器学习研究", title, re.I):
        research = any(token in evidence for token in (
            "算法", "机器学习", "深度学习", "模型训练", "科研", "论文", "数学", "统计"))
        if not research:
            return "insufficient", "算法研究岗位缺少算法、数学或科研成果证据"
        return "supported", "已有算法、数学或科研证据支撑研究方向"
    if re.search(r"财富顾问|理财经理|财富管理|销售顾问|客户经理|销售|营销", title):
        communication = profile.get("communication_preference")
        sales_willing = profile.get("accept_sales") in (True, 1)
        pressure_known = "avoid_overtime" in confirmed_preferences
        pressure_ok = pressure_known and confirmed_preferences.get("avoid_overtime") is False
        if communication not in ("高频沟通", "适度沟通") or not sales_willing or not pressure_ok:
            missing = []
            if communication not in ("高频沟通", "适度沟通"):
                missing.append("沟通偏好")
            if not sales_willing:
                missing.append("销售意愿")
            if not pressure_known:
                missing.append("工作压力边界")
            elif not pressure_ok:
                missing.append("工作压力偏好不符")
            return "insufficient", "销售/财富岗位仍需确认" + "、".join(missing)
        return "supported", "沟通偏好、销售意愿和工作压力边界均支持该岗位"
    return "not_required", "岗位不需要额外的专项证据门槛"


def _personality_alignment(job, profile):
    title = str(job.get("position") or "").lower()
    communication = profile.get("communication_preference")
    work_style = profile.get("work_style_preference")
    people_role = bool(re.search(r"销售|顾问|咨询|售前|产品|项目经理|客户|运营|市场|商务|人力", title))
    focused_role = bool(re.search(r"研发|开发|研究|算法|数据|设计|测试", title))
    cross_role = bool(re.search(r"产品|项目|解决方案|售前|咨询|运营|商务|协调", title))
    delta = 0
    reasons = []
    if communication:
        if people_role and communication == "高频沟通":
            delta += 6; reasons.append("高频沟通偏好与对人协作强度契合")
        elif people_role and communication == "偏独立":
            delta -= 7; reasons.append("岗位沟通密度可能高于已确认偏好")
        elif focused_role and communication == "偏独立":
            delta += 4; reasons.append("岗位包含较多独立专注工作")
        elif focused_role and communication == "高频沟通":
            delta -= 2; reasons.append("岗位日常可能偏独立专注")
        else:
            reasons.append("沟通强度与已确认偏好基本相容")
    if work_style:
        if cross_role and work_style == "跨部门协调":
            delta += 6; reasons.append("跨部门推进方式与岗位协作场景契合")
        elif cross_role and work_style == "独立推进":
            delta -= 5; reasons.append("岗位需要的多方协调高于已确认偏好")
        elif focused_role and work_style == "独立推进":
            delta += 4; reasons.append("岗位允许以独立产出推进工作")
        elif work_style == "混合":
            delta += 2; reasons.append("混合工作方式可覆盖岗位协作与独立任务")
        elif people_role and work_style == "团队协作":
            delta += 3; reasons.append("团队协作偏好与岗位场景相容")
    return max(-10, min(10, delta)), reasons


def _value_alignment(job, profile):
    priorities = profile.get("value_priorities") or []
    if len(priorities) != 4:
        return 0, []
    text = " ".join(str(job.get(key) or "") for key in (
        "position", "industry", "company_nature", "location", "requirements", "salary_text")).lower()
    signals = {
        "收入": bool(job.get("salary_text") or re.search(r"量化|金融|销售|奖金|提成", text)),
        "成长": bool(re.search(r"ai|人工智能|算法|研发|产品|咨询|管培|培训|轮岗|创新", text)),
        "自由": bool(re.search(r"远程|remote|hybrid|弹性|海外|国际|出海", text)),
        "稳定": bool(re.search(r"央企|国企|事业单位|公务员|银行|集团总部|正式编制", text)),
    }
    rank_weights = (4, 3, 2, 1)
    weighted = sum(rank_weights[index] * (1 if signals[value] else -0.35)
                   for index, value in enumerate(priorities))
    delta = round(weighted / sum(rank_weights) * 7)
    strongest = [value for value in priorities if signals[value]][:2]
    reasons = (["岗位公开信息支持优先价值：" + "、".join(strongest)] if strongest else
               ["岗位公开信息暂不足以验证已确认的价值优先级"])
    return max(-5, min(7, delta)), reasons


def _career_direction(job, profile):
    """Classify a real job into a broad, explainable exploration direction."""
    text = " ".join(str(job.get(key) or "") for key in ("position", "industry", "requirements")).lower()
    profile_text = " ".join(str(profile.get(key) or "") for key in (
        "major_ug", "major_grad", "experiences", "career_direction")).lower()
    rules = (
        ("solution_consulting", "解决方案与技术顾问", ("解决方案", "售前", "技术顾问", "实施顾问")),
        ("international_business", "国际业务与海外解决方案", ("海外", "国际", "global", "overseas", "出海", "外贸")),
        ("digital_consulting", "数字化咨询", ("数字化", "咨询", "转型", "业务分析")),
        ("product_strategy", "产品与业务设计", ("产品经理", "产品工程师", "产品策划", "产品运营")),
        ("technology_engineering", "技术研发与工程", ("开发", "算法", "工程师", "数据工程", "人工智能", "ai")),
    )
    if any(token in text for token in ("农业", "农机", "种植", "畜牧", "农业科技")) and any(
            token in profile_text for token in ("人工智能", "ai", "数据", "算法", "智能")):
        return "industry_intelligence", "行业智能化交叉方向"
    for key, label, signals in rules:
        if any(signal in text for signal in signals):
            return key, label
    family = _role_family(job.get("position"))
    return (family or "role_exploration"), (family or str(job.get("position") or "职业探索"))


def _decision_dimensions(job, profile, match, direction_score, exploratory):
    """Scores use only confirmed facts; unknowns retain an explicit unknown state."""
    has_target = bool(_as_list(profile.get("intent_positions")) or profile.get("career_direction"))
    eligibility = match.get("eligibility")
    feasibility = 82 if eligibility == "eligible" else 55 if eligibility == "needs_verification" else 35
    feasibility_notes = [str(match.get("eligibility_basis") or "资格条件待核对")]
    risk = profile.get("risk_appetite")
    if exploratory and risk == "保守":
        feasibility -= 8; feasibility_notes.append("保守风险偏好会收窄探索范围")
    elif exploratory and risk == "进取":
        feasibility += 5; feasibility_notes.append("进取风险偏好允许在证据充分时扩大尝试范围")
    elif exploratory and risk == "平衡":
        feasibility_notes.append("平衡风险偏好保留有限的相邻方向探索")
    elif exploratory:
        feasibility_notes.append("风险偏好尚未确认，本轮不扩大探索范围")
    job_text = " ".join(str(job.get(key) or "") for key in ("position", "requirements", "location")).lower()
    languages = profile.get("languages") or {}
    if isinstance(languages, dict):
        english = str(languages.get("英语") or languages.get("English") or "")
    elif isinstance(languages, (list, tuple, set)):
        english = " ".join(str(value) for value in languages
                           if re.search(r"英语|english", str(value), re.I))
    else:
        english = str(languages)
    if re.search(r"海外|国际|global|english|英语", job_text, re.I) and re.search(r"弱|一般|基础", english):
        feasibility -= 10; feasibility_notes.append("英语当前较弱，作为现实提升项而非淘汰条件")
    info_score = 90 if (job.get("requirements") or "").strip() else 45
    if not (profile.get("graduation_cohort_year") or profile.get("grad_year")):
        info_score = min(info_score, 60)
    if match.get("evidence_gate") == "insufficient":
        info_score = min(info_score, 55)
    return {
        "careerSuitability": {"score": int(match.get("career_score") or direction_score),
                              "label": "探索推断" if exploratory else "方向契合",
                              "explanation": "已结合职业方向、沟通偏好与工作方式偏好"},
        "userIntent": {"score": 50 if not has_target else round(
                           direction_score * .6 + int(match.get("pref_score") or 0) * .4),
                       "label": "尚未确认" if not has_target else "已纳入排序",
                       "explanation": "只使用已确认的目标、价值排序和边界偏好"},
        "feasibility": {"score": max(0, min(100, feasibility)),
                        "label": "资格待核验" if eligibility == "needs_verification" else "现实条件可评估",
                        "explanation": "；".join(feasibility_notes)},
        "jobMatch": {"score": int(match.get("overall_score") or 0), "label": "具体岗位匹配",
                     "explanation": "综合方向、能力证据、偏好与岗位公开要求"},
        "confidence": {"score": info_score,
                       "label": "信息不足" if info_score < 70 else "信息可用于初步判断",
                       "explanation": "岗位要求与用户证据的完整度决定该维度，不代表录取概率"},
    }


def build_career_exploration(profile, recommendation_items):
    """Return ephemeral career directions and samples; never writes inferred values."""
    grouped = {}
    for item in recommendation_items or []:
        match, job = item.get("match") or {}, item.get("job") or {}
        if match.get("evidence_gate") == "insufficient":
            continue
        key = match.get("career_direction_key") or "role_exploration"
        group = grouped.setdefault(key, {"label": match.get("career_direction") or "职业探索", "items": []})
        group["items"].append(item)
    directions = []
    ordered_groups = sorted(grouped.values(), key=lambda group: (
        int((group["items"][0].get("match") or {}).get("overall_score") or 0),
        len(group["items"])), reverse=True)
    for priority, group in enumerate(ordered_groups[:6], 1):
        items = group["items"]
        top = items[0]
        match = top.get("match") or {}
        reasons = [reason for reason in (match.get("reasons") or []) if "探索候选" not in str(reason)]
        gaps = list(match.get("gaps") or [])
        skills = [entry.get("name") for entry in (match.get("knowledge_plan") or [])
                  if entry.get("status") == "gap" and entry.get("name")]
        directions.append({
            "priority": priority,
            "name": group["label"],
            "suitability": reasons[:2] or ["教育背景和已确认经历可用于初步排序"],
            "risks": gaps[:2] or ["尚需结合具体岗位要求核验"],
            "difficulty": "较高" if int((match.get("decision_dimensions") or {}).get("feasibility", {}).get("score") or 0) < 55 else "中等",
            "skillsToImprove": skills[:3] or ["补充与具体岗位相关的项目或技能证据"],
            "samples": [{"jobId": item["job"].get("job_id"), "company": item["job"].get("company"),
                         "position": item["job"].get("position")} for item in items[:2]],
        })
    return directions


def _diversify_ranked(items):
    """Interleave direction groups while preserving score order within each group."""
    qualified = [item for item in items if item["match"].get("evidence_gate") != "insufficient"]
    insufficient = [item for item in items if item["match"].get("evidence_gate") == "insufficient"]
    groups = {}
    for item in qualified:
        groups.setdefault(item["match"].get("career_direction_key") or "role_exploration", []).append(item)
    result = []
    while groups:
        keys = sorted(groups, key=lambda key: int(groups[key][0]["match"].get("overall_score") or 0), reverse=True)
        for key in keys:
            result.append(groups[key].pop(0))
            if not groups[key]:
                del groups[key]
    return result + insufficient

def judge_eligibility(job, P):
    st = job.get("deadline_status")
    if st in ("EXPIRED","OFFICIAL_CLOSED","INVALID"):
        return "ineligible", f"岗位已截止/关闭({st})"
    text = " ".join([str(job.get(k) or "") for k in ("position","industry","batch","company","location","requirements")]).lower()
    years = extract_years(job.get("jiebie_years") or "")
    gy = P.get("graduation_cohort_year") or P.get("grad_year")
    if years:
        if gy in years:
            return "eligible", f"届别命中: 你{gy}届在岗位面向{years}中"
        ev = jiebie_evidence(job.get("jiebie_years"), gy)
        if ev:
            return "eligible", "证据放行: " + ev
        if gy is None:
            return "needs_verification", "画像未填写毕业日期，暂无法判断届别"
        return "ineligible", f"届别不符: 面向{years}届, 你{gy}届(无放行证据)"
    ev = jiebie_evidence(job.get("jiebie_years"), gy)
    if ev:
        return "eligible", "证据放行: " + ev
    if gy is None:
        return "needs_verification", "画像未填写毕业日期，暂无法判断届别"
    return "needs_verification", f"届别未标注: 无明确证据表明覆盖你{gy}届"

def judge_capability(job, P):
    req = (job.get("requirements") or "").lower()
    text = _career_text(job)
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
    c_hits = _career_hits(career, text, job.get("position"))
    if c_hits:
        inferred.append("方向契合:" + "、".join(c_hits[:3])); score += 12
    b_hits = [
        w for w in _stable_keywords(bg)
        if w and (w.lower() in req or w.lower() in text)
    ]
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
    text = _career_text(job)
    role_text = str(job.get("position") or "").lower() if job.get("recommendation_target") == "opening" else text
    w = dict(DEFAULT_WEIGHTS); w.update(P.get("weights") or {})
    career, bg = profile_keywords(P)
    career_w = w.get("career_weight", 1.0)
    overseas_w = w.get("overseas_weight", 1.0)
    tech_tol = w.get("tech_tolerance") or P.get("tech_tolerance")
    score = 60; best, conflict = [], []
    c_hits = _career_hits(career, text, job.get("position"))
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
    tech_hit = sum(1 for t in tech_signals if t in role_text)
    if tech_hit:
        if tech_tol == "low":
            score -= 18; conflict.append("岗位偏纯技术开发,与你的技术接受度(低)冲突")
        elif tech_tol == "mid":
            score -= 6
    for kw, acc_key, wt_key, label in [("销售","accept_sales","sales_weight","销售"),
                                        ("驻场","accept_onsite","onsite_weight","驻场"),
                                        ("倒班","accept_shift","shift_weight","倒班")]:
        wt = w.get(wt_key, 1.0)
        # Missing preferences are unknown. Only an explicit false value affects sorting.
        if kw in role_text and P.get(acc_key) is False:
            score -= int(12 * wt); conflict.append(f"含{label}属性,与你的偏好不符")
    excluded_hits = _hard_excluded(job, P)
    if excluded_hits:
        score -= 45
        conflict.append("命中排除岗位:" + "、".join(excluded_hits[:3]))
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
    text = _career_text(job)
    career, bg = profile_keywords(P)
    cscore = 50; hit_c = _career_hits(career, text, job.get("position"))
    for kw in hit_c: cscore += 12
    for kw in bg:
        if kw and kw.lower() in text: cscore += 14
    cscore = max(0, min(100, cscore))
    if hit_c: reasons.append("方向契合关键词: " + "、".join(hit_c[:4]))
    else: gaps.append("岗位方向与你的意向关键词无明显重合")
    overall = int(0.4*cscore + 0.3*bg_score_floor(bg, job) + 0.3*pref_score)
    action = derive_action(eligibility, cap_fit, pref_fit)
    excluded_hits = _hard_excluded(job, P)
    if excluded_hits:
        overall = min(overall, 25)
        action = "不建议"
        gaps.append("命中画像排除岗位: " + "、".join(excluded_hits[:3]))
    if cap_fit == "gap": gaps.append("建议补充与目标方向直接相关的项目/实习经历")
    return dict(eligibility=eligibility, eligibility_basis=elig_basis,
                eligible=1 if eligibility == "eligible" else 0,
                overall_score=overall, career_score=cscore,
                bg_score=bg_score_floor(bg, job), pref_score=pref_score,
                capability_fit=cap_fit, capability_evidence=cap_ev,
                preference_fit=pref_fit, preference_evidence=pref_ev,
                action_suggestion=action, rec_level=action, hard_excluded=bool(excluded_hits),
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


def _as_list(value):
    if isinstance(value, (list, tuple)):
        return [str(item).strip() for item in value if str(item).strip()]
    if value:
        return [str(value).strip()]
    return []


def _profile_section_score(checks):
    """Return a weighted 0-100 score without treating a long biography as completeness."""
    total = sum(weight for _, weight in checks) or 1
    achieved = sum(weight for passed, weight in checks if passed)
    return round(achieved / total * 100)


def build_profile_insights(profile, recommendation_items=None, vip_unlocked=True):
    """Turn the current user's confirmed fields into an explainable decision profile.

    This is deliberately deterministic. It never labels rule-derived observations as
    model inference, and it only uses data already isolated to the current account.
    """
    P = profile or {}
    positions = _as_list(P.get("intent_positions"))
    industries = _as_list(P.get("intent_industries"))
    cities = _as_list(P.get("intent_cities"))
    experiences = _as_list(P.get("experiences"))
    languages = P.get("languages") if isinstance(P.get("languages"), dict) else {}
    exclusions = _as_list(P.get("excluded_positions"))
    school = P.get("school_grad") or P.get("school_ug") or ""
    major = P.get("major_grad") or P.get("major_ug") or ""
    has_quantified_evidence = any(re.search(r"\d|%|提升|增长|降低|上线|落地|负责|主导", item) for item in experiences)

    sections = {
        "identity": _profile_section_score([
            (bool(P.get("grad_year")), 30), (bool(P.get("degree")), 20),
            (bool(school), 25), (bool(major), 25),
        ]),
        "target": _profile_section_score([
            (bool(positions), 35), (bool(P.get("career_direction")), 25),
            (bool(industries), 20), (bool(cities), 20),
        ]),
        "evidence": _profile_section_score([
            (bool(experiences), 40), (has_quantified_evidence, 20),
            (bool(languages), 20), (len(str(P.get("self_intro") or "").strip()) >= 30, 20),
        ]),
        "boundaries": _profile_section_score([
            (bool(P.get("tech_tolerance")), 30), (bool(exclusions), 30),
            (P.get("accept_onsite") is not None, 20),
            (P.get("accept_travel") is not None and P.get("accept_sales") is not None, 20),
        ]),
    }
    overall = round(sections["identity"] * .2 + sections["target"] * .35
                    + sections["evidence"] * .3 + sections["boundaries"] * .15)
    readiness, recommendation_readiness = _recommendation_readiness(P)

    identity_bits = []
    if P.get("grad_year"): identity_bits.append(f"{P['grad_year']}届")
    if P.get("degree"): identity_bits.append(str(P["degree"]))
    if major: identity_bits.append(str(major))
    target_bits = positions[:2] or ([str(P.get("career_direction"))] if P.get("career_direction") else [])
    headline = " · ".join(identity_bits + ([" / ".join(target_bits)] if target_bits else [])) or "画像信息待完善"
    target_summary = " · ".join(filter(None, [" / ".join(positions[:3]), " / ".join(industries[:2]), " / ".join(cities[:3])])) or "尚未形成清晰求职目标"

    strengths = []
    if positions:
        strengths.append({"title":"目标岗位清晰", "evidence":f"已确认 {len(positions)} 个目标岗位：{'、'.join(positions[:3])}"})
    if school or major:
        strengths.append({"title":"教育背景可用于资格判断", "evidence":" · ".join(filter(None, [str(school), str(major), str(P.get('degree') or '')]))})
    if experiences:
        suffix = "，包含可验证成果表达" if has_quantified_evidence else "，但量化成果仍可加强"
        strengths.append({"title":"已有经历证据", "evidence":f"{len(experiences)} 条项目或实习经历{suffix}"})
    if languages:
        strengths.append({"title":"语言能力已结构化", "evidence":"、".join(f"{name} {value}" for name, value in list(languages.items())[:3])})
    if not strengths:
        strengths.append({"title":"等待建立画像基线", "evidence":"先补充目标岗位、届别和一段真实经历"})

    blind_spots = []
    def gap(field, title, impact, priority="medium"):
        blind_spots.append({"field":field, "title":title, "impact":impact, "priority":priority})
    if not P.get("grad_year"): gap("grad_year", "确认毕业届别", "否则无法可靠判断岗位招聘对象", "high")
    if not positions: gap("intent_positions", "明确 1–3 个目标岗位", "系统会先按专业和项目做探索排序；确认后可提升精度", "medium")
    elif len(positions) > 4: gap("intent_positions", "收敛目标岗位", "目标超过 4 个会稀释推荐排序", "medium")
    if not experiences: gap("experiences", "补充项目或实习证据", "缺少能力证据时只能做初步匹配", "high")
    elif not has_quantified_evidence: gap("experiences", "补充成果与个人贡献", "写清结果、指标和你负责的部分，可提升能力判断置信度")
    international_target = any(re.search(r"海外|国际|global|出海", item, re.I) for item in positions + [str(P.get("career_direction") or "")])
    if international_target and not languages: gap("languages", "补充语言证明", "国际化岗位需要语言证据支撑", "high")
    if not cities: gap("intent_cities", "设置地点边界", "避免把不接受的城市排到前面")
    if not exclusions: gap("excluded_positions", "写明明确排除项", "系统才能主动拦截看似相关但不适合的岗位")
    if len(str(P.get("self_intro") or "").strip()) < 30: gap("self_intro", "补充一段决策摘要", "用于串联教育、经历和长期方向")

    recommendation_items = recommendation_items or []
    priority_count = sum(1 for item in recommendation_items if (item.get("match") or {}).get("rec_level") == "优先投递")
    worth_count = sum(1 for item in recommendation_items if (item.get("match") or {}).get("rec_level") == "值得尝试")
    top = recommendation_items[0] if recommendation_items else None
    recommendation_preview = {
        "shortlistCount": len(recommendation_items) if vip_unlocked else 0,
        "priorityCount": priority_count if vip_unlocked else 0,
        "worthCount": worth_count if vip_unlocked else 0,
        "topScore": int((top.get("match") or {}).get("overall_score") or 0) if top and vip_unlocked else None,
        "topJob": ({"jobId":top["job"].get("job_id"), "company":top["job"].get("company"),
                    "position":top["job"].get("position")} if top and vip_unlocked else None),
        "locked": not vip_unlocked,
    }
    return {
        "analysisMode":"explainable_profile_rules",
        "headline":headline,
        "targetSummary":target_summary,
        "completion":overall,
        "readiness":readiness,
        "recommendationReadiness":recommendation_readiness,
        "sections":sections,
        "strengths":strengths[:4],
        "blindSpots":blind_spots[:6],
        "recommendationPreview":recommendation_preview,
        "basis":{
            "headline":headline, "targetPositions":positions[:4], "targetCities":cities[:4],
            "evidenceCount":len(experiences), "completion":overall, "readiness":readiness,
            "recommendationReadiness":recommendation_readiness,
            "profileVersion":P.get("profile_version"),
        },
    }


def _vip_next_actions(job, profile, match, intent):
    actions = []
    if match.get("eligibility") == "needs_verification":
        actions.append("先核对届别、学历和招聘对象是否覆盖你")
    cap_score = int((match.get("capability_evidence") or {}).get("capability_score") or 0)
    if (match.get("capability_evidence") or {}).get("preliminary_only"):
        actions.append("打开官网核对完整职责与任职要求，再决定是否投递")
    if cap_score < 75:
        actions.append(f"在简历前三条经历中补强与“{intent}”直接相关的成果证据")
    conflicts = (match.get("preference_evidence") or {}).get("conflict") or []
    if conflicts:
        actions.append("投递前确认偏好冲突：" + str(conflicts[0]))
    try:
        days_left = int(job.get("days_left"))
    except (TypeError, ValueError):
        days_left = None
    if days_left is not None and days_left <= 7:
        actions.insert(0, f"岗位仅剩 {max(days_left, 0)} 天，优先在 24 小时内完成定制投递")
    elif match.get("rec_level") == "优先投递":
        actions.append("按岗位关键词定制简历标题与项目顺序后优先投递")
    return list(dict.fromkeys(actions))[:3] or ["阅读完整 JD 后，决定是否加入想投清单"]


def _vip_job_playbook(job, profile, match, intent):
    """Build a grounded decision playbook without inventing experience.

    The percentage is an explainable fit estimate, never an offer/interview
    probability.  All recommendations are derived from the collected job text,
    confirmed profile facts and the user's own primary resume.
    """
    overall = max(0, min(100, int(match.get("overall_score") or 0)))
    preliminary = bool((match.get("capability_evidence") or {}).get("preliminary_only"))
    radius = 18 if preliminary else 10
    fit_estimate = {
        "point": overall,
        "low": max(0, overall - radius),
        "high": min(100, overall + radius),
        "label": "优先投入" if overall >= 78 else ("值得准备" if overall >= 64 else "谨慎评估"),
        "confidence": "low" if preliminary else "medium",
        "disclaimer": "这是岗位适配估计，不是简历通过、面试或录用概率。",
    }

    has_requirements = len(str(job.get("requirements") or "").strip()) >= 80
    evidence_count = len(profile.get("experiences") or [])
    capability = int((match.get("capability_evidence") or {}).get("capability_score") or 0)
    if not has_requirements or evidence_count == 0:
        screening_estimate = interview_estimate = {
            "available": False, "message": "信息不足，暂无法可靠估计。",
            "confidence": "low", "keyEvidence": [],
            "uncertainties": (["岗位要求不完整"] if not has_requirements else [])
            + (["画像缺少经历证据"] if evidence_count == 0 else []),
        }
    else:
        screening_point = round(overall * .65 + capability * .35)
        interview_point = round(capability * .60 + int(match.get("pref_score") or 0) * .20
                                + int(match.get("career_score") or 0) * .20)
        def interval(point, label):
            return {"available": True, "low": max(5, point - 10),
                    "high": min(95, point + 10), "confidence": "medium",
                    "label": label,
                    "keyEvidence": (match.get("reasons") or [])[:3],
                    "uncertainties": (match.get("gaps") or [])[:3],
                    "disclaimer": "基于已确认画像与岗位公开要求的校准区间，不代表企业实际通过率。"}
        screening_estimate = interval(screening_point, "简历初筛匹配概率区间")
        interview_estimate = interval(interview_point, "进入面试后的竞争力区间")

    text = " ".join(str(job.get(key) or "") for key in
                    ("position", "requirements", "industry", "education_text", "experience_text")).lower()
    role = _role_family(job.get("position")) or str(job.get("position") or intent or "目标岗位")
    if any(token in text for token in ("产品经理", "product manager", "用户研究", "需求分析", "prd")):
        track = "产品与业务判断"
        persona_signals = ["能把用户问题转成可执行需求", "能用数据或访谈证据说明取舍", "能推动跨团队交付"]
        project = {
            "title": "独立完成一个真实场景的产品闭环",
            "goal": "选择一个你真实接触的问题，完成调研、需求、原型与指标设计。",
            "deliverables": ["5–8 份真实访谈记录", "一页问题定义与优先级", "可操作原型或 PRD", "指标与复盘说明"],
        }
    elif any(token in text for token in ("工程师", "developer", "software", "算法", "machine learning", "数据")):
        track = "技术交付与工程证据"
        persona_signals = ["能独立拆解并实现核心功能", "能解释技术选择、测试与性能取舍", "有可运行、可复现的交付证据"]
        project = {
            "title": "完成一个可部署、可复现的岗位相关项目",
            "goal": "围绕岗位公开技能构建最小可用产品，保留设计、代码、测试和复盘证据。",
            "deliverables": ["原创 README 与架构说明", "可运行演示", "核心测试或评测结果", "你本人完成内容和改进记录"],
        }
    elif any(token in text for token in ("销售", "解决方案", "consult", "顾问", "客户", "business development")):
        track = "客户问题与方案转化"
        persona_signals = ["能识别客户问题和决策链", "能把产品能力转成业务价值", "能用案例、数字和沟通记录证明推进能力"]
        project = {
            "title": "完成一个行业客户解决方案案例",
            "goal": "选择真实行业问题，形成客户画像、需求诊断、方案和价值测算。",
            "deliverables": ["客户与场景假设", "需求访谈提纲", "方案演示稿", "ROI 或效果测算"],
        }
    else:
        track = "岗位成果与可迁移能力"
        persona_signals = ["能快速理解岗位目标", "能用真实经历证明负责范围", "能给出清晰、可核实的结果"]
        project = {
            "title": f"完成一个与“{role}”直接相关的独立案例",
            "goal": "用公开问题或自建数据完成一项可核验成果，并写清你的判断、动作与结果。",
            "deliverables": ["问题定义", "过程材料", "最终成果", "复盘与下一步优化"],
        }

    requirement_text = " ".join(str(job.get(key) or "") for key in ("position", "requirements"))
    required = store.resume_required_skills(requirement_text)
    resume_evidence = match.get("resume_evidence") or {}
    covered = set(resume_evidence.get("covered") or [])
    missing = set(resume_evidence.get("missing") or [])
    knowledge_plan = []
    for skill in required[:10]:
        if skill in covered:
            status, action = "covered", "保留最强成果证据，并量化使用场景与结果"
        elif skill in missing:
            status, action = "gap", "先学习并完成可验证练习，未掌握前不要写入简历"
        else:
            status, action = "verify", "结合完整官网要求与本人经历进一步核对"
        knowledge_plan.append({"name": skill, "status": status, "action": action})
    if not knowledge_plan:
        knowledge_plan.append({
            "name": "岗位要求待补全",
            "status": "verify",
            "action": "官网要求不足，暂不虚构知识清单；先打开官方职位页核对。",
        })

    experiences = [str(item).strip() for item in (profile.get("experiences") or []) if str(item).strip()]
    experience_plan = []
    if experiences:
        experience_plan.append(f"从现有 {len(experiences)} 条经历中，只保留与“{intent}”最相关的 2–3 条放在首屏。")
    else:
        experience_plan.append("画像尚无可用经历证据，先补录真实实习、课程、研究或社团项目。")
    if missing:
        experience_plan.append("针对缺口完成练习或独立项目，再以过程材料和结果证明，而不是只补关键词。")
    experience_plan.append("每条经历写清场景、个人动作、协作范围、量化结果和可核验材料。")

    resume_focus = [
        f"简历标题和摘要直接对齐“{job.get('position') or intent}”，但不改变真实身份与经历。",
        "将最相关经历前置，用岗位原文关键词描述真实做过的动作。",
        "删除与本岗位无关的长段落，把空间留给成果、范围和数字证据。",
    ]
    project["integrityRule"] = "可以学习和复现开源项目，但必须注明来源、独立完成改造并说明本人贡献；不得把他人项目冒充为本人原创。"
    return {
        "fit_estimate": fit_estimate,
        "screening_estimate": screening_estimate,
        "interview_competitiveness": interview_estimate,
        "hiring_persona": {
            "headline": f"该岗位更看重：{track}",
            "signals": persona_signals,
            "basis": "岗位公开要求 + 当前账号已确认画像；缺失要求不会被补写。",
        },
        "knowledge_plan": knowledge_plan,
        "experience_plan": experience_plan,
        "practice_project": project,
        "resume_focus": resume_focus,
    }

def _primary_resume_evidence(job, resume_text):
    """用主简历中的明确词面证据校准能力分；不把缺词解释为“不会”。"""
    if not resume_text:
        return None
    requirement = " ".join(str(job.get(key) or "") for key in ("position", "requirements"))
    required = store.resume_required_skills(requirement)
    if not required:
        return {"score": None, "covered": [], "missing": [], "label": "岗位要求不足，主简历仅作辅助证据"}
    covered = [skill for skill in required if store.resume_has_skill(skill, resume_text)]
    missing = [skill for skill in required if not store.resume_has_skill(skill, resume_text)]
    score = round(100 * len(covered) / len(required))
    return {"score": score, "covered": covered[:8], "missing": missing[:8],
            "label": f"主简历覆盖 {len(covered)} / {len(required)} 个岗位明确技能"}


def score_vip_target(job, profile, resume_text="", recommendation_mode="HYBRID",
                     confirmed_preferences=None):
    """对单个 VIP 岗位目标应用与列表完全一致的岗位边界和画像方向规则。"""
    if not profile or not _education_baseline(profile) or not _specific_role_title(job):
        return None
    recommendation_mode = recommendation_mode if recommendation_mode in (
        "AI_DISCOVERY", "HYBRID", "USER_INTENT") else "HYBRID"
    ranking_profile = dict(profile)
    if recommendation_mode == "AI_DISCOVERY":
        # Discovery deliberately does not treat a previously typed target as a gate.
        ranking_profile["intent_positions"] = []
        ranking_profile["career_direction"] = ""
    direction_match = _target_direction_match(job, ranking_profile)
    exploratory = not direction_match
    direction_match = direction_match or _exploration_direction(job, profile)
    if direction_match is None:
        return None
    match = score_one(job, ranking_profile)
    precision, intent, direction_score = direction_match
    match["career_score"] = max(int(match.get("career_score") or 0), direction_score)
    match["overall_score"] = round(int(match.get("overall_score") or 0) * 0.55 + direction_score * 0.45)
    personality_delta, personality_reasons = _personality_alignment(job, profile)
    value_delta, value_reasons = _value_alignment(job, profile)
    match["career_score"] = max(0, min(100, match["career_score"] + personality_delta))
    match["pref_score"] = max(0, min(100, int(match.get("pref_score") or 0)
                                      + personality_delta + value_delta))
    match["overall_score"] = max(0, min(100, match["overall_score"]
                                         + round(personality_delta * .45 + value_delta * .65)))
    match.setdefault("preference_evidence", {}).setdefault("best", [])
    match["preference_evidence"]["best"] += personality_reasons + value_reasons
    match["preference_evidence"]["preference_score"] = match["pref_score"]
    direction_reason = f"探索候选：{intent}" if exploratory else f"目标岗位命中：{intent}"
    match["reasons"] = [direction_reason] + [reason for reason in (match.get("reasons") or [])
                                                if not str(reason).startswith("方向契合关键词")]
    match["direction_precision"] = "exploratory" if exploratory else ("exact" if precision == 3 else "role_family")
    match["exploration_candidate"] = exploratory
    match["recommendation_mode"] = recommendation_mode
    direction_key, direction_label = _career_direction(job, profile)
    match["career_direction_key"] = direction_key
    match["career_direction"] = direction_label
    if exploratory:
        match["temporary_direction"] = str(job.get("position") or "")
        match.setdefault("gaps", []).append("目标岗位尚未确认，本岗位仅作探索性排序")
        match["confidence_reasons"] = ["目标岗位未确认，当前为低置信度探索推荐；候选方向未写入画像"]
    if _recommendation_readiness(profile)[1] < 80:
        match["rec_level"] = "信息不足但可能适合"
        match["action_suggestion"] = "信息不足但可能适合"
        match.setdefault("gaps", []).append("教育资料缺少学历或在读状态，建议补充以提高推荐精度")
    if job.get("recommendation_target") == "opening" and job.get("opening_quality") != "verified":
        match["overall_score"] = max(0, int(match.get("overall_score") or 0) - 3)
    capability_score = int((match.get("capability_evidence") or {}).get("capability_score") or 0)
    resume_evidence = _primary_resume_evidence(job, resume_text)
    if resume_evidence and resume_evidence.get("score") is not None:
        capability_score = round(capability_score * .70 + int(resume_evidence["score"]) * .30)
        match["overall_score"] = round(int(match.get("overall_score") or 0) * .85 + int(resume_evidence["score"]) * .15)
        match["capability_evidence"]["capability_score"] = capability_score
        if resume_evidence["covered"]:
            match["reasons"].append("主简历已有证据：" + "、".join(resume_evidence["covered"][:4]))
        if resume_evidence["missing"]:
            match["gaps"].append("主简历待核对：" + "、".join(resume_evidence["missing"][:4]))
    match["resume_evidence"] = resume_evidence
    evidence_gate, evidence_reason = _special_role_evidence(
        job, profile, resume_text, confirmed_preferences)
    match["evidence_gate"] = evidence_gate
    match["evidence_gate_reason"] = evidence_reason
    if evidence_gate == "insufficient":
        match["overall_score"] = min(int(match.get("overall_score") or 0), 59)
        match["career_score"] = min(int(match.get("career_score") or 0), 62)
        match["rec_level"] = "信息不足但可能适合"
        match["action_suggestion"] = "信息不足但可能适合"
        match.setdefault("gaps", []).append(evidence_reason)
    elif evidence_gate == "supported":
        match.setdefault("reasons", []).append(evidence_reason)
    preference_score = int(match.get("pref_score") or 0)
    match["fit_dimensions"] = {
        "direction":{"score":direction_score, "label":"探索候选" if exploratory else ("精准命中" if precision == 3 else "同岗位族")},
        "capability":{"score":capability_score, "label":"证据较强" if capability_score >= 75 else "仍需补证"},
        "preference":{"score":preference_score, "label":"契合" if preference_score >= 70 else "存在边界"},
    }
    match["decision_dimensions"] = _decision_dimensions(
        job, profile, match, direction_score, exploratory)
    confidence_note = "岗位信息完整，可进行较细判断" if not (match.get("capability_evidence") or {}).get("preliminary_only") \
        else "岗位职责不完整，当前结论仅用于初筛"
    match.setdefault("confidence_reasons", [])
    match["confidence_reasons"] += [confidence_note, f"使用当前账号已确认的 {len(profile.get('experiences') or [])} 条经历证据"]
    if resume_evidence:
        match["confidence_reasons"].append(resume_evidence["label"])
    match["decision_summary"] = (f"{match.get('rec_level', '待核验')}：岗位方向{match['fit_dimensions']['direction']['label']}，"
                                 f"能力{match['fit_dimensions']['capability']['label']}，"
                                 f"偏好{match['fit_dimensions']['preference']['label']}。")
    if exploratory:
        risk_scope = {"保守": "谨慎探索", "平衡": "有限扩展", "进取": "证据充分时扩展"}.get(
            profile.get("risk_appetite"), "风险偏好待确认，不扩大范围")
        match["exploration_scope"] = risk_scope
        match["decision_summary"] += " 探索边界：" + risk_scope + "。"
    match["next_actions"] = _vip_next_actions(job, ranking_profile, match, intent)
    match.update(_vip_job_playbook(job, ranking_profile, match, intent))
    match["analysis_mode"] = "explainable_profile_rules"
    return match


def _obsolete_overfetch_vip_recommendations(uid, filters=None, page=1, page_size=20):
    """Return a bounded recommendation page.

    Match scores are persisted by the profile worker.  The web request uses
    those scores as the database ordering key and only enriches the requested
    window.  The previous implementation fetched every eligible match and
    rebuilt a Python object graph before slicing the page, which made a normal
    refresh proportional to the user's entire match table.
    """
    filters = filters or {}
    page = max(1, int(page or 1))
    page_size = max(1, min(int(page_size or 20), 40))
    profile = store.profile_to_scoring(uid)
    if profile is None:
        return [], 0, page, page_size
    primary_resume_text = store.get_primary_resume_text(uid)
    learning_enabled = store.recommendation_learning_enabled(uid)
    preference_state = store.get_recommendation_preferences(uid).get("structured") or {}
    recommendation_mode = preference_state.get("recommendation_mode")
    if recommendation_mode not in ("AI_DISCOVERY", "HYBRID", "USER_INTENT"):
        recommendation_mode = "AI_DISCOVERY"
    suppressed_job_ids = store.feedback_job_ids(uid) if learning_enabled else set()
    reputations = store.verified_company_reputations()
    visible_roots = (store.public_opportunity_root_ids(hybrid=True)
                     if config.ENABLE_HYBRID_JOB_READ else None)
    c = store.conn()
    open_states = "('OPEN','CLOSING_SOON','DUE_TODAY','ROLLING','UNKNOWN')"
    # Keep the SQL payload deliberately narrow.  Long descriptions and
    # enrichment JSON are only read for the bounded page window.
    job_fields = """j.job_id,j.company,j.position,j.location,j.industry,j.batch,
        j.jiebie_years,j.requirements,j.apply_url,j.deadline_status,j.days_left,
        j.deadline_at,j.first_seen_at,j.job_version,j.record_kind,j.recruit_status,
        j.sources,j.job_key,j.notice_url,j.deadline_raw,j.deadline_evidence"""
    enrichment = """e.description AS enriched_requirements,e.salary_text,e.education_text,
        e.experience_text,e.employment_type,e.skills,e.date_posted,e.valid_through,
        CASE WHEN e.status='enriched' THEN e.fetched_at ELSE NULL END AS enriched_at"""
    # A small overfetch absorbs rows rejected by the user-facing filters while
    # keeping a hard upper bound independent of the total match count.
    window_size = min(200, max(page_size * 4, page_size + 8))
    offset = (page - 1) * page_size
    def sql_filters(opening=False):
        company = "COALESCE(NULLIF(o.company,''),j.company)" if opening else "j.company"
        position = "COALESCE(NULLIF(o.position,''),j.position)" if opening else "j.position"
        location = "COALESCE(NULLIF(o.location,''),j.location)" if opening else "j.location"
        requirements = ("COALESCE(NULLIF(o.requirements,''),j.requirements,e.description)"
                        if opening else "COALESCE(j.requirements,e.description)")
        clauses, params = [], []
        keyword = str(filters.get("keyword") or "").strip().lower()
        if keyword:
            clauses.append("(LOWER(COALESCE(" + company + ",'')) LIKE ? OR "
                           "LOWER(COALESCE(" + position + ",'')) LIKE ? OR "
                           "LOWER(COALESCE(j.industry,'')) LIKE ? OR "
                           "LOWER(COALESCE(" + requirements + ",'')) LIKE ?)")
            params.extend(["%" + keyword + "%"] * 4)
        for key, expression in (("company", company), ("location", location),
                                ("position", position)):
            value = str(filters.get(key) or "").strip().lower()
            if value:
                clauses.append("LOWER(COALESCE(" + expression + ",'')) LIKE ?")
                params.append("%" + value + "%")
        statuses = [value.strip() for value in str(filters.get("deadline_status") or "").split(",")
                    if value.strip()]
        if statuses:
            clauses.append("j.deadline_status IN (" + ",".join("?" for _ in statuses) + ")")
            params.extend(statuses)
        app_status = str(filters.get("app_status") or "").strip()
        if app_status == "none":
            clauses.append("(a.status IS NULL OR a.status='')")
        elif app_status:
            clauses.append("a.status=?")
            params.append(app_status)
        return (" AND " + " AND ".join(clauses)) if clauses else "", params
    atomic_filter_sql, atomic_filter_params = sql_filters()
    opening_filter_sql, opening_filter_params = sql_filters(opening=True)
    # Keep the persisted SQL order aligned with the legacy deterministic
    # tuple.  The final identity direction is deliberately DESC because the
    # legacy Python implementation used ``reverse=True`` for every element.
    quality_sql = """(
        CASE WHEN LENGTH(TRIM(COALESCE({requirements},'')))>=120 THEN 30
             WHEN LENGTH(TRIM(COALESCE({requirements},'')))>=40 THEN 20
             WHEN LENGTH(TRIM(COALESCE({requirements},'')))>0 THEN 8 ELSE 0 END
        + CASE WHEN TRIM(COALESCE({location},''))<>'' THEN 15 ELSE 0 END
        + CASE WHEN TRIM(COALESCE({jiebie},'')) NOT IN ('','[]','null') THEN 15 ELSE 0 END
        + CASE WHEN LOWER(TRIM(COALESCE({apply_url},''))) LIKE 'http://%'
                    OR LOWER(TRIM(COALESCE({apply_url},''))) LIKE 'https://%' THEN 20 ELSE 0 END
        + CASE WHEN {deadline_status} IN ('OPEN','CLOSING_SOON','DUE_TODAY','ROLLING') THEN 15
               WHEN {deadline_status}='UNKNOWN' THEN 5 ELSE 0 END
    )"""
    atomic_quality_sql = quality_sql.format(
        requirements="COALESCE(j.requirements,e.description)", location="j.location",
        jiebie="j.jiebie_years", apply_url="j.apply_url",
        deadline_status="j.deadline_status") + " + 10"
    opening_quality_sql = quality_sql.format(
        requirements="COALESCE(NULLIF(o.requirements,''),j.requirements,e.description)",
        location="COALESCE(NULLIF(o.location,''),j.location)",
        jiebie="COALESCE(NULLIF(o.jiebie_years,''),j.jiebie_years)",
        apply_url="COALESCE(NULLIF(o.apply_url,''),j.apply_url)",
        deadline_status="j.deadline_status") + " + CASE WHEN o.review_status='verified' THEN 10 ELSE 5 END"
    # A single candidate relation makes atomic and extracted openings compete
    # in the same SQL window.  It also gives the payload and count queries the
    # exact same joins and visibility/filter predicates.
    null_opening = """NULL AS target_opening_id,NULL AS target_parent_job_id,
        NULL AS target_company,NULL AS target_position,NULL AS target_location,
        NULL AS target_industry,NULL AS target_batch,NULL AS target_jiebie_years,
        NULL AS target_requirements,NULL AS target_apply_url,NULL AS target_deadline_status,
        NULL AS target_deadline_at,NULL AS target_review_status,NULL AS target_confidence,
        NULL AS target_evidence,NULL AS target_extraction_method,NULL AS target_extraction_version"""
    atomic_candidates = f"""SELECT {job_fields},{enrichment},
        m.overall_score AS persisted_match_score,COALESCE(a.status,'') AS app_status,
        'atomic' AS target_kind,{null_opening},
        COALESCE(m.overall_score,0) AS sort_score,{atomic_quality_sql} AS sort_quality,
        1 AS sort_opening_quality,j.company AS sort_company,j.job_id AS sort_target_id
        FROM user_job_matches m JOIN jobs j ON j.job_id=m.job_id
        LEFT JOIN job_enrichments e ON e.job_id=j.job_id
        LEFT JOIN applications a ON a.user_id=m.user_id AND a.job_id=j.job_id
        WHERE m.user_id=? AND (m.eligible=1 OR m.eligibility='needs_verification')
          AND j.record_kind='atomic' AND j.deadline_status IN {open_states}{atomic_filter_sql}"""
    opening_candidates = f"""SELECT {job_fields},{enrichment},
        m.overall_score AS persisted_match_score,COALESCE(a.status,'') AS app_status,
        'opening' AS target_kind,
        o.opening_id AS target_opening_id,o.parent_job_id AS target_parent_job_id,
        o.company AS target_company,o.position AS target_position,o.location AS target_location,
        o.industry AS target_industry,o.batch AS target_batch,o.jiebie_years AS target_jiebie_years,
        o.requirements AS target_requirements,o.apply_url AS target_apply_url,
        o.deadline_status AS target_deadline_status,o.deadline_at AS target_deadline_at,
        o.review_status AS target_review_status,o.confidence AS target_confidence,
        o.evidence AS target_evidence,o.extraction_method AS target_extraction_method,
        o.extraction_version AS target_extraction_version,
        COALESCE(m.overall_score,0) AS sort_score,{opening_quality_sql} AS sort_quality,
        CASE WHEN o.review_status IN ('structured','verified') THEN 1 ELSE 0 END AS sort_opening_quality,
        COALESCE(o.company,j.company) AS sort_company,o.opening_id AS sort_target_id
        FROM job_openings o JOIN jobs j ON j.job_id=o.parent_job_id
        JOIN user_job_matches m ON m.job_id=j.job_id AND m.user_id=?
          AND (m.eligible=1 OR m.eligibility='needs_verification')
        LEFT JOIN job_enrichments e ON e.job_id=j.job_id
        LEFT JOIN applications a ON a.user_id=m.user_id AND a.job_id=o.opening_id
        WHERE (o.review_status IN ('structured','verified') OR (
                 o.review_status='candidate' AND o.extraction_version=?
                 AND o.extraction_method IN ('delimiter_rule','whitespace_rule','grouped_whitespace_rule','concatenated_role_rule','classified_atomic')
              ))
          AND o.confidence>=0.84 AND TRIM(o.position)<>TRIM(COALESCE(j.position,''))
          AND j.deadline_status IN {open_states}{opening_filter_sql}"""
    candidate_sql = atomic_candidates + " UNION ALL " + opening_candidates
    candidate_params = (uid, *atomic_filter_params, uid,
                        opening_normalization.EXTRACTION_VERSION, *opening_filter_params)
    total = c.execute("SELECT COUNT(*) AS n FROM (" + candidate_sql + ") candidates",
                      candidate_params).fetchone()["n"]
    # Small scopes are read as one still-bounded window so Python-only
    # diversification retains legacy page semantics.  Large scopes remain a
    # single page window regardless of total matches.
    exact_small_scope = total <= 200
    query_limit = 200 if exact_small_scope else window_size
    query_offset = 0 if exact_small_scope else offset
    rows = c.execute("SELECT * FROM (" + candidate_sql + ") candidates "
                     "ORDER BY sort_score DESC,sort_quality DESC,sort_opening_quality DESC,"
                     "sort_company DESC,sort_target_id DESC LIMIT ? OFFSET ?",
                     (*candidate_params, query_limit, query_offset)).fetchall()
    c.close()

    targets = []
    for row in rows:
        job = dict(row)
        job.pop("persisted_match_score", None)
        for key in ("sort_score", "sort_quality", "sort_opening_quality", "sort_company", "sort_target_id"):
            job.pop(key, None)
        target_kind = job.pop("target_kind")
        if target_kind == "atomic":
            for key in list(job):
                if key.startswith("target_"):
                    job.pop(key)
            if visible_roots is not None and str(job.get("job_id") or "") not in visible_roots:
                continue
            if not str(job.get("requirements") or "").strip() and job.get("enriched_requirements"):
                job["requirements"] = job["enriched_requirements"]
            job["recommendation_target"] = "atomic"
            job["opening_quality"] = "verified_record"
            targets.append(job)
            continue
        opening = {key: job.pop(key) for key in list(job) if key.startswith("target_")}
        if (visible_roots is not None
                and str(opening.get("target_parent_job_id") or "") not in visible_roots):
            continue
        if opening["target_review_status"] == "candidate":
            try:
                evidence = json.loads(opening.get("target_evidence") or "{}")
            except Exception:
                evidence = {}
            quote = str(evidence.get("quote") or "").strip()
            source_text = str(evidence.get("source_text") or "")
            if (not quote or quote not in source_text
                    or opening_normalization.normalize_position(quote) != opening_normalization.normalize_position(opening.get("target_position"))
                    or not opening_normalization.is_single_position(opening.get("target_position"))):
                continue
        job.update({
            "job_id": opening["target_opening_id"],
            "parent_job_id": opening["target_parent_job_id"],
            "company": opening["target_company"] or job.get("company") or "",
            "position": opening["target_position"] or "",
            "location": opening["target_location"] or job.get("location") or "",
            "industry": opening["target_industry"] or job.get("industry") or "",
            "batch": opening["target_batch"] or job.get("batch") or "",
            "jiebie_years": opening["target_jiebie_years"] or job.get("jiebie_years") or "[]",
            "requirements": (opening["target_requirements"] or job.get("requirements")
                             or job.get("enriched_requirements") or ""),
            "apply_url": opening["target_apply_url"] or job.get("apply_url") or "",
            "deadline_status": opening["target_deadline_status"] or job.get("deadline_status") or "UNKNOWN",
            "deadline_at": opening["target_deadline_at"] or job.get("deadline_at") or "",
            "recommendation_target": "opening",
            "opening_quality": "verified" if opening["target_review_status"] == "verified" else "source_extracted",
            "opening_confidence": float(opening["target_confidence"] or 0),
            "record_kind": "atomic",
        })
        targets.append(job)

    def contains(value, needle):
        return needle.lower() in str(value or "").lower()
    def passes_filters(job, match):
        if job.get("job_id") in suppressed_job_ids or job.get("app_status") == "ignored":
            return False
        if (not all(str(job.get(key) or "").strip()
                    for key in ("company", "position"))
                or job.get("opening_quality") == "unpublished"):
            return False
        excluded = [str(value).lower() for value in preference_state.get("exclude_keywords", [])]
        searchable = " ".join(str(job.get(key) or "") for key in ("company", "position", "industry")).lower()
        if any(value and value in searchable for value in excluded):
            return False
        if filters.get("keyword") and not any(contains(job.get(k), filters["keyword"])
                for k in ("company", "position", "industry", "requirements")):
            return False
        for key in ("company", "location", "position"):
            if filters.get(key) and not contains(job.get(key), filters[key]):
                return False
        if filters.get("deadline_status"):
            allowed = {v.strip() for v in filters["deadline_status"].split(",") if v.strip()}
            if job.get("deadline_status") not in allowed:
                return False
        if filters.get("app_status"):
            current = job.get("app_status") or "none"
            if current != filters["app_status"]:
                return False
        # Only confirmed, explicit exclusion rules remove a job. Missing fields
        # and imperfect matches remain available for ranking and explanation.
        if match.get("hard_excluded"):
            return False
        if filters.get("rec_level"):
            allowed = {v.strip() for v in filters["rec_level"].split(",") if v.strip()}
            return match.get("rec_level") in allowed
        return True

    ranked = []
    for job in targets:
        match = score_vip_target(
            job, profile, primary_resume_text, recommendation_mode,
            confirmed_preferences=preference_state)
        if not match:
            continue
        reputation = reputations.get(store.company_key(job.get("company")))
        preference_bonus = 0
        if any(contains(job.get("company"), value) for value in preference_state.get("companies", [])):
            preference_bonus += 3
        if any(contains(job.get("location"), value) for value in preference_state.get("locations", [])):
            preference_bonus += 3
        if preference_state.get("remote_preference") and re.search(
                r"远程|remote|hybrid|混合办公", str(job.get("requirements") or ""), re.I):
            preference_bonus += 3
        if reputation:
            if preference_state.get("worklife_priority") and reputation.get("worklife_score") is not None:
                preference_bonus += max(-5, min(5, round((int(reputation["worklife_score"]) - 60) / 8)))
            if preference_state.get("benefits_priority") and reputation.get("benefits_score") is not None:
                preference_bonus += max(-4, min(4, round((int(reputation["benefits_score"]) - 60) / 10)))
            if preference_state.get("avoid_overtime") and reputation.get("overtime_risk") == "high":
                preference_bonus -= 8
            match["company_reputation"] = reputation
        if preference_bonus:
            match["overall_score"] = max(0, min(100, int(match.get("overall_score") or 0) + preference_bonus))
            match.setdefault("confidence_reasons", []).append(
                f"已按对话偏好调整 {preference_bonus:+d} 分；企业风评仅使用已核验证据")
        if not passes_filters(job, match):
            continue
        match["daily_tier"] = "pool"
        ranked.append({"job": job, "match": match})
    def job_quality(item):
        job = item["job"]
        requirements = str(job.get("requirements") or "").strip()
        apply_url = str(job.get("apply_url") or "").strip().lower()
        return (
            30 if len(requirements) >= 120 else 20 if len(requirements) >= 40 else 8 if requirements else 0
        ) + (15 if str(job.get("location") or "").strip() else 0) + (
            15 if str(job.get("jiebie_years") or "").strip() not in ("", "[]", "null") else 0
        ) + (20 if apply_url.startswith(("http://", "https://")) else 0) + (
            15 if job.get("deadline_status") in ("OPEN", "CLOSING_SOON", "DUE_TODAY", "ROLLING")
            else 5 if job.get("deadline_status") == "UNKNOWN" else 0
        ) + (10 if job.get("opening_quality") in ("verified", "verified_record") else 5)

    ranked.sort(key=lambda item: (
        int(item["match"].get("overall_score") or 0),
        job_quality(item),
        1 if item["match"].get("direction_precision") == "exact" else 0,
        1 if item["job"].get("opening_quality") in ("verified", "verified_record") else 0,
        item["job"].get("company") or "",
        item["job"].get("job_id") or "",
    ), reverse=True)
    # 同一公司同一岗位只保留最高质量的一条，避免多个来源/批次让用户重复决策。
    deduplicated = []
    seen_targets = set()
    for item in ranked:
        key = (_normalized_role(item["job"].get("company")), _normalized_role(item["job"].get("position")))
        if key in seen_targets:
            continue
        seen_targets.add(key)
        deduplicated.append(item)
    # Total reflects every currently matched, visible target rather than an
    # arbitrary shortlist cap. Pagination controls how much is returned.
    ranked = _diversify_ranked(deduplicated)
    today = store.today_str()
    for index, item in enumerate(ranked):
        global_index = index if exact_small_scope else offset + index
        match, job = item["match"], item["job"]
        first_seen = str(job.get("first_seen_at") or "")[:10]
        is_today_new = bool(first_seen and first_seen == today)
        if job.get("app_status") == "intended":
            group = "saved"
        elif (_recommendation_readiness(profile)[1] < 80
              or match.get("eligibility") == "needs_verification"
              or (match.get("capability_evidence") or {}).get("preliminary_only")
              or match.get("evidence_gate") == "insufficient"):
            group = "insufficient_information"
        elif int(match.get("overall_score") or 0) >= 78:
            group = "high_match"
        else:
            group = "worth_trying"
        match["recommendation_group"] = group
        match["is_today_new"] = is_today_new
        match["daily_tier"] = ("prior" if global_index < 10 else "sprint"
                               if global_index < 30 else "try"
                               if global_index < 100 else "pool")
    requested_group = str(filters.get("group") or "").strip()
    if requested_group:
        if requested_group == "today_new":
            ranked = [item for item in ranked if item["match"].get("is_today_new")]
        else:
            ranked = [item for item in ranked
                      if item["match"].get("recommendation_group") == requested_group]
    # The count is deliberately independent of row payload materialisation.
    # Filters that are evaluated in Python can only reduce the visible count;
    # the bounded page remains authoritative for the response itself.
    if exact_small_scope:
        start = (page - 1) * page_size
        return ranked[start:start + page_size], len(ranked), page, page_size
    return ranked[:page_size], total, page, page_size


class RecommendationInputChanged(RuntimeError):
    """The worker finished an obsolete profile/preference snapshot."""


def _recommendation_target(candidate):
    """Project one bounded SQL candidate into the legacy scoring job shape."""
    job = dict(candidate)
    target_kind = job.pop("target_kind")
    root_job_id = str(job.get("job_id") or "")
    if target_kind == "atomic":
        if not str(job.get("requirements") or "").strip() and job.get("enriched_requirements"):
            job["requirements"] = job["enriched_requirements"]
        job["recommendation_target"] = "atomic"
        job["opening_quality"] = "verified_record"
        return job, root_job_id, target_kind
    opening = {key: job.pop(key) for key in list(job) if key.startswith("target_")}
    if opening.get("target_review_status") == "candidate":
        try:
            evidence = json.loads(opening.get("target_evidence") or "{}")
        except (TypeError, ValueError):
            evidence = {}
        quote = str(evidence.get("quote") or "").strip()
        source_text = str(evidence.get("source_text") or "")
        if (not quote or quote not in source_text
                or opening_normalization.normalize_position(quote)
                   != opening_normalization.normalize_position(
                       opening.get("target_position"))
                or not opening_normalization.is_single_position(
                    opening.get("target_position"))):
            return None, root_job_id, target_kind
    job.update({
        "job_id": opening.get("target_opening_id"),
        "parent_job_id": opening.get("target_parent_job_id"),
        "company": opening.get("target_company") or job.get("company") or "",
        "position": opening.get("target_position") or "",
        "location": opening.get("target_location") or job.get("location") or "",
        "industry": opening.get("target_industry") or job.get("industry") or "",
        "batch": opening.get("target_batch") or job.get("batch") or "",
        "jiebie_years": opening.get("target_jiebie_years") or job.get("jiebie_years") or "[]",
        "requirements": (opening.get("target_requirements") or job.get("requirements")
                         or job.get("enriched_requirements") or ""),
        "apply_url": opening.get("target_apply_url") or job.get("apply_url") or "",
        "deadline_status": (opening.get("target_deadline_status")
                            or job.get("deadline_status") or "UNKNOWN"),
        "deadline_at": opening.get("target_deadline_at") or job.get("deadline_at") or "",
        "recommendation_target": "opening",
        "opening_quality": ("verified" if opening.get("target_review_status") == "verified"
                            else "source_extracted"),
        "opening_confidence": float(opening.get("target_confidence") or 0),
        "record_kind": "atomic",
    })
    return job, root_job_id, target_kind


def _recommendation_job_quality(job):
    requirements = str(job.get("requirements") or "").strip()
    apply_url = str(job.get("apply_url") or "").strip().lower()
    return (
        30 if len(requirements) >= 120 else 20 if len(requirements) >= 40
        else 8 if requirements else 0
    ) + (15 if str(job.get("location") or "").strip() else 0) + (
        15 if str(job.get("jiebie_years") or "").strip() not in ("", "[]", "null") else 0
    ) + (20 if apply_url.startswith(("http://", "https://")) else 0) + (
        15 if job.get("deadline_status") in ("OPEN", "CLOSING_SOON", "DUE_TODAY", "ROLLING")
        else 5 if job.get("deadline_status") == "UNKNOWN" else 0
    ) + (10 if job.get("opening_quality") in ("verified", "verified_record") else 5)


def _apply_recommendation_preference_bonus(job, match, preference_state, reputation):
    def contains(value, needle):
        return str(needle or "").lower() in str(value or "").lower()
    preference_bonus = 0
    if any(contains(job.get("company"), value)
           for value in preference_state.get("companies", [])):
        preference_bonus += 3
    if any(contains(job.get("location"), value)
           for value in preference_state.get("locations", [])):
        preference_bonus += 3
    if preference_state.get("remote_preference") and re.search(
            r"远程|remote|hybrid|混合办公", str(job.get("requirements") or ""), re.I):
        preference_bonus += 3
    if reputation:
        if (preference_state.get("worklife_priority")
                and reputation.get("worklife_score") is not None):
            preference_bonus += max(
                -5, min(5, round((int(reputation["worklife_score"]) - 60) / 8)))
        if (preference_state.get("benefits_priority")
                and reputation.get("benefits_score") is not None):
            preference_bonus += max(
                -4, min(4, round((int(reputation["benefits_score"]) - 60) / 10)))
        if preference_state.get("avoid_overtime") and reputation.get("overtime_risk") == "high":
            preference_bonus -= 8
        match["company_reputation"] = reputation
    if preference_bonus:
        match["overall_score"] = max(
            0, min(100, int(match.get("overall_score") or 0) + preference_bonus))
        match.setdefault("confidence_reasons", []).append(
            f"已按对话偏好调整 {preference_bonus:+d} 分；企业风评仅使用已核验证据")


def _build_final_recommendation_version(uid, profile, profile_version, profile_digest,
                                        batch_size):
    """Persist final membership/scoring in bounded batches, then publish once."""
    preference_state = store.get_recommendation_preferences(uid).get("structured") or {}
    recommendation_mode = preference_state.get("recommendation_mode")
    if recommendation_mode not in ("AI_DISCOVERY", "HYBRID", "USER_INTENT"):
        recommendation_mode = "AI_DISCOVERY"
    resume_text = store.get_primary_resume_text(uid)
    version = store.begin_recommendation_version(
        uid, profile_version, profile_digest)
    excluded = [str(value).lower() for value in preference_state.get("exclude_keywords", [])]
    readiness = _recommendation_readiness(profile)[1]
    today = store.today_str()
    try:
        for phase in ("atomic", "opening"):
            cursor = ""
            while True:
                candidates, next_cursor = store.get_recommendation_candidates_batch(
                    uid, phase=phase, after=cursor, limit=batch_size)
                if not candidates:
                    break
                projected = []
                for candidate in candidates:
                    job, root_job_id, target_kind = _recommendation_target(candidate)
                    if job is not None:
                        projected.append((job, root_job_id, target_kind))
                reputations = store.verified_company_reputations_for_companies(
                    [item[0].get("company") for item in projected])
                rows = []
                for job, root_job_id, target_kind in projected:
                    if not all(str(job.get(key) or "").strip()
                               for key in ("company", "position")):
                        continue
                    searchable = " ".join(str(job.get(key) or "")
                                          for key in ("company", "position", "industry")).lower()
                    if any(value and value in searchable for value in excluded):
                        continue
                    match = score_vip_target(
                        job, profile, resume_text, recommendation_mode,
                        confirmed_preferences=preference_state)
                    if not match or match.get("hard_excluded"):
                        continue
                    _apply_recommendation_preference_bonus(
                        job, match, preference_state,
                        reputations.get(store.company_key(job.get("company"))))
                    if (readiness < 80 or match.get("eligibility") == "needs_verification"
                            or (match.get("capability_evidence") or {}).get("preliminary_only")
                            or match.get("evidence_gate") == "insufficient"):
                        group = "insufficient_information"
                    elif int(match.get("overall_score") or 0) >= 78:
                        group = "high_match"
                    else:
                        group = "worth_trying"
                    is_today_new = str(job.get("first_seen_at") or "")[:10] == today
                    match["recommendation_group"] = group
                    match["is_today_new"] = is_today_new
                    match["daily_tier"] = "pool"
                    rows.append({
                        "target_id": str(job.get("job_id") or ""),
                        "root_job_id": root_job_id,
                        "target_kind": target_kind,
                        "final_score": int(match.get("overall_score") or 0),
                        "rec_level": match.get("rec_level"),
                        "eligibility": match.get("eligibility"),
                        "direction_key": match.get("career_direction_key") or "role_exploration",
                        "direction_precision": match.get("direction_precision"),
                        "evidence_gate": match.get("evidence_gate"),
                        "recommendation_group": group,
                        "is_today_new": is_today_new,
                        "sort_quality": _recommendation_job_quality(job),
                        "direction_exact": match.get("direction_precision") == "exact",
                        "opening_quality_rank": (
                            1 if job.get("opening_quality") in ("verified", "verified_record") else 0),
                        "normalized_company": _normalized_role(job.get("company")),
                        "normalized_position": _normalized_role(job.get("position")),
                        "company": str(job.get("company") or ""),
                        "position": str(job.get("position") or ""),
                        "location": str(job.get("location") or ""),
                        "industry": str(job.get("industry") or ""),
                        "requirements": str(job.get("requirements") or ""),
                        "deadline_status": str(job.get("deadline_status") or ""),
                        "job": job,
                        "match": match,
                    })
                store.write_recommendation_items_batch(uid, version, rows)
                del rows, reputations, projected, candidates
                if next_cursor is None:
                    break
                cursor = next_cursor
        if store.recommendation_input_hash(uid) != profile_digest:
            store.fail_recommendation_version(uid, version, "input_changed")
            raise RecommendationInputChanged("recommendation inputs changed during build")
        if not store.finalize_recommendation_version(
                uid, version, profile_version, profile_digest,
                hybrid=config.ENABLE_HYBRID_JOB_READ):
            raise RecommendationInputChanged("recommendation build was superseded")
        return version
    except Exception:
        store.fail_recommendation_version(uid, version)
        raise


def search_vip_recommendations(uid, filters=None, page=1, page_size=20):
    """Read one completed final recommendation version; never score in HTTP."""
    return store.search_completed_recommendations(
        uid, filters=filters, page=page, page_size=page_size)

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

def rescore_user(uid, batch_size=None):
    """Rescore one user with bounded keyset reads and bounded writes.

    The scoring function and AI top-six policy are unchanged.  Only the
    transport is changed: jobs and cached matches are read in keyset pages,
    rule results are upserted per page, and only six candidates are retained
    for the optional AI pass.
    """
    P = store.profile_to_scoring(uid)
    if P is None:
        # 无画像用户: 跳过(页面会提示先完善画像)
        return 0, 0, "rule"
    profile_row = store.get_profile(uid) or {}
    pv = profile_row.get("profile_version", 1)
    ppv = profile_row.get("preference_version", 1)
    input_digest = store.recommendation_input_hash(uid)
    size = max(50, min(int(batch_size or os.environ.get("PROFILE_SCORE_BATCH_SIZE", "500")), 2000))
    scored = hits = 0
    mode = "deepseek" if deepseek_available() else "rule"
    # Keep only the globally highest six changed candidates for AI enrichment.
    top_candidates = []
    cursor = None
    while True:
        jobs, cursor = store.get_jobs_batch(cursor, size)
        if not jobs:
            break
        cached = store.get_user_matches_map_for_jobs(uid, [job["job_id"] for job in jobs])
        rows = []
        for job in jobs:
            cm = cached.get(job["job_id"])
            if cm and cm["job_version"] == job["job_version"] and \
               cm["profile_version"] == pv and cm["preference_version"] == ppv and \
               cm["model_version"] == config.MODEL_VERSION:
                hits += 1
                continue
            match = score_one(job, P)
            scored += 1
            match["scored_at"] = datetime.datetime.now(TZ).strftime("%Y-%m-%dT%H:%M:%S+08:00")
            rows.append((job["job_id"], match, job["job_version"], pv, ppv))
            top_candidates.append((job, match))
        if rows:
            store.upsert_matches_bulk(uid, rows)
        top_candidates.sort(key=lambda item: item[1]["overall_score"], reverse=True)
        del top_candidates[6:]
        del rows, cached, jobs
        if cursor is None:
            break

    # Enrich only the same globally highest six candidates as the old full-list
    # implementation, then write those six rows in one bounded transaction.
    deepseek_ok_once = False
    enrich_budget = 6
    enriched_rows = []
    for job, m in top_candidates:
        enriched = False
        if mode == "deepseek" and enrich_budget > 0:
            ai_txt, ok = deepseek_enrich(P, job)
            if ok:
                deepseek_ok_once = True
                if ai_txt: m["reasons"] = (m["reasons"] or []) + ["AI补充: " + ai_txt]
                enrich_budget -= 1
                enriched = True
            else:
                mode = "rule"  # 真实调用失败 → 显式降级
        if enriched:
            enriched_rows.append((job["job_id"], m, job["job_version"], pv, ppv))
    if enriched_rows:
        store.upsert_matches_bulk(uid, enriched_rows)
    assign_daily_tiers(uid)
    _build_final_recommendation_version(uid, P, pv, input_digest, size)
    if mode == "deepseek" and not deepseek_ok_once:
        mode = "rule"  # 从未成功 → 降级
    return scored, hits, mode

def assign_daily_tiers(uid):
    c = store.conn()
    # Reset in one statement, then fetch only the 40 rows whose tier can differ.
    c.execute("""UPDATE user_job_matches SET daily_tier='pool'
                 WHERE user_id=? AND eligible=1 AND rec_level NOT IN ('不建议','待核验')""", (uid,))
    rows = c.execute("""SELECT m.job_id,j.deadline_status,m.overall_score FROM user_job_matches m
                        JOIN jobs j ON j.job_id=m.job_id
                        WHERE m.user_id=? AND m.eligible=1 AND m.rec_level NOT IN ('不建议','待核验')
                        ORDER BY CASE j.deadline_status WHEN 'DUE_TODAY' THEN 3
                          WHEN 'CLOSING_SOON' THEN 2 WHEN 'OPEN' THEN 1
                          WHEN 'UNKNOWN' THEN 1 ELSE 0 END DESC,
                          m.overall_score DESC LIMIT 40""", (uid,)).fetchall()
    for i, row in enumerate(rows):
        tier = "prior" if i < 10 else "sprint" if i < 20 else "try"
        c.execute("UPDATE user_job_matches SET daily_tier=? WHERE user_id=? AND job_id=?",
                  (tier, uid, row["job_id"]))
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
