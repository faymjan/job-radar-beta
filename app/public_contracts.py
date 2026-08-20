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
import public_references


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

# Subject names are a stricter contract than free-form job facts.  Source
# providers commonly store select values as opaque identifiers and those
# identifiers must remain provenance-only.  Keep this rule here so company
# list, job list, detail and watch serializers cannot drift apart.
_PUBLIC_SUBJECT_PENDING = {
    "canonical": "规范主体待确认",
    "company": "公司名称待确认",
    "job_display": "岗位展示主体待确认",
    "source": "来源主体待确认",
    "recruiting_organization": "招聘组织待确认",
    "alias": "公司名称待确认",
}
_SUBJECT_PLACEHOLDERS = frozenset({
    "", "企业未公开", "公司未公开", "未公开", "待确认", "待补充", "暂无",
    "未知", "unknown", "undefined", "none", "null", "n/a", "na",
    "unknown company", "unnamed", "company", "test company", "demo company",
}) | frozenset(_PUBLIC_SUBJECT_PENDING.values())
_SUBJECT_UUID = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)
_SUBJECT_UUID_TOKEN = re.compile(
    r"(?<![0-9a-f])[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-"
    r"[0-9a-f]{4}-[0-9a-f]{12}(?![0-9a-f])",
    re.IGNORECASE,
)
_SUBJECT_HEX_HASH = re.compile(r"^(?:[0-9a-f]{24,128}|(?:sha1|sha256|md5):[0-9a-f]+)$", re.I)
_SUBJECT_NUMERIC_IDENTIFIER = re.compile(r"^\d+$")
_SUBJECT_URL = re.compile(r"^https?://", re.I)
_SUBJECT_INTERNAL_EXACT = frozenset({
    "company_key", "employer_id", "employer_entity_id", "canonical_employer_id",
    "source_id", "source_record_id", "source_record_key", "opening_id",
    "canonical_job_id", "job_id", "record_id", "row_id", "option_id", "hash",
})
_SUBJECT_ID_TOKEN = re.compile(
    r"(?<![A-Za-z0-9])(?:"
    r"opt(?:[_:-][A-Za-z0-9][A-Za-z0-9._:-]*|[A-Z0-9][A-Za-z0-9._:-]{2,})|"
    r"(?:co|org|j|job|root|op|cj|srcjob|source_record|source|opening|company_key|"
    r"employer_entity_id|canonical_employer_id|source_id|opening_id|"
    r"table|record|row|option|rec|tbl|fld|view|app|doc)"
    r"[_:-][A-Za-z0-9][A-Za-z0-9._:-]*|"
    r"(?:rec|tbl|fld|view|app|doc)[A-Za-z0-9]{8,}"
    r")(?![A-Za-z0-9])",
    re.IGNORECASE,
)


def _provider_token_is_opaque(token: str) -> bool:
    """Avoid classifying ordinary words such as ``Recruitment`` as IDs."""
    folded = str(token or "").casefold()
    for prefix in ("rec", "tbl", "fld", "view", "app", "doc", "opt"):
        if folded.startswith(prefix) and len(token) > len(prefix):
            suffix = str(token)[len(prefix):]
            if suffix.isalpha() and suffix.islower():
                return False
    return True


def normalize_text(value: object) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize(
        "NFKC", str(value if value is not None else ""))).strip()


def is_internal_identifier_like(value: object) -> bool:
    """Return whether a value is an opaque lineage/key token, not a name.

    This is intentionally conservative for public display: exact field/key
    labels, provider option IDs, UUIDs, hashes and structured ``co_``/``org_``
    style tokens are never promoted to a company or organization name.
    """
    text = normalize_text(value)
    if not text:
        return False
    folded = text.casefold()
    return bool(
        folded in _SUBJECT_INTERNAL_EXACT
        or _SUBJECT_UUID.fullmatch(text)
        or (text.startswith("$") and _SUBJECT_UUID.fullmatch(text[1:]))
        or _SUBJECT_HEX_HASH.fullmatch(text)
        or any(_provider_token_is_opaque(match.group(0))
               for match in _SUBJECT_ID_TOKEN.finditer(text))
    )


