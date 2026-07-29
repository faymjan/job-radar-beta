# -*- coding: utf-8 -*-
"""招聘信息→独立岗位候选的保守拆分器。

这个模块只产生 candidate，不会自动核验或改写父记录。
无法证明边界的文本宁可不拆，也不猜测岗位数。
"""
import hashlib
import re

EXTRACTION_VERSION = "opening-split-v10"

_ROLE_ENDINGS = re.compile(
    r"经理实习生|工程师|经理|管培生|培训生|研究员|分析师|设计师|"
    r"顾问|专员|助理|教师|老师|教员|教练|职员|人员|实习生|博士后|会计|律师|"
    r"研究岗|投研岗|管理岗|技术岗|业务岗|财务岗|审计岗|法务岗|"
    r"采购岗|行政岗|市场岗|岗位|职位|运营官|绽放生|检测师|管理员|辅助员|督导|"
    r"管理|事务|运维|协调员|协调|设计|开发|验证|方向"
)
_CONCAT_ROLE_ENDINGS = re.compile(
    r"工程师|经理|管培生|培训生|研究员|分析师|设计师|顾问|专员|助理|"
    r"教员|教练|人员|实习生|运营官|绽放生|检测师|管理员|辅助员|督导|业务岗|财务岗|市场岗|"
    r"管理|事务|运维|协调员|协调|设计|开发|验证|方向"
)
_PRIMARY_ROLE_ENDINGS = re.compile(
    r"经理实习生|工程师|经理|管培生|培训生|研究员|分析师|设计师|"
    r"顾问|专员|助理|教师|老师|教员|教练|职员|人员|实习生|博士后|会计|律师|"
    r"研究岗|投研岗|管理岗|技术岗|业务岗|财务岗|审计岗|法务岗|采购岗|行政岗|市场岗|"
    r"岗位|职位|运营官|绽放生|检测师|管理员|辅助员|督导|协调员"
)
_GENERIC_ROLE_ENDINGS = re.compile(r"管理|事务|运维|协调|设计|开发|验证|方向")
_ENGLISH_ROLE_NOUNS = re.compile(
    r"\b(?:accountant|administrator|admin|advisor|analyst|apprentice|assistant|"
    r"associate|consultant|coordinator|developer|director|engineer|executive|"
    r"intern|lead|manager|officer|operator|representative|researcher|scientist|"
    r"specialist|supervisor|support|technician|trader|trainee)\b",
    re.IGNORECASE,
)
_ENGLISH_NATURAL_LANGUAGE = re.compile(
    r"\b(?:we|you|your|our)\s+(?:are|will|can|should|must)|"
    r"\b(?:responsible\s+for|looking\s+for|apply\s+now|join\s+us)\b",
    re.IGNORECASE,
)
_ENGLISH_COLLECTION = re.compile(
    r"\b(?:multiple|various|several)\s+(?:roles?|positions?|openings?)\b|"
    r"\b(?:job\s+collection|talent\s+pool)\b",
    re.IGNORECASE,
)
_LEADING_LABEL = re.compile(r"^(?:招聘岗位|岗位|职位|招聘方向|方向)\s*[:：]\s*")
_STRONG_LIST_DELIMITERS = set("、;；|｜/／\n")
_LIST_DELIMITERS = _STRONG_LIST_DELIMITERS | set(",，")


def normalize_position(value):
    text = re.sub(r"\s+", " ", str(value or ""))
    return text.strip().strip(",，、;；").lower()


def _clean(value):
    value = _LEADING_LABEL.sub("", str(value or "").strip())
    value = re.sub(r"\s+", " ", value)
    return value.strip().strip("·•▪▫-— ").strip(",，、;；")


def _balanced_brackets(value):
    pairs = {"(": ")", "（": "）", "[": "]", "【": "】"}
    stack = []
    for char in str(value or ""):
        if char in pairs:
            stack.append(pairs[char])
        elif char in pairs.values():
            if not stack or stack.pop() != char:
                return False
    return not stack


