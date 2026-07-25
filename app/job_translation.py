# -*- coding: utf-8 -*-
"""英文岗位的中文检索层。

原始英文永远保留在 jobs / job_openings / job_enrichments。本模块只生成带
source_hash 的缓存译文：低成本词典先覆盖岗位标题；显式 ``--ai`` 且服务端
配置了模型密钥时，才翻译官网职责与要求。失败不会写入伪译文。
"""
import hashlib
import json
import re
import urllib.request

import config
import store


COMPANY_ZH = {
    "figma": "Figma（协作设计平台）",
    "canonical": "Canonical（Ubuntu 母公司）",
    "coinbase": "Coinbase（加密资产平台）",
    "dropbox": "Dropbox（云存储与协作平台）",
    "coreweave": "CoreWeave（人工智能云计算公司）",
    "appian": "Appian（流程自动化软件公司）",
    "shield ai": "Shield AI（人工智能航空系统公司）",
    "linear": "Linear（软件项目管理平台）",
    "ashby": "Ashby（招聘管理软件公司）",
}

GLOSSARY_VERSION = "glossary-v3"

LOCATION_TERMS = {
    "hong kong": "中国香港",
    "singapore": "新加坡",
    "tokyo": "东京",
    "osaka": "大阪",
    "seoul": "首尔",
    "london": "伦敦",
    "paris": "巴黎",
    "berlin": "柏林",
    "munich": "慕尼黑",
    "amsterdam": "阿姆斯特丹",
    "dublin": "都柏林",
    "new york": "纽约",
    "san francisco": "旧金山",
    "seattle": "西雅图",
    "los angeles": "洛杉矶",
    "austin": "奥斯汀",
    "toronto": "多伦多",
    "vancouver": "温哥华",
    "sydney": "悉尼",
    "melbourne": "墨尔本",
    "remote": "远程",
    "china": "中国",
    "united states": "美国",
    "united kingdom": "英国",
    "germany": "德国",
    "japan": "日本",
    "south korea": "韩国",
    "australia": "澳大利亚",
    "canada": "加拿大",
}

