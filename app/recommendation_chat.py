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
    "positions", "companies", "locations", "company_natures", "exclude_keywords",
    "worklife_priority", "benefits_priority", "avoid_overtime", "remote_preference",
    "salary_hint",
}
LIST_KEYS = {"positions", "companies", "locations", "company_natures", "exclude_keywords"}
BOOL_KEYS = {"worklife_priority", "benefits_priority", "avoid_overtime", "remote_preference"}
ROLE_WORDS = (
    "AI产品经理", "海外产品经理", "产品经理", "商业分析师", "数据分析师", "数据工程师",
    "算法工程师", "后端工程师", "前端工程师", "软件工程师", "解决方案工程师",
    "解决方案顾问", "用户研究", "运营", "市场", "设计师", "管培生", "实习生",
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
        elif key == "salary_hint" and value:
            result[key] = str(value)[:40]
    return result


def rule_parse(text):
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    result = {
        "positions": [word for word in ROLE_WORDS if word.lower() in text.lower()],
        "locations": [word for word in CITY_WORDS if word in text],
        "company_natures": [word for word in NATURE_WORDS if word in text],
        "worklife_priority": bool(re.search(r"少加班|不加班|工作生活平衡|生活平衡|wlb|轻松一些", text, re.I)),
        "benefits_priority": bool(re.search(r"福利|待遇好|年假|补贴|六险|公积金", text, re.I)),
        "avoid_overtime": bool(re.search(r"少加班|不加班|拒绝加班|加班少|不卷", text, re.I)),
        "remote_preference": bool(re.search(r"远程|居家办公|混合办公", text, re.I)),
    }
    companies = re.findall(r"(?:只看|想看|关注|喜欢)\s*([\u4e00-\u9fffA-Za-z0-9·（）()]{2,24}?)(?:公司|的岗位|岗位)", text)
    if companies:
        result["companies"] = companies
    excluded = re.findall(r"(?:不要|排除|不考虑|不喜欢)\s*([^，。；;]{2,20})", text)
    if excluded:
        result["exclude_keywords"] = excluded
    salary = re.search(r"(?:月薪|薪资|待遇)[^\d]{0,5}(\d{1,3}\s*[kK万]?(?:\s*[-–—到至]\s*\d{1,3}\s*[kK万]?)?)", text)
    if salary:
        result["salary_hint"] = salary.group(1)
    return validate(result)


def _model_parse(text):
    if not config.DEEPSEEK_API_KEY:
        return None
    body = {
        "model": config.DEEPSEEK_MODEL_FAST,
        "messages": [
            {"role": "system", "content": (
                "把中国求职者的自然语言要求转成 JSON。仅允许键 positions,companies,locations,"
                "company_natures,exclude_keywords,worklife_priority,benefits_priority,avoid_overtime,"
                "remote_preference,salary_hint。数组只复制用户明确表达的词；布尔值必须有明确证据。"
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
    assistant = ("我已记住：" + "、".join(signals[:8]) + "。") if signals else "我还没有识别到明确条件，可以继续告诉我岗位、城市、公司类型或工作节奏偏好。"
    if any(parsed.get(key) for key in ("worklife_priority", "benefits_priority", "avoid_overtime")):
        assistant += " 企业风评只在存在可核验证据时参与排序；证据不足时不会把传闻当事实。"
    return {"mode": mode, "parsed": parsed, "structured": structured,
            "filters": filters, "assistant": assistant}
