# -*- coding: utf-8 -*-
"""Constrained natural-language preference parser for VIP job discovery.

The parser never produces SQL and never silently overwrites the confirmed
profile.  A real model may improve extraction when configured, while the same
validated schema remains available as a deterministic local fallback.
"""
import json
import re
import urllib.request

import config


ALLOWED_KEYS = {
    "positions", "companies", "locations", "industries", "company_natures",
    "exclude_positions", "exclude_company_natures", "exclude_keywords", "skills",
    "worklife_priority", "benefits_priority", "avoid_overtime", "remote_preference",
    "salary_hint", "salary_floor", "travel_willing", "overseas_willing",
    "outdoor_willing", "growth_priority", "income_priority", "languages", "degree",
    "graduation_status", "actual_graduation_date", "expected_graduation_date",
    "communication_preference", "work_style_preference", "value_priorities",
    "risk_appetite",
}
LIST_KEYS = {"positions", "companies", "locations", "industries", "company_natures",
             "exclude_positions", "exclude_company_natures", "exclude_keywords", "skills"}
BOOL_KEYS = {"worklife_priority", "benefits_priority", "avoid_overtime", "remote_preference",
             "travel_willing", "overseas_willing", "outdoor_willing", "growth_priority",
             "income_priority"}
ROLE_WORDS = (
    "AI产品经理", "海外产品经理", "产品经理", "商业分析师", "数据分析师", "数据工程师",
    "算法工程师", "后端工程师", "前端工程师", "软件工程师", "解决方案工程师",
    "解决方案顾问", "AI售前", "售前", "用户研究", "运营", "市场", "设计师", "管培生", "实习生",
)
CITY_WORDS = (
    "北京", "上海", "深圳", "广州", "杭州", "南京", "苏州", "成都", "武汉", "西安",
    "天津", "重庆", "厦门", "海外", "香港", "新加坡",
)
NATURE_WORDS = ("央企", "国企", "央国企", "外企", "民营企业", "事业单位", "合资企业")


def _unique(values, limit=12):
    result = []
    for value in values or []:
        value = re.sub(r"\s+", " ", str(value or "")).strip()
        if 1 < len(value) <= 40 and value not in result:
            result.append(value)
    return result[:limit]


def validate(payload):
    payload = payload if isinstance(payload, dict) else {}
    result = {}
    for key in ALLOWED_KEYS:
        value = payload.get(key)
        if key in LIST_KEYS:
            cleaned = _unique(value if isinstance(value, list) else [])
            if cleaned:
                result[key] = cleaned
        elif key in BOOL_KEYS and isinstance(value, bool):
            result[key] = value
        elif key == "salary_floor":
            try:
                amount = int(value)
            except (TypeError, ValueError):
                continue
            if 0 <= amount <= 1000000:
                result[key] = amount
        elif key in ("salary_hint", "degree", "graduation_status",
                     "actual_graduation_date", "expected_graduation_date") and value:
            result[key] = str(value)[:40]
        elif key in ("communication_preference", "work_style_preference", "risk_appetite"):
            allowed = {
                "communication_preference": {"高频沟通", "适度沟通", "偏独立"},
                "work_style_preference": {"独立推进", "团队协作", "跨部门协调", "混合"},
                "risk_appetite": {"保守", "平衡", "进取"},
            }[key]
            if str(value or "").strip() in allowed:
                result[key] = str(value).strip()
        elif key == "value_priorities" and isinstance(value, list):
            values = [str(item).strip() for item in value]
            if len(values) == 4 and len(set(values)) == 4 and set(values) == {"收入", "成长", "自由", "稳定"}:
                result[key] = values
        elif key == "languages" and isinstance(value, dict):
            result[key] = {str(name)[:20]: str(level)[:80]
                           for name, level in list(value.items())[:8] if str(name).strip()}
    return result


