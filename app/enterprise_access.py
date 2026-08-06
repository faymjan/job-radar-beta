"""Evidence-gated access policy for foreign-enterprise job content."""

from __future__ import annotations

import re


POLICY_VERSION = "foreign-enterprise-access-v1"
RULE_VERSION = "enterprise-nature-v1"
MIN_CONFIDENCE = 0.8
CANONICAL_FOREIGN_NATURES = frozenset({"外商独资", "中外合资", "其他外资企业"})
CANONICAL_EXPLICIT_STATUSES = frozenset({
    "MANUAL_CONFIRMED", "SAFE_NORMALIZED", "CONDITIONAL_NORMALIZED",
})

ENTERPRISE_NATURES = frozenset({
    "FOREIGN_ENTERPRISE",
    "STATE_OWNED_ENTERPRISE",
    "PRIVATE_ENTERPRISE",
    "JOINT_VENTURE",
    "GOVERNMENT_OR_PUBLIC_INSTITUTION",
    "NONPROFIT_OR_SOCIAL_ORGANIZATION",
    "OTHER",
    "UNKNOWN",
})

EVIDENCE_TYPES = frozenset({
    "SOURCE_EXPLICIT",
    "OFFICIAL_WEBSITE",
    "OFFICIAL_CAREERS_SITE",
    "VERIFIED_REGISTRY",
})

URL_REQUIRED_EVIDENCE_TYPES = frozenset({
    "OFFICIAL_WEBSITE",
    "OFFICIAL_CAREERS_SITE",
    "VERIFIED_REGISTRY",
})

FULL_CONTENT_FIELDS = frozenset({
    "requirements",
    "requirements_zh",
    "enriched_requirements",
    "description",
    "description_en",
    "description_zh",
    "duties",
    "responsibilities",
    "qualifications",
    "skills",
    "salary_text",
    "education_text",
    "experience_text",
    "apply_url",
    "apply_urls",
    "apply_instruction",
    "notice_url",
    "canonical_url",
    "canonical_official_url",
    "eligibility_evidence",
    "eligibility_reason",
    "capability_evidence",
    "preference_evidence",
    "action_suggestion",
    "reasons",
    "gaps",
    "overall_score",
    "career_score",
    "bg_score",
    "pref_score",
    "capability_fit",
    "preference_fit",
    "info_confidence",
    "rec_level",
    "daily_tier",
})


def normalize_nature(value):
    value = str(value or "").strip().upper()
    return value if value in ENTERPRISE_NATURES else "UNKNOWN"


def normalize_evidence_type(value):
    value = str(value or "").strip().upper()
    return value if value in EVIDENCE_TYPES else ""


def normalize_confidence(value):
    try:
        return max(0.0, min(float(value), 1.0))
    except (TypeError, ValueError):
        return 0.0


def is_http_url(value):
    return bool(re.match(r"^https?://[^\s]+$", str(value or "").strip(), re.I))


def has_clear_foreign_evidence(job):
    current_nature = normalize_nature(job.get("enterprise_nature"))
    legacy_nature = (job.get("enterprise_nature")
                     if current_nature == "FOREIGN_ENTERPRISE"
                     else job.get("legacy_enterprise_nature",
                                  job.get("enterprise_nature")))
    if normalize_nature(legacy_nature) != "FOREIGN_ENTERPRISE":
        return False
    evidence_type = normalize_evidence_type(
        job.get("enterprise_nature_evidence_type"))
    if not evidence_type:
        return False
    if not str(job.get("enterprise_nature_evidence_detail") or "").strip():
        return False
    if normalize_confidence(
            job.get("enterprise_nature_evidence_confidence")) < MIN_CONFIDENCE:
        return False
    if not str(job.get("enterprise_nature_evidence_captured_at") or "").strip():
        return False
    if not str(job.get("enterprise_nature_rule_version") or "").strip():
        return False
    if (evidence_type in URL_REQUIRED_EVIDENCE_TYPES
            and not is_http_url(job.get("enterprise_nature_evidence_url"))):
        return False
    return True


def normalize_storage_fields(payload, current=None):
    """Normalize explicit structured fields without inferring from free text."""
    payload = payload or {}
    current = current or {}

    def value(field, default=""):
        return payload.get(field) if field in payload else current.get(field, default)

    evidence_url = str(value("enterprise_nature_evidence_url") or "").strip()
    if evidence_url and not is_http_url(evidence_url):
        evidence_url = ""
    evidence_type = normalize_evidence_type(
        value("enterprise_nature_evidence_type")) or None
    return {
        "enterprise_nature": normalize_nature(
            value("enterprise_nature", "UNKNOWN")),
        # PostgreSQL constrains this nullable column to known evidence values.
        "enterprise_nature_evidence_type": evidence_type,
        "enterprise_nature_evidence_url": evidence_url,
        "enterprise_nature_evidence_detail": str(
            value("enterprise_nature_evidence_detail") or "").strip()[:1000],
        "enterprise_nature_evidence_captured_at": str(
            value("enterprise_nature_evidence_captured_at") or "").strip(),
        "enterprise_nature_evidence_confidence": normalize_confidence(
            value("enterprise_nature_evidence_confidence", 0)),
        "enterprise_nature_rule_version": str(
            value("enterprise_nature_rule_version", RULE_VERSION) or "").strip(),
    }


def effective_nature(job):
    canonical = str(job.get("enterprise_nature") or "").strip()
    status = str(job.get("enterprise_nature_status") or "").strip()
    if status in CANONICAL_EXPLICIT_STATUSES:
        return canonical or None
    if status and status not in CANONICAL_EXPLICIT_STATUSES:
        return None
    nature = normalize_nature(
        job.get("legacy_enterprise_nature", job.get("enterprise_nature")))
    if nature == "FOREIGN_ENTERPRISE" and not has_clear_foreign_evidence(job):
        return "UNKNOWN"
    return nature


def is_restricted(job):
    canonical = str(job.get("enterprise_nature") or "").strip()
    status = str(job.get("enterprise_nature_status") or "").strip()
    if status in CANONICAL_EXPLICIT_STATUSES:
        if canonical in CANONICAL_FOREIGN_NATURES:
            return True
    # Keep the older evidence-gated restriction as a fail-safe while v0026 is
    # the public classification authority. It can restrict content, but it
    # never supplies an exact enterprise-nature filter value.
    return has_clear_foreign_evidence(job)


def basic_summary(job):
    company = str(job.get("company") or "企业未公开").strip() or "企业未公开"
    position = str(job.get("position") or "岗位").strip() or "岗位"
    location = str(job.get("location") or "地点待确认").strip() or "地点待确认"
    summary = f"{company}正在招聘{position}，工作地点为{location}。"
    return summary[:240]


def redact_job(job, entitled=False):
    """Return one access-controlled response without changing catalog scope."""
    out = dict(job or {})
    restricted = is_restricted(out)
    out["enterprise_nature"] = effective_nature(out)
    full_content = bool(entitled or not restricted)
    out["content_access"] = {
        "policyVersion": POLICY_VERSION,
        "fullContent": full_content,
        "reason": ("foreign_enterprise_vip_required"
                   if restricted and not entitled else ""),
    }
    if restricted and not entitled:
        out["basic_summary"] = basic_summary(out)
        for field in FULL_CONTENT_FIELDS:
            if field in out:
                out[field] = None
    return out
