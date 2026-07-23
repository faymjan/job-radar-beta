# -*- coding: utf-8 -*-
"""受约束的独立岗位 AI 提取。

模型只能从父招聘信息的岗位原文中复制职位和证据片段；任何无法在原文中
定位的输出都会被丢弃。这个模块只产生 candidate，不执行核验。
"""
import json
import re
import urllib.request

import config
import opening_normalization


EXTRACTION_VERSION = "opening-ai-v1"
MAX_SOURCE_CHARS = 6000
MAX_CANDIDATES = 40


def _json_content(value):
    text = str(value or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
        text = re.sub(r"\s*```$", "", text)
    return json.loads(text)


def validate_ai_output(content, record):
    """验证模型 JSON，并把每个岗位绑定到可复查的字符级原文证据。"""
    raw = str(record.get("position") or "").strip()[:MAX_SOURCE_CHARS]
    if not raw:
        return [], 0
    try:
        payload = _json_content(content)
    except (TypeError, ValueError, json.JSONDecodeError):
        return [], 1
    rows = payload.get("openings") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return [], 1

    candidates, rejected, seen = [], 0, set()
    for item in rows[:MAX_CANDIDATES]:
        if not isinstance(item, dict):
            rejected += 1
            continue
        position = str(item.get("position") or "").strip()
        quote = str(item.get("evidence_quote") or "").strip()
        normalized = opening_normalization.normalize_position(position)
        if not 2 <= len(position) <= 80 or not quote or quote not in raw:
            rejected += 1
            continue
        compact_position = re.sub(r"\s+", "", position).lower()
        compact_quote = re.sub(r"\s+", "", quote).lower()
        if compact_position not in compact_quote or normalized in seen:
            rejected += 1
            continue
        seen.add(normalized)
        start = raw.find(quote)
        try:
            model_confidence = float(item.get("confidence", 0.72))
        except (TypeError, ValueError):
            model_confidence = 0.72
        # 模型置信度只用于审核排序，不能越过人工核验。
        confidence = max(0.50, min(model_confidence, 0.85))
        candidates.append({
            "position": position,
            "normalized_position": normalized,
            "method": "ai_deepseek",
            "confidence": confidence,
            "evidence": {
                "field": "position",
                "source_text": raw,
                "quote": quote,
                "start": start,
                "end": start + len(quote),
            },
        })
    return candidates, rejected


def _default_transport(url, headers, body, timeout):
    req = urllib.request.Request(url, data=json.dumps(body, ensure_ascii=False).encode("utf-8"), method="POST")
    for key, value in headers.items():
        req.add_header(key, value)
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def extract_candidates(record, transport=None):
    """真实调用成功并通过证据校验才返回候选；缺密钥或失败时诚实降级。"""
    if transport is None and not config.DEEPSEEK_API_KEY:
        return {"mode": "unavailable", "candidates": [], "rejected": 0, "error": "ai_not_configured"}
    raw = str(record.get("position") or "").strip()[:MAX_SOURCE_CHARS]
    if not raw:
        return {"mode": "invalid_source", "candidates": [], "rejected": 0, "error": "empty_source"}
    prompt = {
        "task": "从招聘信息岗位原文中提取互相独立的具体岗位",
        "rules": [
            "只能复制原文已有内容，不得补写、改写或推测岗位",
            "每个 evidence_quote 必须是原文中连续出现的原样片段，并包含 position",
            "类别词或边界不清晰时不要输出",
            "输出 JSON 对象：{openings:[{position,evidence_quote,confidence}]}，没有可靠结果则 openings 为空数组",
        ],
        "company_context": str(record.get("company") or ""),
        "position_source_text": raw,
    }
    body = {
        # 只有规则无法安全拆分的模糊记录才进入此路径，使用质量模型换取边界准确性。
        "model": config.DEEPSEEK_MODEL_QUALITY,
        "messages": [
            {"role": "system", "content": "你是严格的招聘数据结构化器。只输出 JSON，不解释。"},
            {"role": "user", "content": json.dumps(prompt, ensure_ascii=False)},
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0,
        "max_tokens": 1800,
    }
    headers = {"Content-Type": "application/json"}
    if config.DEEPSEEK_API_KEY:
        headers["Authorization"] = "Bearer " + config.DEEPSEEK_API_KEY
    try:
        data = (transport or _default_transport)(config.DEEPSEEK_BASE + "/chat/completions", headers, body, 15)
        content = data["choices"][0]["message"]["content"]
        candidates, rejected = validate_ai_output(content, record)
        for candidate in candidates:
            candidate["opening_id"] = opening_normalization.opening_id(
                record.get("job_id", ""), candidate["normalized_position"])
        return {"mode": "deepseek", "candidates": candidates, "rejected": rejected, "error": None}
    except Exception:
        return {"mode": "failed", "candidates": [], "rejected": 0, "error": "ai_request_failed"}
