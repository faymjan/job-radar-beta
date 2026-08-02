"""Stable public data contracts shared by SQLite and PostgreSQL paths.

The module deliberately contains no database access.  It normalises facts at
the application boundary so the two backends produce the same JSON and status
values without leaking internal governance fields.
"""
from __future__ import annotations

import json
import re
import unicodedata

import location_terms as public_location_terms


LOCATION_TYPES = frozenset(("HEADQUARTERS", "REGISTERED_OFFICE"))
USER_DISPLAY_STATUSES = frozenset((
    "OPEN", "CLOSING_SOON", "STATUS_UNKNOWN", "NEEDS_INFORMATION",
    "QUALIFICATION_UNKNOWN", "EXPIRED", "CLOSED",
))
ELIGIBILITY_STATUSES = frozenset(("ELIGIBLE", "NOT_ELIGIBLE", "UNKNOWN"))
CONTRACT_VERSION = "beta-public-v1"
USER_DISPLAY_STATUS_VERSION = "job-display-v1"
GRADUATE_ELIGIBILITY_VERSION = "graduate-eligibility-v2"

_REGION_SPLIT = re.compile(r"[/、,，;；|｜\n]+")
_INTERNAL_OPTION_TOKEN = re.compile(
    r"(?<![A-Za-z0-9])opt[A-Za-z0-9]{6,}(?![A-Za-z0-9])")
_MISSING = frozenset((
    "", "未知", "未公开", "待确认", "待补充", "暂无", "无", "n/a", "na",
    "null", "none", "unknown", "全国", "远程", "remote", "全国/远程",
))

_LOCATION_ALIASES = {
    "北京市": "北京", "北京": "北京", "北京地区": "北京",
    "上海市": "上海", "上海": "上海", "上海地区": "上海",
    "广州市": "广州", "广州": "广州", "深圳市": "深圳", "深圳": "深圳",
    "杭州市": "杭州", "杭州": "杭州", "成都市": "成都", "成都": "成都",
    "全国各地": "全国", "全国地区": "全国", "全国": "全国",
    "全国/远程": "全国", "远程": "远程", "remote": "远程",
}
_KNOWN_PROVINCES = {province for province, _ in public_location_terms.LOCATION_GROUPS}
_KNOWN_CITIES = {
    city for _, cities in public_location_terms.LOCATION_GROUPS for city in cities
}
_PROVINCE_CANONICAL = {}
for _province in _KNOWN_PROVINCES:
    _PROVINCE_CANONICAL[_province] = _province
    for _suffix in ("省", "市", "自治区"):
        _alias = _province.removesuffix(_suffix)
        if _alias:
            _PROVINCE_CANONICAL[_alias] = _province
_KNOWN_LOCATION_TEXT = tuple(sorted(
    _KNOWN_PROVINCES | _KNOWN_CITIES | set(_PROVINCE_CANONICAL),
    key=lambda item: (-len(item), item),
))
_INTERNAL_LOCATION_TOKEN = re.compile(r"^opt[A-Za-z0-9]{6,}$", re.IGNORECASE)


def normalize_text(value: object) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize(
        "NFKC", str(value if value is not None else ""))).strip()


def sanitize_public_text(value: object) -> str:
    """Remove opaque spreadsheet option IDs from user-facing facts.

    Supported table providers encode select values as tokens such as
    ``optSmOjrzQ``.  Those tokens are lineage facts, not business values, and
    must never reach the public API.  Lowercase words beginning with ``opt``
    remain untouched so ordinary English text is not damaged.
    """
    text = normalize_text(value)

    def replace(match: re.Match[str]) -> str:
        suffix = match.group(0)[3:]
        if any(char.isupper() or char.isdigit() for char in suffix):
            return ""
        return match.group(0)

    text = _INTERNAL_OPTION_TOKEN.sub(replace, text)
    text = re.sub(r"(?:\s*[、,，;；|｜/]\s*){2,}", "、", text)
    return text.strip(" \t\r\n、,，;；|｜/")


def _values(value: object) -> list[object]:
    if value is None:
        return []
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return []
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            parsed = None
        if isinstance(parsed, (list, tuple, set)):
            return list(parsed)
        if isinstance(parsed, dict):
            return list(parsed.values())
        return _REGION_SPLIT.split(raw)
    if isinstance(value, (list, tuple, set)):
        return list(value)
    return [value]


