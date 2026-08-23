"""Fail-closed quarantine contract for production-equivalent baselines.

Quarantine is deliberately not a data drop.  A quarantined baseline record
keeps the online state that was observed in the read-only production export,
but cannot drive an automatic destructive action until a human resolves its
missing or conflicting evidence.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Iterable, Mapping


CONTRACT_VERSION = 1
ROOT_QUARANTINE_CONTRACT_VERSION = 1
STATUS = "BASELINE_QUARANTINED"
DESTRUCTIVE_ACTIONS = frozenset({
    "CLOSED", "EXPIRED_HIDE", "REOPENED", "EMPLOYER_REMAP", "PUBLIC_RENAME",
    "DESTRUCTIVE_MATCH_MUTATION",
})
ALLOWED_ACTIONS = frozenset({"CAPTURE_SOURCE_EVIDENCE", "NEEDS_REVIEW"})
REQUIRED_PRESERVATION = {
    "public_visible", "public_status", "canonical_employer_id", "display_name",
}
OBSERVED_OPENING_FIELDS = REQUIRED_PRESERVATION | {"public_job_id"}
SOURCE_LINEAGE_FIELDS = {"source_id", "source_identity"}

# A root-level sidecar is a stronger contract than the historical record
# shape above.  It is intentionally explicit: an omitted flag is unsafe.
ROOT_SAFE_STATUS = "KNOWN_SAFE_QUARANTINE"
ROOT_BLOCKING_PREFIX = "BLOCKING_"
ROOT_REQUIRED_BOOL_FIELDS = (
    "lineage_stable",
    "public_visible",
    "search_enabled",
    "recommendation_enabled",
    "updated_allowed",
    "closed_allowed",
    "reopened_allowed",
    "missing_streak_closure_allowed",
    "fetch_failed_is_closed",
    "automatic_production_apply",
    "affects_public_company_active_counts",
    "cross_root_isolated",
    "recoverable_source_history",
    "destructive_actions_blocked",
)
ROOT_OPENING_REQUIRED_BOOL_FIELDS = (
    "public_visible", "search_enabled", "recommendation_enabled",
)
ROOT_REASON_CATEGORIES = {
    "LINEAGE_UNRESOLVED": "BLOCKING_LINEAGE_UNRESOLVED",
    "IDENTITY_CONFLICT": "BLOCKING_IDENTITY_CONFLICT",
    "DIFF_CORRECTNESS": "BLOCKING_DIFF_CORRECTNESS",
    "CLOSURE_RISK": "BLOCKING_CLOSURE_RISK",
    "OTHER": "BLOCKING_OTHER",
}


class QuarantineContractError(ValueError):
    """Raised when a candidate does not prove the safe quarantine contract."""


class RootQuarantineContractError(QuarantineContractError):
    """Raised when a root sidecar cannot prove known-safe quarantine."""


def _text(value: Any) -> str:
    return str(value or "").strip()


def _root_value(value: Mapping[str, Any], *names: str) -> Any:
    """Return the first present alias without treating false as missing."""
    for name in names:
        if name in value:
            return value[name]
    return None


def _root_bool(value: Mapping[str, Any], *names: str) -> bool:
    raw = _root_value(value, *names)
    if not isinstance(raw, bool):
        raise RootQuarantineContractError(
            "ROOT_QUARANTINE_REQUIRED_BOOLEAN:" + "/".join(names))
    return raw


def _root_lineage(value: Any) -> list[dict[str, str]]:
    if not isinstance(value, list) or not value:
        raise RootQuarantineContractError("ROOT_QUARANTINE_LINEAGE_REQUIRED")
    result = []
    seen = set()
    for item in value:
        if not isinstance(item, Mapping):
            raise RootQuarantineContractError("ROOT_QUARANTINE_LINEAGE_ITEM_INVALID")
        source_id = _text(item.get("source_id"))
        identity = _text(item.get("source_identity") or item.get("source_record_key"))
        if not source_id or not identity:
            raise RootQuarantineContractError("ROOT_QUARANTINE_LINEAGE_ITEM_INCOMPLETE")
        pair = (source_id, identity)
        if pair in seen:
            raise RootQuarantineContractError("ROOT_QUARANTINE_LINEAGE_DUPLICATE")
        seen.add(pair)
        result.append({"source_id": source_id, "source_identity": identity})
    return sorted(result, key=lambda item: (item["source_id"], item["source_identity"]))


def _root_openings(value: Any, root_job_id: str) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not value:
        raise RootQuarantineContractError("ROOT_QUARANTINE_OBSERVED_OPENINGS_REQUIRED")
    result = []
    seen = set()
    for item in value:
        if not isinstance(item, Mapping):
            raise RootQuarantineContractError("ROOT_QUARANTINE_OPENING_INVALID")
        public_job_id = _text(item.get("public_job_id") or item.get("opening_id"))
        if not public_job_id:
            raise RootQuarantineContractError("ROOT_QUARANTINE_PUBLIC_JOB_ID_REQUIRED")
        if public_job_id in seen:
            raise RootQuarantineContractError("ROOT_QUARANTINE_PUBLIC_JOB_DUPLICATE")
        seen.add(public_job_id)
        item_root = _text(item.get("root_job_id") or item.get("stable_root_job_id"))
        if item_root and item_root != root_job_id:
            raise RootQuarantineContractError("ROOT_QUARANTINE_OPENING_ROOT_MISMATCH")
        flags = {}
        for field in ROOT_OPENING_REQUIRED_BOOL_FIELDS:
            raw = _root_value(item, field)
            if not isinstance(raw, bool):
                raise RootQuarantineContractError(
                    "ROOT_QUARANTINE_OPENING_BOOLEAN:" + field)
            flags[field] = raw
        if any(flags.values()):
            raise RootQuarantineContractError("ROOT_QUARANTINE_OPENING_PUBLIC_STATE_ENABLED")
        result.append({
            "public_job_id": public_job_id,
            "root_job_id": root_job_id,
            **flags,
        })
    return sorted(result, key=lambda item: item["public_job_id"])


def _root_category(error: str) -> str:
    text = _text(error)
    if any(token in text for token in ("LINEAGE", "SOURCE_IDENTITY")):
        return ROOT_REASON_CATEGORIES["LINEAGE_UNRESOLVED"]
    if any(token in text for token in ("IDENTITY_CONFLICT", "CONFLICT")):
        return ROOT_REASON_CATEGORIES["IDENTITY_CONFLICT"]
    if any(token in text for token in ("DIFF", "ISOLATION", "PUBLIC_COMPANY")):
        return ROOT_REASON_CATEGORIES["DIFF_CORRECTNESS"]
    if any(token in text for token in ("CLOSURE", "CLOSED", "REOPEN", "MISSING_STREAK", "FETCH_FAILED")):
        return ROOT_REASON_CATEGORIES["CLOSURE_RISK"]
    return ROOT_REASON_CATEGORIES["OTHER"]


def evaluate_root_quarantine(sidecar: Mapping[str, Any]) -> dict[str, Any]:
    """Classify one root sidecar; missing proof is always blocking.

    This evaluator is deliberately separate from ``validate_quarantine_record``
    so existing daily release artifacts remain backwards compatible while a
    production-equivalent baseline can require the stronger root contract.
    """
    if not isinstance(sidecar, Mapping):
        return {"status": "BLOCKING_OTHER", "error": "ROOT_QUARANTINE_RECORD_INVALID"}
    raw = deepcopy(dict(sidecar))
    root_job_id = _text(
        _root_value(raw, "root_job_id", "stable_root_job_id", "stable_job_id"))
    if not root_job_id:
        return {"status": "BLOCKING_LINEAGE_UNRESOLVED", "error": "ROOT_QUARANTINE_ROOT_REQUIRED"}
    reasons = raw.get("reason_codes") or raw.get("reasons")
    if not isinstance(reasons, list) or not reasons or any(not _text(item) for item in reasons):
        return {"status": "BLOCKING_OTHER", "root_job_id": root_job_id,
                "error": "ROOT_QUARANTINE_REASON_REQUIRED"}
    try:
        lineage = _root_lineage(raw.get("source_lineage"))
        openings = _root_openings(
            raw.get("observed_openings") or raw.get("openings"), root_job_id)
        normalized = {
            "contract_version": int(raw.get("contract_version") or ROOT_QUARANTINE_CONTRACT_VERSION),
            "root_job_id": root_job_id,
            "reason_codes": sorted({_text(item) for item in reasons}),
            "source_lineage": lineage,
            "observed_openings": openings,
        }
        if normalized["contract_version"] != ROOT_QUARANTINE_CONTRACT_VERSION:
            raise RootQuarantineContractError("ROOT_QUARANTINE_CONTRACT_VERSION_INVALID")
        # Explicit aliases allow sidecars emitted by different pipeline stages,
        # but all three public-surface controls must be present and false.
        aliases = {
            "public_visible": ("public_visible", "public_visibility"),
            "search_enabled": ("search_enabled", "search"),
            "recommendation_enabled": ("recommendation_enabled", "recommendation"),
        }
        for field in ROOT_REQUIRED_BOOL_FIELDS:
            normalized[field] = _root_bool(raw, *(aliases.get(field, (field,))))
        normalized["public_visible"] = _root_bool(raw, "public_visible", "public_visibility")
        normalized["search_enabled"] = _root_bool(raw, "search_enabled", "search")
        normalized["recommendation_enabled"] = _root_bool(
            raw, "recommendation_enabled", "recommendation")
        if normalized["public_visible"] or normalized["search_enabled"] or normalized["recommendation_enabled"]:
            raise RootQuarantineContractError("ROOT_QUARANTINE_PUBLIC_STATE_ENABLED")
        if normalized["lineage_stable"] is not True:
            raise RootQuarantineContractError("ROOT_QUARANTINE_LINEAGE_NOT_STABLE")
        if normalized["fetch_failed_is_closed"]:
            raise RootQuarantineContractError("ROOT_QUARANTINE_FETCH_FAILED_AS_CLOSED")
        if any(normalized[field] for field in (
                "updated_allowed", "closed_allowed", "reopened_allowed",
                "missing_streak_closure_allowed", "automatic_production_apply",
                "affects_public_company_active_counts")):
            raise RootQuarantineContractError("ROOT_QUARANTINE_TRANSITION_OR_APPLY_RISK")
        if normalized["cross_root_isolated"] is not True:
            raise RootQuarantineContractError("ROOT_QUARANTINE_CROSS_ROOT_NOT_ISOLATED")
        if normalized["recoverable_source_history"] is not True:
            raise RootQuarantineContractError("ROOT_QUARANTINE_SOURCE_HISTORY_NOT_RECOVERABLE")
        if normalized["destructive_actions_blocked"] is not True:
            raise RootQuarantineContractError("ROOT_QUARANTINE_DESTRUCTIVE_ACTIONS_NOT_BLOCKED")
        if "public_job_count" in raw and int(raw["public_job_count"]) != len(openings):
            raise RootQuarantineContractError("ROOT_QUARANTINE_OPENING_COUNT_MISMATCH")
        normalized["public_job_count"] = len(openings)
        normalized["status"] = ROOT_SAFE_STATUS
        return normalized
    except (RootQuarantineContractError, TypeError, ValueError) as exc:
        error = str(exc) or "ROOT_QUARANTINE_INVALID"
        return {
            "status": _root_category(error),
            "root_job_id": root_job_id,
            "reason_codes": sorted({_text(item) for item in reasons}),
            "public_job_count": _safe_int(raw.get("public_job_count"), 0),
            "error": error,
        }


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def audit_root_quarantine_sidecars(
        sidecars: Iterable[Mapping[str, Any]], *, expected_root_count: int | None = None,
        expected_public_job_count: int | None = None) -> dict[str, Any]:
    """Audit a root sidecar collection and aggregate safe/blocking counts."""
    values = list(sidecars or [])
    results = [evaluate_root_quarantine(item) for item in values]
    roots = [item.get("root_job_id", "") for item in results]
    failures = []
    missing_roots = 0
    if len(roots) != len(set(roots)):
        failures.append("ROOT_QUARANTINE_DUPLICATE_ROOT")
    if expected_root_count is not None and len(values) > int(expected_root_count):
        failures.append("ROOT_QUARANTINE_ROOT_COUNT_MISMATCH")
    if expected_root_count is not None:
        missing_roots = max(int(expected_root_count) - len(values), 0)
        if missing_roots:
            failures.append("ROOT_QUARANTINE_ROOT_SIDECAR_MISSING")
    safe = [item for item in results if item.get("status") == ROOT_SAFE_STATUS]
    blocking = [item for item in results if item.get("status") != ROOT_SAFE_STATUS]
    safe_jobs = sum(_safe_int(item.get("public_job_count")) for item in safe)
    blocking_jobs = sum(_safe_int(item.get("public_job_count")) for item in blocking)
    missing_jobs = 0
    if expected_public_job_count is not None:
        observed_jobs = safe_jobs + blocking_jobs
        if observed_jobs > int(expected_public_job_count):
            failures.append("ROOT_QUARANTINE_PUBLIC_JOB_COUNT_MISMATCH")
        missing_jobs = max(int(expected_public_job_count) - observed_jobs, 0)
        if missing_jobs:
            failures.append("ROOT_QUARANTINE_PUBLIC_JOB_SIDECAR_MISSING")
    breakdown = {
        # A missing sidecar cannot prove stable lineage, so it is explicitly
        # counted as a lineage blocker instead of being silently omitted.
        "lineage_unresolved": missing_roots + sum(item.get("status") == "BLOCKING_LINEAGE_UNRESOLVED" for item in blocking),
        "identity_conflict": sum(item.get("status") == "BLOCKING_IDENTITY_CONFLICT" for item in blocking),
        "diff_correctness": sum(item.get("status") == "BLOCKING_DIFF_CORRECTNESS" for item in blocking),
        "closure_risk": sum(item.get("status") == "BLOCKING_CLOSURE_RISK" for item in blocking),
        "other": sum(item.get("status") == "BLOCKING_OTHER" for item in blocking),
    }
    total_blocking_roots = len(blocking) + missing_roots
    total_blocking_jobs = blocking_jobs + missing_jobs
    return {
        "contract_version": ROOT_QUARANTINE_CONTRACT_VERSION,
        "status": "PASS" if not blocking and not failures else "FAIL_CLOSED",
        "classification_complete": not failures,
        "total_roots": len(values),
        "total_public_jobs": safe_jobs + total_blocking_jobs,
        "known_safe_quarantine_roots": len(safe),
        "known_safe_quarantine_public_jobs": safe_jobs,
        "blocking_unresolved_roots": total_blocking_roots,
        "blocking_unresolved_public_jobs": total_blocking_jobs,
        "missing_sidecar_roots": missing_roots,
        "missing_sidecar_public_jobs": missing_jobs,
        "blocking_breakdown": breakdown,
        "failures": sorted(set(failures)),
        "safe": safe,
        "blocking": blocking,
    }


def _normalized_openings(value: Any) -> list[dict[str, Any]]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise QuarantineContractError("QUARANTINE_OBSERVED_OPENINGS_INVALID")
    result = []
    for item in value:
        if not isinstance(item, Mapping) or set(item) != OBSERVED_OPENING_FIELDS:
            raise QuarantineContractError("QUARANTINE_OBSERVED_OPENING_INVALID")
        if not _text(item.get("public_job_id")):
            raise QuarantineContractError("QUARANTINE_PUBLIC_JOB_ID_REQUIRED")
        result.append({key: item.get(key) for key in sorted(OBSERVED_OPENING_FIELDS)})
    return sorted(result, key=lambda item: item["public_job_id"])


def _normalized_lineage(value: Any) -> list[dict[str, str]]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise QuarantineContractError("QUARANTINE_SOURCE_LINEAGE_INVALID")
    result = []
    for item in value:
        if not isinstance(item, Mapping) or set(item) != SOURCE_LINEAGE_FIELDS:
            raise QuarantineContractError("QUARANTINE_SOURCE_LINEAGE_ITEM_INVALID")
        result.append({
            "source_id": _text(item.get("source_id")),
            "source_identity": _text(item.get("source_identity")),
        })
    if any(not item["source_id"] or not item["source_identity"] for item in result):
        raise QuarantineContractError("QUARANTINE_SOURCE_LINEAGE_EMPTY")
    pairs = sorted(set(
        (item["source_id"], item["source_identity"]) for item in result))
    return [
        {"source_id": source_id, "source_identity": source_identity}
        for source_id, source_identity in pairs
    ]


def make_quarantine_record(
        *, root_job_id: Any, reason_codes: Iterable[Any], current_state: Mapping[str, Any],
        source_id: Any = "", source_identity: Any = "", evidence_references: Iterable[Any] = (),
        observed_openings: Iterable[Mapping[str, Any]] = (),
        source_lineage: Iterable[Mapping[str, Any]] = ()) -> dict[str, Any]:
    """Build one immutable, private quarantine record.

    The caller must supply the currently observed public state.  No fallback
    infers an employer or display name: retaining an empty/internal value is
    safer than synthesizing a replacement.
    """

    root = _text(root_job_id)
    if not root:
        raise QuarantineContractError("QUARANTINE_ROOT_REQUIRED")
    if not isinstance(current_state, Mapping):
        raise QuarantineContractError("QUARANTINE_CURRENT_STATE_REQUIRED")
    state = {key: current_state.get(key) for key in REQUIRED_PRESERVATION}
    missing = sorted(key for key in REQUIRED_PRESERVATION if key not in current_state)
    if missing:
        raise QuarantineContractError("QUARANTINE_PRESERVATION_REQUIRED:" + ",".join(missing))
    reasons = sorted({_text(value) for value in reason_codes if _text(value)})
    if not reasons:
        raise QuarantineContractError("QUARANTINE_REASON_REQUIRED")
    openings = _normalized_openings(list(observed_openings or []))
    lineage = _normalized_lineage(list(source_lineage or []))
    return {
        "contract_version": CONTRACT_VERSION,
        "status": STATUS,
        "root_job_id": root,
        "source_id": _text(source_id),
        "source_identity": _text(source_identity),
        "reason_codes": reasons,
        "current_state": state,
        "destructive_action_eligible": False,
        "allowed_actions": sorted(ALLOWED_ACTIONS),
        "forbidden_actions": sorted(DESTRUCTIVE_ACTIONS),
        "evidence_references": sorted({_text(value) for value in evidence_references if _text(value)}),
        "observed_openings": openings,
        "source_lineage": lineage,
    }


def validate_quarantine_record(value: Mapping[str, Any]) -> dict[str, Any]:
    """Return a copy after proving the record freezes every destructive path."""

    if not isinstance(value, Mapping):
        raise QuarantineContractError("QUARANTINE_RECORD_INVALID")
    record = deepcopy(dict(value))
    try:
        version = int(record.get("contract_version") or 0)
    except (TypeError, ValueError) as exc:
        raise QuarantineContractError("QUARANTINE_CONTRACT_VERSION_INVALID") from exc
    if version != CONTRACT_VERSION:
        raise QuarantineContractError("QUARANTINE_CONTRACT_VERSION_INVALID")
    if record.get("status") != STATUS:
        raise QuarantineContractError("QUARANTINE_STATUS_INVALID")
    if not _text(record.get("root_job_id")):
        raise QuarantineContractError("QUARANTINE_ROOT_REQUIRED")
    state = record.get("current_state")
    if not isinstance(state, Mapping) or set(state) != REQUIRED_PRESERVATION:
        raise QuarantineContractError("QUARANTINE_PRESERVATION_INVALID")
    if not isinstance(state.get("public_visible"), bool):
        raise QuarantineContractError("QUARANTINE_PUBLIC_VISIBILITY_INVALID")
    eligible = record.get("destructive_action_eligible")
    if not isinstance(eligible, bool):
        raise QuarantineContractError("QUARANTINE_DESTRUCTIVE_ACTION_FLAG_INVALID")
    if eligible:
        raise QuarantineContractError("QUARANTINE_DESTRUCTIVE_ACTION_ENABLED")
    forbidden = set(record.get("forbidden_actions") or [])
    if not DESTRUCTIVE_ACTIONS <= forbidden:
        raise QuarantineContractError("QUARANTINE_FORBIDDEN_ACTIONS_INCOMPLETE")
    allowed = set(record.get("allowed_actions") or [])
    if not allowed <= ALLOWED_ACTIONS or not allowed:
        raise QuarantineContractError("QUARANTINE_ALLOWED_ACTIONS_INVALID")
    reasons = record.get("reason_codes")
    if not isinstance(reasons, list) or not reasons or any(not _text(item) for item in reasons):
        raise QuarantineContractError("QUARANTINE_REASON_REQUIRED")
    record["observed_openings"] = _normalized_openings(record.get("observed_openings"))
    opening_ids = [item["public_job_id"] for item in record["observed_openings"]]
    if len(opening_ids) != len(set(opening_ids)):
        raise QuarantineContractError("QUARANTINE_PUBLIC_JOB_DUPLICATE")
    record["source_lineage"] = _normalized_lineage(record.get("source_lineage"))
    return record


def quarantine_index(records: Iterable[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """Validate and de-duplicate records by root without dropping reasons."""

    result: dict[str, dict[str, Any]] = {}
    for raw in records:
        record = validate_quarantine_record(raw)
        root = record["root_job_id"]
        existing = result.get(root)
        if existing is None:
            result[root] = record
            continue
        if existing["current_state"] != record["current_state"]:
            raise QuarantineContractError("QUARANTINE_ROOT_STATE_CONFLICT:" + root)
        existing["reason_codes"] = sorted(set(existing["reason_codes"]) | set(record["reason_codes"]))
        existing["evidence_references"] = sorted(
            set(existing["evidence_references"]) | set(record["evidence_references"]))
        existing["observed_openings"] = _normalized_openings(
            existing.get("observed_openings", []) + record.get("observed_openings", []))
        existing["source_lineage"] = _normalized_lineage(
            existing.get("source_lineage", []) + record.get("source_lineage", []))
        if existing["source_id"] != record["source_id"]:
            existing["source_id"] = ""
        if existing["source_identity"] != record["source_identity"]:
            existing["source_identity"] = ""
        if not existing["source_id"]:
            existing["source_id"] = next(
                (item["source_id"] for item in existing["source_lineage"]
                 if item["source_id"]), "")
        if not existing["source_identity"]:
            existing["source_identity"] = next(
                (item["source_identity"] for item in existing["source_lineage"]
                 if item["source_identity"]), "")
    return dict(sorted(result.items()))


def destructive_action_allowed(record: Mapping[str, Any] | None, action: Any) -> bool:
    """Return false for every destructive action covered by a quarantine."""

    action = _text(action).upper()
    if record is None:
        return True
    validate_quarantine_record(record)
    return action in ALLOWED_ACTIONS


def audit_quarantine_contract(records: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Produce a concise, deterministic contract audit for a baseline gate."""

    records = list(records)
    try:
        index = quarantine_index(records)
    except (QuarantineContractError, TypeError, ValueError) as exc:
        return {
            "status": "FAIL_CLOSED",
            "quarantined_record_count": 0,
            "quarantined_root_count": 0,
            "failures": [str(exc)],
        }
    violations = []
    for root, record in index.items():
        for action in sorted(DESTRUCTIVE_ACTIONS):
            if destructive_action_allowed(record, action):
                violations.append(root + ":" + action)
    return {
        "status": "PASS" if not violations else "FAIL_CLOSED",
        "quarantined_record_count": len(records),
        "quarantined_root_count": len(index),
        "failures": violations,
    }


__all__ = [
    "ALLOWED_ACTIONS", "CONTRACT_VERSION", "DESTRUCTIVE_ACTIONS", "STATUS",
    "ROOT_QUARANTINE_CONTRACT_VERSION", "ROOT_SAFE_STATUS",
    "QuarantineContractError", "RootQuarantineContractError",
    "audit_quarantine_contract", "audit_root_quarantine_sidecars",
    "destructive_action_allowed", "make_quarantine_record", "quarantine_index",
    "evaluate_root_quarantine", "validate_quarantine_record",
]