def _split_outside_brackets(value, delimiters=None):
    """只在括号外切分，避免“职能岗（质量、产品、技术）”被截断。"""
    delimiters = _LIST_DELIMITERS if delimiters is None else set(delimiters)
    pairs = {"(": ")", "（": "）", "[": "]", "【": "】"}
    closing = set(pairs.values())
    stack, buffer, result = [], [], []
    for char in str(value or ""):
        if char in pairs:
            stack.append(pairs[char])
            buffer.append(char)
        elif char in closing:
            if stack and stack[-1] == char:
                stack.pop()
            buffer.append(char)
        elif char in delimiters and not stack:
            part = _clean("".join(buffer))
            if part:
                result.append(part)
            buffer = []
        else:
            buffer.append(char)
    part = _clean("".join(buffer))
    if part:
        result.append(part)
    return result


def _without_bracket_annotations(value):
    text = str(value or "")
    for pattern in (r"\([^()]{0,120}\)", r"（[^（）]{0,120}）",
                    r"\[[^\[\]]{0,120}\]", r"【[^【】]{0,120}】"):
        text = re.sub(pattern, " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _looks_like_english_role_atom(value):
    """Recognize a bounded English title, never a sentence or collection label."""
    text = _clean(value)
    if not 2 <= len(text) <= 100 or not _balanced_brackets(text):
        return False
    outside = _without_bracket_annotations(text)
    if not outside or not re.search(r"[A-Za-z]", outside):
        return False
    if re.search(r"[、,，;；|｜/／\n]", outside):
        return False
    if _ENGLISH_NATURAL_LANGUAGE.search(outside) or _ENGLISH_COLLECTION.search(outside):
        return False
    return bool(_ENGLISH_ROLE_NOUNS.search(outside))


def _looks_like_english_role(value):
    """Allow comma-qualified titles while rejecting independently titled lists."""
    text = _clean(value)
    if not text or not _balanced_brackets(text):
        return False
    strong_parts = _split_outside_brackets(text, _STRONG_LIST_DELIMITERS)
    if len(strong_parts) >= 2:
        return False
    comma_parts = _split_outside_brackets(text, set(",，"))
    flags = [_looks_like_english_role_atom(part) for part in comma_parts]
    if len(comma_parts) >= 2:
        # Exactly one titled segment plus bounded department/location qualifiers
        # is still one title: "Manager, Training" or "Campus, Client Associate".
        return sum(flags) == 1 and all(len(part) <= 60 for part in comma_parts)
    return bool(flags and flags[0])


def _looks_like_chinese_role_atom(value):
    text = _clean(value)
    outside = _without_bracket_annotations(text)
    if re.search(r"[、,，;；|｜/／\\\n]", outside):
        return False
    if outside.count("岗") >= 2 or outside.count("类") >= 2:
        return False
    spaced = [part for part in re.split(r"\s+", outside) if part]
    category_tokens = sum(bool(re.search(
        r"研发|技术|市场|销售|商务|运营|职能|产品|算法|财务|法务|采购|行政|供应链",
        part,
    )) for part in spaced)
    if len(spaced) >= 3 and category_tokens >= 2 and re.search(r"(?:方向|岗位|职位|岗)$", outside):
        return False
    primary = _PRIMARY_ROLE_ENDINGS.findall(outside)
    if primary:
        return len(primary) == 1 and bool(
            re.search(r"(?:" + _PRIMARY_ROLE_ENDINGS.pattern + r")(?:岗)?$", outside)
        )
    generic = _GENERIC_ROLE_ENDINGS.findall(outside)
    return len(generic) == 1 and bool(
        re.search(r"(?:" + _GENERIC_ROLE_ENDINGS.pattern + r")(?:岗)?$", outside)
    )


def _looks_like_role(value):
    text = _clean(value)
    if not 2 <= len(text) <= 80:
        return False
    if not _balanced_brackets(text):
        return False
    if text in {"客服", "在线客服", "售后客服"}:
        return True
    # 汇总标题仍然代表多个职位，不能因为末尾出现“岗/岗位”就被当作单岗位。
    if re.search(r"(?:\d+\s*个|若干|多个|多类|各类).{0,18}(?:岗|岗位|职位)(?:[（(][^）)]*[）)])?$", text):
        return False
    if re.search(r"(?:等|及其他|多个)(?:方向|岗位|职位|岗)(?:[（(][^）)]*[）)])?$", text):
        return False
    if re.search(r"(?:岗位|职位)(?:合集|汇总|一览)$|未明确(?:招聘)?岗位", text):
        return False
    if _looks_like_english_role(text):
        return True
    # 候选本身也必须是单一标题：括号内可以是学科/方向，
    # 但括号外不能再有列表分隔符，也不能出现多个职位后缀。
    comma_parts = _split_outside_brackets(text, set(",，"))
    if len(comma_parts) >= 2:
        flags = [_looks_like_chinese_role_atom(part) for part in comma_parts]
        # A role followed by one explicit channel/direction qualifier is one
        # opening, but two independently valid role segments remain a list.
        return flags[0] and sum(flags) == 1 and len(comma_parts) == 2
    return _looks_like_chinese_role_atom(text)


def is_single_position(value):
    """用户岗位库的最终质量门；只接收候选本身仍是单一职位的标题。"""
    return _looks_like_role(value)


def is_explicit_multi_position_scope(value):
    """识别旧基线中曾误算作单岗位、但实际公开了多个岗位方向的 56 条记录。

    这些记录不是“上游未公开”：原文已经给出了研发、市场、职能等可追溯岗位
    范围，只是边界不足以自动核验为独立岗位。它们应以“待细分招聘信息”保留
    在用户可见库中，不能重新冒充直接单岗位，也不能和真正未公开岗位混在一起。
    """
    if _looks_like_role(value):
        return False
    text = _clean(value)
    if not 2 <= len(text) <= 80 or not _balanced_brackets(text):
        return False
    if re.search(r"(?:\d+\s*个|若干|多个|多类|各类).{0,18}(?:岗|岗位|职位)(?:[（(][^）)]*[）)])?$", text):
        return False
    # 复现 2026-07-23 11:15 前已经进入全库统计的稳定边界，随后再用
    # 当前更严格的单岗位质量门把它们单独归为“待细分”，而不是删除。
    if re.search(r"(?:等|及其他|多个方向)(?:岗位|职位|岗)(?:[（(][^）)]*[）)])?$", text):
        return False
    if re.search(r"(?:岗位|职位)(?:合集|汇总|一览)$|未明确(?:招聘)?岗位", text):
        return False
    outside = re.sub(r"[（(][^（）()]{0,80}[）)]", "", text).strip()
    if re.search(r"[、,，;；|｜/\\\n]", outside):
        return False
    primary = _PRIMARY_ROLE_ENDINGS.findall(outside)
    if primary:
        return len(primary) == 1 and bool(
            re.search(r"(?:" + _PRIMARY_ROLE_ENDINGS.pattern + r")(?:岗)?$", outside)
        )
    generic = _GENERIC_ROLE_ENDINGS.findall(outside)
    return len(generic) == 1 and bool(
        re.search(r"(?:" + _GENERIC_ROLE_ENDINGS.pattern + r")(?:岗)?$", outside)
    )


def _with_evidence(raw, positions, method, confidence):
    out = []
    cursor = 0
    seen = set()
    for value in positions:
        position = _clean(value)
        norm = normalize_position(position)
        if not norm or norm in seen:
            continue
        seen.add(norm)
        start = raw.find(str(value), cursor)
        if start < 0:
            start = raw.find(position)
        if start < 0:
            start = 0
        end = start + len(str(value))
        cursor = max(cursor, end)
        out.append({
            "position": position,
            "normalized_position": norm,
            "method": method,
            "confidence": confidence,
            "evidence": {
                "field": "position",
                "source_text": raw,
                "quote": str(value).strip(),
                "start": start,
                "end": end,
            },
        })
    return out


def split_position_candidates(position, record_kind):
    """返回可追溯候选；边界不清晰则返回空列表。"""
    raw = str(position or "").strip()
    if not raw:
        return []
    if record_kind == "atomic" and _looks_like_role(raw):
        return _with_evidence(raw, [raw], "classified_atomic", 0.90)
    if record_kind not in ("collection", "unresolved"):
        return []

    strong_parts = _split_outside_brackets(raw, _STRONG_LIST_DELIMITERS)
    if 2 <= len(strong_parts) <= 30 and all(_looks_like_role(part) for part in strong_parts):
        return _with_evidence(raw, strong_parts, "delimiter_rule", 0.94)

    punctuation_parts = _split_outside_brackets(raw)
    if 2 <= len(punctuation_parts) <= 30 and all(_looks_like_role(part) for part in punctuation_parts):
        return _with_evidence(raw, punctuation_parts, "delimiter_rule", 0.94)

    if re.search(r"[,，]", raw) and _looks_like_role(raw):
        return _with_evidence(raw, [raw], "classified_qualified_atomic", 0.90)

    # English titles use whitespace inside one role. Once explicit delimiters
    # have been ruled out, accept the bounded title before applying the legacy
    # whitespace rules that recover delimiter-less Chinese spreadsheet lists.
    if _looks_like_english_role(raw):
        return _with_evidence(raw, [raw], "classified_english_atomic", 0.90)

    # 只有每个空白片段自身都像完整职位时才拆，
    # 因此“AI 产品经理”不会被误拆成 AI + 产品经理。
    whitespace_parts = [_clean(part) for part in re.split(r"\s+", raw) if _clean(part)]
    # 历史表格常把一个职位拆成“数字电路设计 工程师”两个单元。
    # 先把独立的职位后缀合回前一片段，避免把“设计”误当成一个完整岗位，
    # 又把后面所有岗位粘在一起。
    standalone_ending = re.compile(r"^(?:" + _CONCAT_ROLE_ENDINGS.pattern + r")$")
    repaired_parts = []
    for token in whitespace_parts:
        if standalone_ending.fullmatch(token) and repaired_parts:
            repaired_parts[-1] = _clean(repaired_parts[-1] + " " + token)
        else:
            repaired_parts.append(token)
    whitespace_parts = repaired_parts
    if 2 <= len(whitespace_parts) <= 30 and all(_looks_like_role(part) for part in whitespace_parts):
        return _with_evidence(raw, whitespace_parts, "whitespace_rule", 0.84)

    # 有些历史表格把“数智 AI岗”或“高性能材料研究 及技术服务岗”
    # 中间的空格保留了。按完整职位后缀逐步收口，而不是把每个空格都当边界。
    grouped, buffer = [], []
    for token in whitespace_parts:
        buffer.append(token)
        candidate = " ".join(buffer)
        if _looks_like_role(candidate):
            grouped.append(candidate)
            buffer = []
    if not buffer and 2 <= len(grouped) <= 30:
        return _with_evidence(raw, grouped, "grouped_whitespace_rule", 0.82)

    # 兼容“前端设计后端设计芯片验证软件开发”这类丢失分隔符的历史标题。
    # 仅在无括号、无空白，且多个完整职位后缀能覆盖全文时拆分。
    if not re.search(r"[\s()\uff08\uff09\[\]\u3010\u3011]", raw):
        parts = [match.group(0) for match in re.finditer(r".+?(?:" + _CONCAT_ROLE_ENDINGS.pattern + r")", raw)]
        if 2 <= len(parts) <= 20 and "".join(parts) == raw and all(len(part) >= 3 for part in parts):
            return _with_evidence(raw, parts, "concatenated_role_rule", 0.82)
    return []


def opening_id(parent_job_id, normalized_position):
    raw = f"{parent_job_id}\0{normalized_position}".encode("utf-8")
    return "op_" + hashlib.sha256(raw).hexdigest()[:28]


def candidates_for_record(record):
    candidates = split_position_candidates(record.get("position"), record.get("record_kind"))
    for candidate in candidates:
        candidate["opening_id"] = opening_id(record.get("job_id", ""), candidate["normalized_position"])
    return candidates