def normalize_regions(value: object) -> list[str]:
    """Return deterministic recruitment/job regions, never a company address."""
    result = set()
    for item in _values(value):
        text = sanitize_public_text(item)
        for part in _REGION_SPLIT.split(text):
            part = normalize_text(part)
            if not part or part.casefold() in _MISSING:
                continue
            # Some spreadsheet cells concatenate cities with spaces.  Split
            # only on whitespace here; punctuation remains handled above.
            pieces = [piece for piece in re.split(r"\s+", part) if piece] or [part]
            for piece in pieces:
                if _INTERNAL_LOCATION_TOKEN.fullmatch(piece):
                    continue
                alias = normalize_location_alias(piece)
                if alias in _KNOWN_CITIES:
                    result.add(alias)
                    continue
                if alias in _PROVINCE_CANONICAL:
                    result.add(_PROVINCE_CANONICAL[alias])
                    continue
                city_alias = alias.removesuffix("市")
                if city_alias in _KNOWN_CITIES:
                    result.add(city_alias)
                    continue
                extracted = set()
                matched_texts = []
                for known in _KNOWN_LOCATION_TEXT:
                    if known in alias and not any(known in longer for longer in matched_texts):
                        canonical = _PROVINCE_CANONICAL.get(known, known)
                        canonical = normalize_location_alias(canonical)
                        if canonical in _KNOWN_CITIES or canonical in _KNOWN_PROVINCES:
                            extracted.add(canonical)
                            matched_texts.append(known)
                result.update(extracted)
    return sorted(result, key=lambda item: (item.casefold(), item))


def normalize_location_alias(value: object) -> str:
    """Collapse common city/nation aliases without merging unrelated regions."""
    text = normalize_text(value)
    if not text:
        return ""
    return _LOCATION_ALIASES.get(text, _LOCATION_ALIASES.get(text.casefold(), text))


def normalize_location_list(value: object) -> list[str]:
    """Return a stable, de-duplicated list using the public location vocabulary."""
    return sorted({alias for alias in (normalize_location_alias(item) for item in _values(value)) if alias},
                  key=lambda item: (item.casefold(), item))


def verified_company_location(evidence: object) -> tuple[str, str, str]:
    """Read only reviewed HQ/registered-office evidence.

    Recruitment regions and job work locations are intentionally not accepted
    as company location evidence.
    """
    if isinstance(evidence, str):
        try:
            evidence = json.loads(evidence or "{}")
        except (TypeError, ValueError):
            evidence = {}
    evidence = evidence if isinstance(evidence, dict) else {}
    location = evidence.get("location")
    location = location if isinstance(location, dict) else {}
    kind = normalize_text(location.get("kind")).upper()
    value = normalize_text(location.get("value"))
    source = normalize_text(location.get("source"))
    if (not bool(location.get("verified")) or kind not in LOCATION_TYPES
            or not value or not source or value.casefold() in _MISSING):
        return "", "", ""
    return value, kind, source


def eligibility_status(audience_type: object, audience: str) -> str:
    audience_type = normalize_text(audience_type).upper() or "UNCERTAIN"
    audience = normalize_text(audience).upper()
    if audience_type in ("UNCERTAIN", "UNKNOWN", ""):
        return "UNKNOWN"
    if audience == "FRESH":
        return "ELIGIBLE" if audience_type in (
            "FRESH_GRADUATE_ONLY", "FRESH_AND_PREVIOUS", "GRADUATE_YEAR_RANGE",
        ) else "NOT_ELIGIBLE"
    if audience == "PREVIOUS":
        return "ELIGIBLE" if audience_type in (
            "PREVIOUS_GRADUATE_ONLY", "FRESH_AND_PREVIOUS", "GRADUATE_YEAR_RANGE",
            "EARLY_CAREER",
        ) else "NOT_ELIGIBLE"
    if audience == "CURRENT_STUDENT":
        return "ELIGIBLE" if audience_type == "CURRENT_STUDENT_ONLY" else "NOT_ELIGIBLE"
    return "UNKNOWN"


def classify_eligibility_statuses(audience_type: object) -> dict[str, str]:
    """Map the legacy audience enum to explicit V2 three-state fields."""
    return {
        "fresh_graduate_status": eligibility_status(audience_type, "FRESH"),
        "previous_graduate_status": eligibility_status(audience_type, "PREVIOUS"),
        "current_student_status": eligibility_status(audience_type, "CURRENT_STUDENT"),
    }


def compute_user_display_status(job: dict, audience_type: object = "UNCERTAIN") -> str:
    """Choose one user-facing status without hiding the underlying job.

    Explicit closure wins, followed by an unknown deadline, missing public job
    facts, and unknown qualification.  These statuses affect sorting/labels;
    they are not visibility filters.
    """
    deadline = normalize_text(job.get("deadline_status") or "UNKNOWN").upper()
    if deadline == "OFFICIAL_CLOSED":
        return "CLOSED"
    if deadline == "EXPIRED":
        return "EXPIRED"
    if deadline == "UNKNOWN":
        return "STATUS_UNKNOWN"
    missing = any(not normalize_text(job.get(field)) for field in (
        "company", "position", "location", "requirements", "apply_url"))
    if missing or normalize_text(job.get("company")) == "企业未公开":
        return "NEEDS_INFORMATION"
    if eligibility_status(audience_type, "FRESH") == "UNKNOWN":
        return "QUALIFICATION_UNKNOWN"
    if deadline in ("CLOSING_SOON", "DUE_TODAY"):
        return "CLOSING_SOON"
    return "OPEN"