def rule_parse(text):
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    result = {
        "positions": [word for word in ROLE_WORDS if word.lower() in text.lower()],
        "locations": [word for word in CITY_WORDS if word in text],
        "company_natures": [word for word in NATURE_WORDS if word in text],
    }
    explicit_booleans = (
        ("worklife_priority", True, r"少加班|不加班|工作生活平衡|生活平衡|wlb|轻松一些"),
        ("benefits_priority", True, r"福利|待遇好|年假|补贴|六险|公积金"),
        ("avoid_overtime", True, r"少加班|不加班|拒绝加班|加班少|不卷"),
        ("avoid_overtime", False, r"接受(?:加班|高压|快节奏)|可以(?:加班|承受压力)"),
        ("remote_preference", True, r"远程|居家办公|混合办公"),
        ("travel_willing", False, r"不(?:能|愿|接受).{0,3}出差"),
        ("travel_willing", True, r"愿意出差|接受出差|可以出差"),
        ("overseas_willing", True, r"海外|出海|新加坡|境外"),
        ("outdoor_willing", False, r"不接受.{0,4}户外|不要.{0,4}户外|拒绝.{0,4}户外"),
        ("growth_priority", True, r"看重成长|重视成长|成长空间"),
        ("income_priority", True, r"看重收入|重视收入|收入优先|薪资优先"),
    )
    for key, value, pattern in explicit_booleans:
        if re.search(pattern, text, re.I):
            result[key] = value
    if re.search(r"不想做体制内|不考虑体制内|排除体制内", text):
        result["exclude_company_natures"] = ["党政机关", "事业单位"]
    companies = re.findall(r"(?:只看|想看|关注|喜欢)\s*([\u4e00-\u9fffA-Za-z0-9·（）()]{2,24}?)(?:公司|的岗位|岗位)", text)
    if companies:
        result["companies"] = companies
    excluded = re.findall(r"(?:不要|排除|不考虑|不喜欢)\s*([^，。；;]{2,20})", text)
    if excluded:
        cleaned = [re.sub(r"^(?:给我)?推荐", "", value).strip() for value in excluded]
        result["exclude_keywords"] = cleaned
        result["exclude_positions"] = [value for value in cleaned
                                       if re.search(r"开发|销售|户外|体制|岗位|工作", value)]
    salary = re.search(r"(?:月薪|薪资|待遇)[^\d]{0,5}(\d{1,3}\s*[kK万]?(?:\s*[-–—到至]\s*\d{1,3}\s*[kK万]?)?)", text)
    if salary:
        result["salary_hint"] = salary.group(1)
        amount = salary.group(1).lower().replace(" ", "")
        first = re.match(r"(\d{1,3})([k万]?)", amount)
        if first:
            result["salary_floor"] = int(first.group(1)) * (
                10000 if first.group(2) == "万" else 1000 if first.group(2) == "k" else 1)
    elif re.search(r"月薪.{0,4}(?:过万|一万以上|至少一万)", text):
        result["salary_hint"] = "10000+"
        result["salary_floor"] = 10000
    language = re.search(r"(英语|日语|法语|德语|西班牙语)\s*(一般|熟练|流利|母语|基础)", text)
    if language:
        result["languages"] = {language.group(1): language.group(2) + "（用户自述）"}
    communication_patterns = (
        ("高频沟通", r"高频沟通|喜欢.{0,4}(?:沟通|交流)|人与技术结合"),
        ("适度沟通", r"适度沟通|沟通.{0,3}适中"),
        ("偏独立", r"偏独立|独立工作|减少沟通|不喜欢.{0,3}沟通"),
    )
    for value, pattern in communication_patterns:
        if re.search(pattern, text, re.I):
            result["communication_preference"] = value
            break
    work_style_patterns = (
        ("混合", r"独立.{0,6}(?:团队|协作)|团队.{0,6}独立|混合工作方式"),
        ("跨部门协调", r"跨部门|多方协调|协调资源"),
        ("团队协作", r"团队协作|团队合作|喜欢团队"),
        ("独立推进", r"独立推进|独立负责|独立完成"),
    )
    for value, pattern in work_style_patterns:
        if re.search(pattern, text, re.I):
            result["work_style_preference"] = value
            break
    ordered_values = re.search(
        r"(?:价值|优先级|最看重|排序)[^。；;]{0,12}(收入|成长|自由|稳定)\s*[>＞、,，/]\s*"
        r"(收入|成长|自由|稳定)\s*[>＞、,，/]\s*(收入|成长|自由|稳定)\s*[>＞、,，/]\s*"
        r"(收入|成长|自由|稳定)", text)
    if ordered_values and len(set(ordered_values.groups())) == 4:
        result["value_priorities"] = list(ordered_values.groups())
    elif (re.search(r"高成长|重视成长|成长优先", text)
          and re.search(r"高收入|重视收入|收入优先", text)
          and re.search(r"自由|灵活", text)):
        growth_index = min((text.find(token) for token in ("高成长", "重视成长", "成长优先")
                            if token in text), default=len(text))
        income_index = min((text.find(token) for token in ("高收入", "重视收入", "收入优先")
                            if token in text), default=len(text))
        leading = ["成长", "收入"] if growth_index <= income_index else ["收入", "成长"]
        result["value_priorities"] = leading + ["自由", "稳定"]
    if re.search(r"平衡偏进取|稳中求进|可以承担.{0,4}风险", text):
        result["risk_appetite"] = "进取"
    elif re.search(r"风险偏好.{0,4}保守|不愿冒险|求稳", text):
        result["risk_appetite"] = "保守"
    elif re.search(r"风险偏好.{0,4}平衡|风险与机会.{0,4}平衡", text):
        result["risk_appetite"] = "平衡"
    degree = re.search(r"(博士|硕士|本科|大专)(?:学历|毕业)?", text)
    if degree:
        result["degree"] = degree.group(1)
    actual = re.search(r"(?:实际|已经|已于)?\s*(20\d{2}-\d{2}-\d{2})\s*毕业", text)
    expected = re.search(r"(?:预计|计划)\s*(?:于)?\s*(20\d{2}-\d{2}-\d{2})\s*毕业", text)
    if actual:
        result["graduation_status"] = "graduated"
        result["actual_graduation_date"] = actual.group(1)
    elif expected:
        result["graduation_status"] = "studying"
        result["expected_graduation_date"] = expected.group(1)
    return validate(result)