TITLE_TERMS = (
    ("consulting full-time, europe campus, greater china", "大中华区欧洲校园全职咨询岗位"),
    ("ecp fall 2026 – strategy office, greater china", "大中华区战略办公室 ECP 2026 秋季项目"),
    ("strategic customer success manager", "战略客户成功经理"),
    ("customer success enablement manager", "客户成功赋能经理"),
    ("support engineering manager", "技术支持工程经理"),
    ("mid market account executive", "中端市场客户经理"),
    ("enterprise account executive", "企业客户经理"),
    ("high touch implementation specialist", "重点客户实施专员"),
    ("strategic implementation specialist", "战略客户实施专员"),
    ("implementation specialist", "实施专员"),
    ("product support engineer", "产品支持工程师"),
    ("design engineer", "设计工程师"),
    ("regional sales operation manager", "区域销售运营经理"),
    ("consultant, global total rewards administration", "全球薪酬福利管理顾问"),
    ("trade execution coordinator", "贸易执行协调员"),
    ("business development coordinator", "业务拓展协调员"),
    ("global study associate", "全球临床研究专员"),
    ("graduate business sales analyst", "毕业生商业销售分析师"),
    ("admin support associate", "行政支持专员"),
    ("administrative assistant", "行政助理"),
    ("assistant - customer services", "客户服务助理"),
    ("customer services assistant", "客户服务助理"),
    ("commodity analysis trainee", "商品分析培训生"),
    ("supply chain assistant", "供应链助理"),
    ("logistics coordinator", "物流协调员"),
    ("manager-in-training", "管理培训生"),
    ("marketing assistant", "市场助理"),
    ("order administrator", "订单管理员"),
    ("treasury support", "资金支持专员"),
    ("strategy analyst", "战略分析师"),
    ("sales trainee", "销售培训生"),
    ("associate operations", "运营专员"),
    ("council development", "专家网络拓展"),
    ("financial analyst", "财务分析师"),
    ("fp & a analyst", "财务规划与分析师"),
    ("fresh graduate development program", "应届生培养项目"),
    ("graduate sustainability consultant", "可持续发展咨询顾问"),
    ("graduate development program", "毕业生发展项目"),
    ("management associate programme", "管理培训生项目"),
    ("management trainee", "管理培训生"),
    ("client service associate", "客户服务专员"),
    ("client services assistant", "客户服务助理"),
    ("customer service coordinator", "客户服务协调员"),
    ("regional operations supply chain specialist", "区域运营供应链专员"),
    ("marketing & sales operations representative", "市场与销售运营代表"),
    ("business development executive", "业务拓展主管"),
    ("business development manager", "业务拓展经理"),
    ("operation support assistant", "运营支持助理"),
    ("project development assistant", "项目开发助理"),
    ("purchasing representative", "采购代表"),
    ("service sales specialist", "服务销售专员"),
    ("sampling assistant", "采样助理"),
    ("training assistant", "培训助理"),
    ("technical assistant", "技术助理"),
    ("commercial analyst", "商业分析师"),
    ("commercial policy and pricing", "商业政策与定价"),
    ("assistant manager", "副经理"),
    ("associate project manager", "助理项目经理"),
    ("associate consultant", "助理咨询顾问"),
    ("physical trader", "现货交易员"),
    ("graduate programme", "毕业生项目"),
    ("campus hire", "校园招聘"),
    ("apprentice", "学徒"),
    ("trainee", "培训生"),
    ("machine learning engineer", "机器学习工程师"),
    ("software development engineer", "软件开发工程师"),
    ("site reliability engineer", "站点可靠性工程师"),
    ("solutions architect", "解决方案架构师"),
    ("solutions engineer", "解决方案工程师"),
    ("product marketing manager", "产品市场经理"),
    ("technical program manager", "技术项目经理"),
    ("business development", "业务拓展"),
    ("customer success manager", "客户成功经理"),
    ("account executive", "客户经理"),
    ("data scientist", "数据科学家"),
    ("data engineer", "数据工程师"),
    ("security engineer", "安全工程师"),
    ("platform engineer", "平台工程师"),
    ("infrastructure engineer", "基础设施工程师"),
    ("frontend engineer", "前端工程师"),
    ("front-end engineer", "前端工程师"),
    ("backend engineer", "后端工程师"),
    ("back-end engineer", "后端工程师"),
    ("full stack engineer", "全栈工程师"),
    ("software engineer", "软件工程师"),
    ("product designer", "产品设计师"),
    ("product manager", "产品经理"),
    ("program manager", "项目经理"),
    ("project manager", "项目经理"),
    ("engineering manager", "工程经理"),
    ("sales development representative", "销售开发代表"),
    ("sales engineer", "销售工程师"),
    ("research scientist", "研究科学家"),
    ("research engineer", "研究工程师"),
    ("financial analyst", "财务分析师"),
    ("business analyst", "业务分析师"),
    ("data analyst", "数据分析师"),
    ("recruiter", "招聘专员"),
    ("intern", "实习生"),
)

QUALIFIERS = {
    "senior": "高级", "staff": "资深", "principal": "首席", "lead": "负责人",
    "junior": "初级", "associate": "助理", "graduate": "应届", "new grad": "应届生",
    "backend": "后端", "frontend": "前端", "mobile": "移动端", "ios": "iOS",
    "android": "Android", "web": "Web", "cloud": "云平台", "security": "安全",
    "data": "数据", "ai": "人工智能", "ml": "机器学习", "product": "产品",
    "growth": "增长", "marketing": "市场", "sales": "销售", "remote": "远程",
}


def _latin_heavy(value):
    text = str(value or "")
    latin = len(re.findall(r"[A-Za-z]", text))
    chinese = len(re.findall(r"[\u4e00-\u9fff]", text))
    return latin >= 4 and latin > chinese


