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


class QuarantineContractError(ValueError):
    """Raised when a candidate does not prove the safe quarantine contract."""


def _text(value: Any) -> str:
    return str(value or "").strip()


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
    "QuarantineContractError", "audit_quarantine_contract",
    "destructive_action_allowed", "make_quarantine_record", "quarantine_index",
    "validate_quarantine_record",
]