def _model_parse(text):
    if not config.DEEPSEEK_API_KEY:
        return None
    body = {
        "model": config.DEEPSEEK_MODEL_FAST,
        "messages": [
            {"role": "system", "content": (
                "把中国求职者的自然语言要求转成 JSON。仅允许键 positions,companies,locations,"
                "industries,company_natures,exclude_positions,exclude_company_natures,exclude_keywords,skills,"
                "worklife_priority,benefits_priority,avoid_overtime,remote_preference,salary_hint,salary_floor,"
                "travel_willing,overseas_willing,outdoor_willing,growth_priority,income_priority,languages,degree,"
                "graduation_status,actual_graduation_date,expected_graduation_date。数组只复制用户明确表达的词；布尔值必须有明确证据。"
                "可选人格字段 communication_preference(高频沟通/适度沟通/偏独立),"
                "work_style_preference(独立推进/团队协作/跨部门协调/混合),"
                "value_priorities(收入/成长/自由/稳定的完整无重复排序),risk_appetite(保守/平衡/进取)。"
                "不要推断敏感信息，不要输出解释。"
            )},
            {"role": "user", "content": str(text or "")[:3000]},
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0,
        "max_tokens": 500,
    }
    request = urllib.request.Request(
        config.DEEPSEEK_BASE + "/chat/completions",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + config.DEEPSEEK_API_KEY},
    )
    try:
        with urllib.request.urlopen(request, timeout=12) as response:
            payload = json.loads(response.read().decode("utf-8"))
        return validate(json.loads(payload["choices"][0]["message"]["content"]))
    except Exception:
        return None