def public_subject_rejection_reasons(value: object, provenance=None) -> list[str]:
    """Return deterministic reasons a subject value cannot be shown publicly."""
    text = normalize_text(value)
    folded = text.casefold()
    reasons = []
    if folded in _SUBJECT_PLACEHOLDERS:
        reasons.append("SUBJECT_EMPTY_OR_PLACEHOLDER")
    if text.startswith("$") and _SUBJECT_UUID.fullmatch(text[1:]):
        reasons.append("SUBJECT_UUID")
    if _SUBJECT_UUID.fullmatch(text):
        reasons.append("SUBJECT_UUID")
    if _SUBJECT_HEX_HASH.fullmatch(text):
        reasons.append("SUBJECT_HASH")
    if _SUBJECT_NUMERIC_IDENTIFIER.fullmatch(text):
        reasons.append("SUBJECT_NUMERIC_IDENTIFIER")
    if _SUBJECT_URL.match(text):
        reasons.append("SUBJECT_URL")
    if is_internal_identifier_like(text):
        reasons.append("SUBJECT_INTERNAL_IDENTIFIER")
    provenance = provenance if isinstance(provenance, dict) else {}
    internal_values = {
        normalize_text(provenance.get(key))
        for key in ("employer_id", "canonical_employer_id", "recruiting_organization_id",
                    "source_record_id", "opening_id", "root_job_id", "job_id",
                    "canonical_job_id", "source_id")
        if normalize_text(provenance.get(key))
    }
    if text in internal_values:
        reasons.append("SUBJECT_PROVENANCE_IDENTIFIER")
    return sorted(set(reasons))


def extract_internal_subject_tokens(value: object) -> list[str]:
    """Extract opaque identifier tokens for audit evidence, without rewriting."""
    text = normalize_text(value)
    tokens = {match.group(0) for match in _SUBJECT_ID_TOKEN.finditer(text)
              if _provider_token_is_opaque(match.group(0))}
    if _SUBJECT_UUID.fullmatch(text) or _SUBJECT_HEX_HASH.fullmatch(text):
        tokens.add(text)
    return sorted(tokens)


def validate_public_subject_name(value: object, provenance=None,
                                 field_type="source", mapped_label=None) -> dict:
    """Validate one public subject and return its safe display contract.

    ``raw_value`` is deliberately returned for audit callers, while public
    serializers should use only ``display_value``.  A mapped label is accepted
    only after it passes the same validation with the raw identifier removed
    from provenance; callers are responsible for proving that the mapping is
    unique and authoritative.
    """
    field_type = field_type if field_type in _PUBLIC_SUBJECT_PENDING else "source"
    raw_value = normalize_text(value)
    pending_value = _PUBLIC_SUBJECT_PENDING[field_type]
    if raw_value in _PUBLIC_SUBJECT_PENDING.values():
        if raw_value == pending_value:
            return {
                "is_public_safe": True,
                "display_value": pending_value,
                "status": "PENDING_REVIEW",
                "rejection_reason": "",
                "raw_value": raw_value,
            }
        return {
            "is_public_safe": False,
            "display_value": pending_value,
            "status": "PENDING_REVIEW",
            "rejection_reason": "SUBJECT_CROSS_FIELD_PLACEHOLDER",
            "raw_value": raw_value,
        }
    label = normalize_text(mapped_label)
    if label:
        label_reasons = public_subject_rejection_reasons(label, {})
        if not label_reasons:
            return {
                "is_public_safe": True,
                "display_value": label,
                "status": "MAPPED_LABEL",
                "rejection_reason": "",
                "raw_value": raw_value,
            }
    reasons = public_subject_rejection_reasons(raw_value, provenance)
    if reasons:
        return {
            "is_public_safe": False,
            "display_value": _PUBLIC_SUBJECT_PENDING[field_type],
            "status": "PENDING_REVIEW",
            "rejection_reason": ";".join(reasons),
            "raw_value": raw_value,
        }
    return {
        "is_public_safe": True,
        "display_value": raw_value,
        "status": "SAFE",
        "rejection_reason": "",
        "raw_value": raw_value,
    }


def public_subject_display(value: object, provenance=None,
                           field_type="source", mapped_label=None) -> str:
    """Return only the user-facing value for a subject field.

    Keep the complete validation result available to audit callers while
    making the safe display operation hard to bypass in small serializers
    such as filter options and verified-opening summaries.
    """
    return validate_public_subject_name(
        value, provenance, field_type, mapped_label=mapped_label
    )["display_value"]


def is_resolved_public_subject(result: dict) -> bool:
    """Whether a validated subject is real evidence usable by another field."""
    return bool(result.get("is_public_safe")
                and result.get("status") in ("SAFE", "MAPPED_LABEL"))


def sanitize_public_subject_option(item: dict) -> dict:
    """Sanitize a compact organization/company option without adding fields."""
    out = dict(item or {})
    context = {
        key: out.get(key)
        for key in (
            "canonical_employer_id", "recruiting_organization_id", "value",
            "employer_id", "company_key", "source_id",
        )
        if out.get(key)
    }
    field_types = {
        "label": "recruiting_organization",
        "recruiting_organization_name": "recruiting_organization",
        "canonical_employer_name": "canonical",
        "company": "company",
        "company_name": "company",
        "job_display_subject": "job_display",
        "source_display_subject": "source",
    }
    for key, field_type in field_types.items():
        if key in out:
            out[key] = public_subject_display(out.get(key), context, field_type)
    organization_id = (out.get("recruiting_organization_id")
                       or context.get("recruiting_organization_id")
                       or out.get("value"))
    company_id = (out.get("canonical_employer_id") or out.get("company_key")
                  or context.get("canonical_employer_id"))
    if organization_id:
        reference = public_references.public_reference(
            "organization", organization_id)
        if "value" in out:
            out["value"] = reference
        if "recruiting_organization_id" in out:
            out["recruiting_organization_id"] = reference
    if company_id:
        reference = public_references.public_reference("company", company_id)
        if "canonical_employer_id" in out:
            out["canonical_employer_id"] = reference
        if "company_key" in out:
            out["company_key"] = reference
    return out