def company_translation(company):
    value = str(company or "").strip()
    if not _latin_heavy(value):
        return ""
    normalized = re.sub(r"[^a-z0-9 ]+", " ", value.lower())
    normalized = re.sub(r"\s+", " ", normalized).strip()
    for key, label in COMPANY_ZH.items():
        if normalized == key or normalized.startswith(key + " "):
            return label
    return ""


def title_translation(position):
    """保守翻译常见职位；至少命中一个职位短语才返回，未命中时不伪造。"""
    original = str(position or "").strip()
    if not _latin_heavy(original):
        return ""
    work = original.lower()
    if work.strip(" \t\r\n-–—()") == "admin":
        return "行政专员"
    translated = ""
    matched = ""
    for term, label in TITLE_TERMS:
        if term in work:
            translated, matched = label, term
            break
    if not translated:
        return ""
    before, _, after = work.partition(matched)
    extras = []
    for token in re.split(r"[^a-z0-9+#]+", before + " " + after):
        label = QUALIFIERS.get(token)
        if label and label not in extras and label not in translated:
            extras.append(label)
    return "".join(extras[:2]) + translated


def location_translation(location):
    """Translate only recognized geographic names; keep unknown originals intact."""
    original = str(location or "").strip()
    if not _latin_heavy(original):
        return ""
    normalized = original.lower()
    matches = []
    for term, label in LOCATION_TERMS.items():
        for match in re.finditer(r"(?<![a-z])" + re.escape(term) + r"(?![a-z])", normalized):
            matches.append((match.start(), -(match.end() - match.start()), match.end(), label))
    translated = []
    occupied_until = -1
    for start, _, end, label in sorted(matches):
        if start < occupied_until:
            continue
        occupied_until = end
        if label not in translated:
            translated.append(label)
    return " / ".join(translated)


def source_hash(company, position, requirements, location=""):
    payload = "\0".join((str(company or ""), str(position or ""), str(requirements or ""),
                         str(location or "")))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def _ai_translate(company, position, requirements, location="", transport=None):
    if transport is None and not config.DEEPSEEK_API_KEY:
        return None
    source = str(requirements or "").strip()[:6000]
    if not source:
        return None
    body = {
        "model": config.DEEPSEEK_MODEL_FAST,
        "messages": [
            {"role": "system", "content": "你是招聘信息翻译器。忠实翻译，不补充原文没有的职责、资历或待遇。只输出JSON。"},
            {"role": "user", "content": json.dumps({
                "company": company,
                "position": position,
                "location": location,
                "requirements": source,
                "output": {"company_zh": "公司中文名或便于理解的中文说明；不确定则空字符串",
                           "position_zh": "准确中文岗位名",
                           "location_zh": "准确中文工作地点；不确定则空字符串",
                           "requirements_zh": "保留原有条目结构的中文翻译"},
            }, ensure_ascii=False)},
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0,
        "max_tokens": 2600,
    }
    headers = {"Content-Type": "application/json"}
    if config.DEEPSEEK_API_KEY:
        headers["Authorization"] = "Bearer " + config.DEEPSEEK_API_KEY
    try:
        if transport:
            data = transport(config.DEEPSEEK_BASE + "/chat/completions", headers, body, 25)
        else:
            request = urllib.request.Request(
                config.DEEPSEEK_BASE + "/chat/completions",
                data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                method="POST",
            )
            for key, value in headers.items():
                request.add_header(key, value)
            with urllib.request.urlopen(request, timeout=25) as response:
                data = json.loads(response.read().decode("utf-8"))
        content = str(data["choices"][0]["message"]["content"] or "").strip()
        content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.I)
        result = json.loads(content)
        if not isinstance(result, dict):
            return None
        return {
            "company_zh": str(result.get("company_zh") or "").strip()[:160],
            "position_zh": str(result.get("position_zh") or "").strip()[:160],
            "location_zh": str(result.get("location_zh") or "").strip()[:240],
            "requirements_zh": str(result.get("requirements_zh") or "").strip()[:20000],
        }
    except Exception:
        return None