def merge(previous, current):
    previous = validate(previous)
    current = validate(current)
    result = dict(previous)
    for key, value in current.items():
        if key in LIST_KEYS:
            result[key] = _unique((result.get(key) or []) + value)
        else:
            result[key] = value
    return result


def parse(text, previous=None):
    parsed = _model_parse(text)
    mode = "deepseek" if parsed is not None else "rule"
    parsed = parsed if parsed is not None else rule_parse(text)
    structured = merge(previous or {}, parsed)
    filters = {}
    if parsed.get("positions"):
        filters["position"] = parsed["positions"][0]
    if parsed.get("companies"):
        filters["company"] = parsed["companies"][0]
    if parsed.get("locations"):
        filters["location"] = parsed["locations"][0]
    signals = []
    if parsed.get("worklife_priority"): signals.append("更重视工作生活平衡")
    if parsed.get("benefits_priority"): signals.append("更重视福利待遇")
    if parsed.get("avoid_overtime"): signals.append("希望减少加班")
    if parsed.get("remote_preference"): signals.append("偏好远程或混合办公")
    signals.extend(parsed.get("positions") or [])
    signals.extend(parsed.get("locations") or [])
    profile_patch = {}
    mapping = {"positions": "intent_positions", "industries": "intent_industries",
               "locations": "intent_cities", "exclude_positions": "excluded_positions",
               "salary_floor": "salary_floor", "travel_willing": "accept_travel",
               "languages": "languages", "degree": "degree",
               "graduation_status": "graduation_status",
               "actual_graduation_date": "actual_graduation_date",
               "expected_graduation_date": "expected_graduation_date"}
    mapping.update({"communication_preference": "communication_preference",
                    "work_style_preference": "work_style_preference",
                    "value_priorities": "value_priorities",
                    "risk_appetite": "risk_appetite"})
    for source, target in mapping.items():
        if source in parsed:
            profile_patch[target] = parsed[source]
    labels = {"intent_positions": "目标岗位", "intent_industries": "行业偏好",
              "intent_cities": "地点偏好", "excluded_positions": "不接受岗位",
              "salary_floor": "月薪底线", "accept_travel": "出差意愿",
              "languages": "语言能力", "degree": "学历", "graduation_status": "毕业状态",
              "actual_graduation_date": "实际毕业日期", "expected_graduation_date": "预计毕业日期"}
    labels.update({"communication_preference": "沟通偏好",
                   "work_style_preference": "工作方式偏好",
                   "value_priorities": "价值优先级",
                   "risk_appetite": "风险偏好"})
    changes = [{"field": key, "label": labels.get(key, key), "value": value,
                "source": ("ai_inferred" if key in {"communication_preference", "work_style_preference",
                                                      "value_priorities", "risk_appetite"} else "user_explicit"),
                "confidence": (0.8 if key in {"communication_preference", "work_style_preference",
                                               "value_priorities", "risk_appetite"} else 1.0),
                "requiresConfirmation": True}
               for key, value in profile_patch.items()]
    assistant = ("我理解为：" + "、".join(signals[:8]) + "。") if signals else "我提取到了一些偏好，请先检查准备调整的字段。"
    assistant += " 请确认下面的调整；确认前不会覆盖画像或改变推荐。"
    if any(parsed.get(key) for key in ("worklife_priority", "benefits_priority", "avoid_overtime")):
        assistant += " 企业风评只在存在可核验证据时参与排序；证据不足时不会把传闻当事实。"
    proposal = {"preferencePatch": parsed, "structured": structured,
                "profilePatch": profile_patch, "changes": changes}
    return {"mode": mode, "parsed": parsed, "structured": structured,
            "filters": filters, "assistant": assistant, "proposal": proposal,
            "confirmationRequired": True}
