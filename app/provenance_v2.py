"""Fail-closed, mode-specific provenance contracts for governance facts.

The contract deliberately distinguishes external research evidence from facts
derived from the source record, subject fields, or a versioned dictionary.
"""

from __future__ import annotations

import hashlib
import json
import re
from urllib.parse import parse_qsl, urlparse


CONTRACT_VERSION = "provenance-v2"
POLICY_VERSION = "jobradar-provenance-policy-2026-08-22"
MODES = frozenset({
    "EXTERNAL_URL",
    "SOURCE_RECORD_DERIVED",
    "SUBJECT_FIELD_DERIVED",
    "SUBJECT_FIELD_DERIVED_STRICT",
    "DETERMINISTIC_DICTIONARY",
})
SUBJECT_FIELD_EVIDENCE_TYPES = frozenset({
    "ENTITY_NAME_EXPLICIT_SECTOR",
    "LEGAL_ENTITY_CLUE:FINANCIAL_INSTITUTION",
    "ENTITY_NAME_PUBLIC_OR_RESEARCH",
    "PUBLIC_INSTITUTION_CLUE",
    "LEGAL_ENTITY_CLUE:SCHOOL+NAME",
})
STRICT_EVIDENCE_TYPES = frozenset({
    "ENTITY_NAME_EXPLICIT_GOVERNMENT",
    "PUBLIC_INSTITUTION_CLUE",
})
SOURCE_RECORD_EVIDENCE_TYPES = frozenset({
    "RAW_LOCATION_EXPLICIT_CITY",
    "RAW_LOCATION_NATIONWIDE",
    "RAW_LOCATION_PROVINCE_ONLY",
})
DICTIONARY_EVIDENCE_TYPES = frozenset({"KNOWN_COUNTY_REGION_MAPPING"})
SENSITIVE_QUERY_KEY = re.compile(
    r"(?:password|passwd|cookie|session|secret|token|smtp|api[_-]?key|authorization|credential)",
    re.IGNORECASE,
)


def clean(value) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def canonical_json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def sha256(value) -> str:
    if not isinstance(value, (bytes, bytearray)):
        value = canonical_json(value).encode("utf-8")
    return hashlib.sha256(value).hexdigest()


def valid_http_url(value) -> bool:
    text = clean(value)
    if not text:
        return False
    try:
        parsed = urlparse(text)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
            return False
        query_keys = (key for key, _ in parse_qsl(parsed.query, keep_blank_values=True))
        return not any(SENSITIVE_QUERY_KEY.search(key or "") for key in query_keys)
    except (TypeError, ValueError):
        return False


def _required(evidence, names, label, errors):
    for name in names:
        if not clean(evidence.get(name)):
            errors.append(f"{label}:missing_{name}")


def _is_sha256(value) -> bool:
    return bool(re.fullmatch(r"[0-9a-fA-F]{64}", clean(value)))


def _json_hash(value) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")
    ).hexdigest()


def _text_hash(value) -> str:
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()


def _provenance_hash(evidence, mode) -> str:
    payload = {
        "mode": mode,
        "key": clean(evidence.get("handoff_key")),
        "evidence_type": clean(evidence.get("evidence_type")),
        "source_field_name": clean(evidence.get("source_field_name")),
        "source_field_value": clean(evidence.get("source_field_value")),
        "raw_input": clean(evidence.get("raw_input")),
        "normalized_output": clean(evidence.get("normalized_output")),
        "evidence_input_hash": clean(evidence.get("evidence_input_hash")),
    }
    return _json_hash(payload)


def _validate_hash(value, expected, label, errors):
    if not _is_sha256(value):
        errors.append(f"{label}:invalid_sha256")
    elif expected is not None and value.lower() != expected.lower():
        errors.append(f"{label}:hash_mismatch")


