"""Persistent, field-level governance facts and deterministic reuse rules.

The fact layer is deliberately independent from the public-quality ledger.  A
company can have a confirmed industry while its headquarters is still pending;
one unresolved field must never invalidate the other facts.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata

from company_organization_contract import ENTERPRISE_NATURES


RULE_VERSION = "governance-fact-v1"
COMPANY_FIELDS = (
    "company_name",
    "industry",
    "enterprise_nature",
    "hq_location",
)
JOB_FIELDS = ("job_work_location",)
ALL_FIELDS = COMPANY_FIELDS + JOB_FIELDS
FIELD_SUBJECT = {
    "company_name": "company",
    "industry": "company",
    "enterprise_nature": "company",
    "hq_location": "company",
    "job_work_location": "job",
}
STATUS_CONFIRMED = "CONFIRMED"
STATUS_PENDING = "PENDING_REVIEW"
STATUS_CONFLICT = "CONFLICT"
STATUS_UNRESOLVED = "UNRESOLVED"
VALID_STATUSES = (STATUS_CONFIRMED, STATUS_PENDING, STATUS_CONFLICT, STATUS_UNRESOLVED)
INDUSTRY_PENDING_LABEL = "所属行业待确认"
ENTERPRISE_NATURE_PENDING_LABEL = "企业性质待确认"
JOB_LOCATION_PENDING_LABEL = "工作地点待确认"
INDUSTRY_TAXONOMY = (
    "互联网/软件", "人工智能", "金融/银行", "教育", "医药/医疗", "制造业",
    "能源/化工", "汽车/交通", "零售/消费", "房地产/建筑", "传媒/游戏",
    "专业服务", "科研/公共服务", "其他",
)

REUSE_EXISTING_GOVERNANCE = "REUSE_EXISTING_GOVERNANCE"
NEW_ENTITY = "NEW_ENTITY"
NEW_UNRESOLVED_FIELD = "NEW_UNRESOLVED_FIELD"
MATERIAL_EVIDENCE_CHANGED = "MATERIAL_EVIDENCE_CHANGED"
CONFLICT_DETECTED = "CONFLICT_DETECTED"

FIELD_STATUS_NAMES = {
    "company_name": "company_name_status",
    "industry": "industry_status",
    "enterprise_nature": "enterprise_nature_status",
    "hq_location": "hq_location_status",
    "job_work_location": "job_work_location_status",
}

_INDUSTRY_ALIASES = {
    "互联网": "互联网/软件",
    "互联网软件": "互联网/软件",
    "软件": "互联网/软件",
    "人工智能": "人工智能",
    "ai": "人工智能",
    "金融": "金融",
    "银行": "金融/银行",
    "教育": "教育",
    "医药": "医药/医疗",
    "医疗": "医药/医疗",
}
_LOCATION_SPLIT = re.compile(r"[,，、/|｜;；\n]+")


def clean_text(value) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(value or ""))).strip()


def normalize_company_name(value) -> str:
    return clean_text(value)


def normalize_industry(value) -> str:
    text = clean_text(value)
    if not text:
        return ""
    key = re.sub(r"[\s/／|｜,，;；]+", "", text).casefold()
    return _INDUSTRY_ALIASES.get(key, text)


def normalize_enterprise_nature(value) -> str:
    text = clean_text(value)
    if not text:
        return ""
    aliases = {
        "中央企业": "央企", "国企": "其他国有企业", "国有企业": "其他国有企业",
        "民企": "民营企业", "私营企业": "民营企业", "外商独资企业": "外商独资",
        "中外合资企业": "中外合资", "政府机构": "政府或公共机构",
    }
    text = aliases.get(text, text)
    return text if text in ENTERPRISE_NATURES else text


def normalize_location(value) -> str:
    """Return a deterministic, display-safe location value.

    Multiple locations are retained in a stable order; no location is inferred
    from a company name or from an unrelated job record.
    """
    values = []
    for item in _LOCATION_SPLIT.split(clean_text(value)):
        item = clean_text(item)
        if item and item not in values:
            values.append(item)
    return "、".join(values)


def normalize_field(field_name: str, value) -> str:
    if field_name == "company_name":
        return normalize_company_name(value)
    if field_name == "industry":
        return normalize_industry(value)
    if field_name == "enterprise_nature":
        return normalize_enterprise_nature(value)
    if field_name in ("hq_location", "job_work_location"):
        return normalize_location(value)
    raise ValueError(f"unknown governance field: {field_name}")


def evidence_hash(source_type, source_ref, evidence) -> str:
    payload = {
        "source_type": clean_text(source_type),
        "source_ref": clean_text(source_ref),
        "evidence": evidence if isinstance(evidence, (dict, list)) else clean_text(evidence),
    }
    return hashlib.sha256(json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str
    ).encode("utf-8")).hexdigest()


def stable_fact_id(subject_type, subject_id, field_name) -> str:
    raw = "\x1f".join((clean_text(subject_type), clean_text(subject_id), clean_text(field_name)))
    return "gf_" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def reuse_decision(*, subject_exists: bool, existing_status: str = "",
                   existing_value: str = "", existing_evidence_hash: str = "",
                   candidate_value: str = "", candidate_evidence_hash: str = "",
                   conflict: bool = False) -> str:
    """Classify whether a field needs governance work.

    Evidence identity is preferred over timestamps.  Re-running a daily scan
    with the same source evidence therefore reuses the existing fact.
    """
    if not subject_exists:
        return NEW_ENTITY
    if conflict:
        return CONFLICT_DETECTED
    if str(existing_status or "").upper() in (STATUS_PENDING, STATUS_UNRESOLVED):
        return NEW_UNRESOLVED_FIELD
    if candidate_evidence_hash and candidate_evidence_hash == existing_evidence_hash:
        return REUSE_EXISTING_GOVERNANCE
    if candidate_value and existing_value and candidate_value != existing_value:
        return MATERIAL_EVIDENCE_CHANGED
    if candidate_evidence_hash and candidate_evidence_hash != existing_evidence_hash:
        return MATERIAL_EVIDENCE_CHANGED
    return REUSE_EXISTING_GOVERNANCE


def status_for(value, *, conflict=False, review_required=False) -> str:
    if conflict:
        return STATUS_CONFLICT
    if review_required or not clean_text(value):
        return STATUS_PENDING
    return STATUS_CONFIRMED


def field_status_payload(facts: dict) -> dict:
    """Expose independent field statuses with no cross-field promotion."""
    return {
        FIELD_STATUS_NAMES[field]: str((facts.get(field) or {}).get("status") or STATUS_PENDING)
        for field in ALL_FIELDS
        if field in facts
    }