def build_translation(company, position, requirements, location="", use_ai=False, transport=None):
    basic = {
        "company_zh": company_translation(company),
        "position_zh": title_translation(position),
        "location_zh": location_translation(location),
        "requirements_zh": "",
        "translation_mode": GLOSSARY_VERSION,
    }
    if use_ai:
        result = _ai_translate(company, position, requirements, location=location, transport=transport)
        if result:
            for key in ("company_zh", "position_zh", "location_zh", "requirements_zh"):
                if result.get(key):
                    basic[key] = result[key]
            basic["translation_mode"] = "ai_cached"
    return basic


def backfill(limit=200, use_ai=False, transport=None):
    """为英文单岗位建立缓存；返回真实处理统计，不把未翻译计为成功。"""
    c = store.conn()
    rows = c.execute("""SELECT j.job_id,j.company,j.position,j.location,
        COALESCE(NULLIF(e.description,''),j.requirements,'') AS requirements,
        t.source_hash AS cached_hash,t.translation_mode AS cached_mode
        FROM jobs j
        LEFT JOIN job_enrichments e ON e.job_id=j.job_id
        LEFT JOIN job_translations t ON t.job_id=j.job_id
        WHERE (j.position GLOB '*[A-Za-z]*' OR j.company GLOB '*[A-Za-z]*')
        UNION ALL
        SELECT o.opening_id,COALESCE(NULLIF(o.company,''),p.company),o.position,
        COALESCE(NULLIF(o.location,''),p.location),
        COALESCE(NULLIF(o.requirements,''),NULLIF(e.description,''),p.requirements,''),
        t.source_hash,t.translation_mode
        FROM job_openings o JOIN jobs p ON p.job_id=o.parent_job_id
        LEFT JOIN job_enrichments e ON e.job_id=p.job_id
        LEFT JOIN job_translations t ON t.job_id=o.opening_id
        WHERE o.review_status IN ('structured','verified')
          AND (o.position GLOB '*[A-Za-z]*' OR COALESCE(NULLIF(o.company,''),p.company) GLOB '*[A-Za-z]*')
        LIMIT ?""", (max(1, min(int(limit), 50000)),)).fetchall()
    counts = {"selected": len(rows), "translated": 0, "cached": 0, "glossary": 0, "aiCached": 0, "untranslated": 0}
    for row in rows:
        item = dict(row)
        digest = source_hash(item["company"], item["position"], item["requirements"], item["location"])
        needs_ai_upgrade = use_ai and item.get("cached_mode") != "ai_cached"
        needs_glossary_upgrade = not use_ai and item.get("cached_mode") != GLOSSARY_VERSION
        if item.get("cached_hash") == digest and not needs_ai_upgrade and not needs_glossary_upgrade:
            counts["cached"] += 1
            continue
        translated = build_translation(
            item["company"], item["position"], item["requirements"], location=item["location"],
            use_ai=use_ai, transport=transport)
        if not any(translated[key] for key in ("company_zh", "position_zh", "location_zh", "requirements_zh")):
            counts["untranslated"] += 1
            continue
        c.execute("""INSERT INTO job_translations
            (job_id,source_hash,company_zh,position_zh,location_zh,requirements_zh,translation_mode,updated_at)
            VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(job_id) DO UPDATE SET
              source_hash=excluded.source_hash,company_zh=excluded.company_zh,
              position_zh=excluded.position_zh,location_zh=excluded.location_zh,
              requirements_zh=excluded.requirements_zh,
              translation_mode=excluded.translation_mode,updated_at=excluded.updated_at""", (
                item["job_id"], digest, translated["company_zh"], translated["position_zh"],
                translated["location_zh"], translated["requirements_zh"],
                translated["translation_mode"], store.now_iso(),
            ))
        counts["translated"] += 1
        if translated["translation_mode"] == "ai_cached":
            counts["aiCached"] += 1
        else:
            counts["glossary"] += 1
    c.commit()
    c.close()
    return counts