def validate(evidence, *, subject_type, subject_id, field_name, label="evidence"):
    """Validate one evidence object against its selected provenance mode."""
    errors = []
    if not isinstance(evidence, dict):
        return [f"{label}:not_object"]
    mode = clean(evidence.get("provenance_mode")) or "EXTERNAL_URL"
    if mode not in MODES:
        return [f"{label}:invalid_provenance_mode={mode}"]
    if not clean(subject_id):
        errors.append(f"{label}:missing_subject_id")
    if not clean(field_name):
        errors.append(f"{label}:missing_field_name")
    if mode == "EXTERNAL_URL":
        if not valid_http_url(evidence.get("evidence_source_url")):
            errors.append(f"{label}:external_url_required")
        _required(evidence, ("evidence_type", "evidence_text", "handoff_key"), label, errors)
    elif mode == "SOURCE_RECORD_DERIVED":
        if clean(evidence.get("evidence_source_url")) and not valid_http_url(evidence.get("evidence_source_url")):
            errors.append(f"{label}:invalid_optional_url")
        _required(evidence, (
            "evidence_type", "evidence_text", "handoff_key", "source_record_ref",
            "source_field_name", "source_field_value", "evidence_input_hash", "provenance_hash",
        ), label, errors)
        if clean(evidence.get("evidence_type")) not in SOURCE_RECORD_EVIDENCE_TYPES:
            errors.append(f"{label}:invalid_source_record_evidence_type")
        if clean(evidence.get("source_field_name")) != "raw_location":
            errors.append(f"{label}:source_field_name_must_be_raw_location")
        _validate_hash(evidence.get("source_record_hash"), None, label + ":source_record_hash", errors)
        source_context = evidence.get("handoff_context")
        if isinstance(source_context, dict):
            source_evidence = source_context.get("source_evidence")
            try:
                source_evidence = json.loads(source_evidence) if source_evidence else source_context
            except (TypeError, ValueError):
                source_evidence = None
            if source_evidence is not None:
                _validate_hash(
                    evidence.get("source_record_hash"), _json_hash(source_evidence),
                    label + ":source_record_hash", errors,
                )
        source_record_hash = clean(evidence.get("source_record_hash"))
        expected_input = _text_hash(
            f"{clean(evidence.get('handoff_key'))}\x1f"
            f"{clean(evidence.get('source_field_value'))}\x1f{source_record_hash}"
        )
        _validate_hash(evidence.get("evidence_input_hash"), expected_input,
                       label + ":evidence_input_hash", errors)
        _validate_hash(evidence.get("provenance_hash"), _provenance_hash(evidence, mode),
                       label + ":provenance_hash", errors)
    elif mode == "SUBJECT_FIELD_DERIVED":
        if clean(evidence.get("evidence_source_url")) and not valid_http_url(evidence.get("evidence_source_url")):
            errors.append(f"{label}:invalid_optional_url")
        _required(evidence, (
            "evidence_type", "evidence_text", "handoff_key", "source_field_name",
            "source_field_value", "evidence_snapshot_json", "evidence_rule_id",
            "evidence_rule_version", "evidence_input_hash", "provenance_hash",
        ), label, errors)
        if clean(evidence.get("evidence_type")) not in SUBJECT_FIELD_EVIDENCE_TYPES:
            errors.append(f"{label}:non_whitelist_subject_field_evidence_type")
        if clean(evidence.get("source_field_name")) not in {"company_name", "legal_entity_clue"}:
            errors.append(f"{label}:invalid_subject_source_field")
        expected_input = _text_hash(
            f"{clean(evidence.get('handoff_key'))}\x1f"
            f"{clean(evidence.get('source_field_value'))}\x1f"
            f"{clean(evidence.get('evidence_type'))}"
        )
        _validate_hash(evidence.get("evidence_input_hash"), expected_input,
                       label + ":evidence_input_hash", errors)
        _validate_hash(evidence.get("provenance_hash"), _provenance_hash(evidence, mode),
                       label + ":provenance_hash", errors)
    elif mode == "SUBJECT_FIELD_DERIVED_STRICT":
        if clean(evidence.get("evidence_source_url")) and not valid_http_url(evidence.get("evidence_source_url")):
            errors.append(f"{label}:invalid_optional_url")
        _required(evidence, (
            "evidence_type", "evidence_text", "handoff_key", "source_field_name",
            "source_field_value", "matched_token", "evidence_snapshot_json",
            "evidence_rule_id", "evidence_rule_version", "evidence_input_hash",
            "provenance_hash",
        ), label, errors)
        if clean(evidence.get("evidence_type")) not in STRICT_EVIDENCE_TYPES:
            errors.append(f"{label}:non_whitelist_strict_evidence_type")
        if clean(evidence.get("matched_token")) and clean(evidence.get("matched_token")) not in clean(evidence.get("source_field_value")):
            errors.append(f"{label}:matched_token_not_in_subject_field")
        snapshot = evidence.get("evidence_snapshot_json")
        if clean(snapshot):
            try:
                parsed = json.loads(snapshot)
            except (TypeError, ValueError):
                errors.append(f"{label}:invalid_evidence_snapshot_json")
            else:
                if not isinstance(parsed, dict) or clean(parsed.get("company_name")) != clean(evidence.get("source_field_value")):
                    errors.append(f"{label}:evidence_snapshot_mismatch")
        _validate_hash(evidence.get("provenance_hash"), _provenance_hash(evidence, mode),
                       label + ":provenance_hash", errors)
    elif mode == "DETERMINISTIC_DICTIONARY":
        if clean(evidence.get("evidence_source_url")) and not valid_http_url(evidence.get("evidence_source_url")):
            errors.append(f"{label}:invalid_optional_url")
        _required(evidence, (
            "evidence_type", "evidence_text", "handoff_key", "raw_input", "normalized_output",
            "dictionary_name", "dictionary_version", "dictionary_hash", "provenance_hash",
        ), label, errors)
        if clean(evidence.get("evidence_type")) not in DICTIONARY_EVIDENCE_TYPES:
            errors.append(f"{label}:invalid_dictionary_evidence_type")
        expected_input = _text_hash(
            f"{clean(evidence.get('handoff_key'))}\x1f{clean(evidence.get('raw_input'))}"
        )
        _validate_hash(evidence.get("evidence_input_hash"), expected_input,
                       label + ":evidence_input_hash", errors)
        dictionary_hash = clean(evidence.get("dictionary_hash"))
        _validate_hash(dictionary_hash, None, label + ":dictionary_hash", errors)
        _validate_hash(evidence.get("provenance_hash"), _provenance_hash(evidence, mode),
                       label + ":provenance_hash", errors)
    return errors