def sanitize_public_summary(value: object, provenance=None,
                            fallback="公司主体名称待核验，公开招聘信息仍可查看。") -> str:
    """Prevent opaque identifiers embedded in generated public summaries."""
    text = normalize_text(value)
    if not text:
        return ""
    # Summary prose may contain a subject name rather than expose it as a
    # dedicated field.  Reject the whole derived summary when an opaque ID is
    # present; the raw evidence remains in its source tables.
    if (extract_internal_subject_tokens(text)
            or _SUBJECT_UUID_TOKEN.search(text)
            or re.search(r"\b(?:[0-9a-f]{24,128})\b", text, re.I)):
        return fallback
    return text


def is_public_display_subject(value: object, provenance=None) -> bool:
    """Boolean convenience guard for public subject fields."""
    return bool(validate_public_subject_name(value, provenance)["is_public_safe"])


def sanitize_public_subject_fields(item: dict, provenance=None) -> dict:
    """Apply the subject contract to a serialized job/company projection.

    This function never edits the input mapping or raw evidence.  It is safe
    to call at every API boundary, including projections assembled directly by
    SQL and application/watch responses that do not pass through a job query.
    """
    out = dict(item or {})
    context = dict(provenance or {})
    for key in ("canonical_employer_id", "recruiting_organization_id", "job_id",
                "parent_job_id", "root_job_id", "opening_id", "canonical_job_id",
                "source_record_id", "source_id"):
        if out.get(key) and key not in context:
            context[key] = out.get(key)

    company = validate_public_subject_name(out.get("company"), context, "company")
    if out.get("canonical_employer_id"):
        canonical = validate_public_subject_name(
            out.get("canonical_employer_name"), context, "canonical")
    else:
        # A natural source string is not a canonical employer identity.  Keep
        # the source value in its own field and make the canonical status
        # explicit until an entity mapping exists.
        canonical = validate_public_subject_name("", context, "canonical")
    source = validate_public_subject_name(
        out.get("source_display_subject"), context, "source")
    organization = validate_public_subject_name(
        out.get("recruiting_organization_name"), context, "recruiting_organization")
    job_subject = validate_public_subject_name(
        out.get("job_display_subject"), context, "job_display")

    out["company"] = company["display_value"]
    if "company_name" in out:
        company_name = validate_public_subject_name(
            out.get("company_name"), context, "company")
        out["company_name"] = company_name["display_value"]
    out["canonical_employer_name"] = canonical["display_value"]
    out["source_display_subject"] = source["display_value"]
    if is_resolved_public_subject(job_subject):
        out["job_display_subject"] = job_subject["display_value"]
    elif is_resolved_public_subject(organization):
        out["job_display_subject"] = organization["display_value"]
    elif is_resolved_public_subject(source):
        out["job_display_subject"] = source["display_value"]
    else:
        out["job_display_subject"] = _PUBLIC_SUBJECT_PENDING["job_display"]
    if "recruiting_organization_name" in out:
        # Preserve a field-specific pending label when an opaque organization
        # value was supplied. A genuinely absent relationship remains null so
        # callers can distinguish "未标注" from "待确认".
        out["recruiting_organization_name"] = (
            organization["display_value"]
            if organization["is_public_safe"] or organization["raw_value"]
            else None)
    aliases = out.get("aliases")
    if isinstance(aliases, (list, tuple)):
        out["aliases"] = [
            validate_public_subject_name(alias, context, "alias")["display_value"]
            for alias in aliases
            if validate_public_subject_name(alias, context, "alias")["is_public_safe"]
        ]
    return out


def publicize_record_identifiers(item: dict) -> dict:
    """Replace interaction IDs only at the final public HTTP boundary."""
    out = dict(item or {})
    reference_fields = {
        "job_id": "job",
        "parent_job_id": "job",
        "root_job_id": "job",
        "opening_id": "job",
        "canonical_job_id": "job",
        "hybrid_canonical_job_id": "job",
        "display_group_id": "job",
        "canonical_employer_id": "company",
        "company_key": "company",
        "recruiting_organization_id": "organization",
    }
    for key, kind in reference_fields.items():
        if out.get(key):
            out[key] = public_references.public_reference(kind, out[key])
    # Source lineage keys never have a public interaction purpose. Keep them
    # exclusively in governance responses instead of minting public aliases.
    for key in ("employer_id", "source_id", "source_record_id",
                "source_job_key", "job_key", "company_source_id",
                "raw_record_id", "assignment_id"):
        out.pop(key, None)
    return out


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
