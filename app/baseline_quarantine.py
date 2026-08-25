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


def _sidecar_rows(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Return a defensive copy of the public projection rows.

    Sidecars are evidence artifacts, so this helper intentionally accepts only
    the already-exported projection.  It never derives a member from a title,
    URL, or a GPT decision.
    """

    projection = payload.get("public_projection") or {}
    rows = projection.get("opportunities") if isinstance(projection, Mapping) else []
    return [dict(row) for row in rows or [] if isinstance(row, Mapping)]


def _sidecar_stable_job_id(row: Mapping[str, Any]) -> str:
    return _text(
        row.get("job_id") or row.get("public_job_id") or row.get("opening_id"))


def _sidecar_active(value: Any) -> bool:
    return value in (True, 1, "1", "true", "True")


def _sidecar_source_lineage(
        payload: Mapping[str, Any], root_job_id: str,
        record: Mapping[str, Any],
        source_resolution: Mapping[str, Any] | None = None,
        ) -> tuple[list[dict[str, str]], bool, bool]:
    """Recover exact source identities for one root.

    The precedence mirrors the production recovery contract: an explicitly
    resolved identity is preferred, then a current-identity row, then a
    unique source-native record identity.  A bare occurrence key is never
    promoted unless the supplied resolution explicitly marked it resolved.
    The two booleans report lineage stability and source-history recoverability.
    """

    lineage: set[tuple[str, str]] = set()

    def add(source: Any, identity: Any) -> None:
        source_text = _text(source)
        identity_text = _text(identity)
        if source_text and identity_text:
            lineage.add((source_text, identity_text))

    # Existing quarantine records are frozen evidence and therefore take
    # precedence over a weaker reconstruction from a table snapshot.
    for item in record.get("source_lineage") or []:
        if isinstance(item, Mapping):
            add(item.get("source_id"), item.get("source_identity")
                or item.get("source_record_key"))

    resolution_rows = (source_resolution or {}).get("occurrences", [])
    for item in resolution_rows or []:
        if not isinstance(item, Mapping):
            continue
        if (_text(item.get("canonical_job_id")) == root_job_id
                and _text(item.get("decision")).upper() == "AUTO_RESOLVED"):
            add(item.get("source_id"), item.get("resolved_identity"))
            for identity in item.get("resolved_identities") or []:
                add(item.get("source_id"), identity)

    tables = payload.get("tables") or {}
    occurrences = [
        row for row in tables.get("job_source_occurrences", []) or []
        if isinstance(row, Mapping)
        and _text(row.get("job_id")) == root_job_id
        and _sidecar_active(row.get("active"))
    ]

    current_rows = [
        row for row in tables.get("source_record_current_identities", []) or []
        if isinstance(row, Mapping)
        and _text(row.get("canonical_job_id")) == root_job_id
    ]
    for item in current_rows:
        source = _text(item.get("source_id"))
        identity = _text(item.get("source_record_key")
                         or item.get("source_identity"))
        if source and identity:
            add(source, identity)

    records_by_source: dict[str, list[Mapping[str, Any]]] = {}
    for item in tables.get("job_source_records", []) or []:
        if not isinstance(item, Mapping):
            continue
        if _text(item.get("job_id")) != root_job_id:
            continue
        source = _text(item.get("source_id"))
        if source:
            records_by_source.setdefault(source, []).append(item)

    # Source-native IDs are accepted only when unique within the source/root
    # record set.  We retain the exact stored value; no synthetic key format is
    # introduced here.
    native_fields = (
        "source_record_key", "external_job_id", "external_requisition_id",
        "requisition_id", "source_job_id", "external_application_id",
        "permanent_row_id", "provider_record_id",
    )
    for source, source_records in records_by_source.items():
        candidates: set[str] = set()
        for item in source_records:
            for field in native_fields:
                value = _text(item.get(field))
                if value:
                    candidates.add(value)
        if len(candidates) == 1:
            add(source, next(iter(candidates)))

    expected_sources = {
        _text(item.get("source_id")) for item in occurrences
        if _text(item.get("source_id"))
    }
    observed_sources = {source for source, _ in lineage}
    stable = bool(expected_sources) and expected_sources <= observed_sources
    # A root with no active occurrence cannot prove recoverable history even if
    # a stale lineage row happens to be present in the record.
    recoverable = stable and bool(lineage) and len(observed_sources) >= len(expected_sources)
    return ([
        {"source_id": source, "source_identity": identity}
        for source, identity in sorted(lineage)
    ], stable, recoverable)


def _audit_public_job_sidecars(
        root_sidecars: Iterable[Mapping[str, Any]],
        public_job_sidecars: Iterable[Mapping[str, Any]],
        ) -> dict[str, Any]:
    """Reconcile the per-job sidecar index with root membership exactly."""

    expected: dict[str, str] = {}
    failures: list[str] = []
    for root in root_sidecars or []:
        root_id = _text(root.get("stable_root_job_id") or root.get("root_job_id"))
        for opening in root.get("observed_openings") or []:
            if not isinstance(opening, Mapping):
                failures.append("ROOT_QUARANTINE_OPENING_INVALID")
                continue
            job_id = _sidecar_stable_job_id(opening)
            if not job_id or not root_id:
                failures.append("ROOT_QUARANTINE_PUBLIC_JOB_ID_REQUIRED")
                continue
            prior = expected.get(job_id)
            if prior and prior != root_id:
                failures.append("ROOT_QUARANTINE_PUBLIC_JOB_CROSS_ROOT:" + job_id)
            expected[job_id] = root_id

    actual: dict[str, str] = {}
    for sidecar in public_job_sidecars or []:
        if not isinstance(sidecar, Mapping):
            failures.append("ROOT_QUARANTINE_PUBLIC_JOB_SIDECAR_INVALID")
            continue
        job_id = _sidecar_stable_job_id(sidecar)
        root_id = _text(sidecar.get("stable_root_job_id") or sidecar.get("root_job_id"))
        if not job_id or not root_id:
            failures.append("ROOT_QUARANTINE_PUBLIC_JOB_SIDECAR_KEY_REQUIRED")
            continue
        if job_id in actual:
            failures.append("ROOT_QUARANTINE_PUBLIC_JOB_SIDECAR_DUPLICATE:" + job_id)
        actual[job_id] = root_id
        for field in ROOT_OPENING_REQUIRED_BOOL_FIELDS:
            if sidecar.get(field) is not False:
                failures.append("ROOT_QUARANTINE_PUBLIC_JOB_STATE_ENABLED:" + job_id)
        if actual[job_id] != expected.get(job_id):
            failures.append("ROOT_QUARANTINE_PUBLIC_JOB_ROOT_MISMATCH:" + job_id)

    missing = sorted(set(expected) - set(actual))
    extra = sorted(set(actual) - set(expected))
    failures.extend("ROOT_QUARANTINE_PUBLIC_JOB_SIDECAR_MISSING:" + item for item in missing)
    failures.extend("ROOT_QUARANTINE_PUBLIC_JOB_SIDECAR_EXTRA:" + item for item in extra)
    return {
        "status": "PASS" if not failures else "FAIL_CLOSED",
        "expected_count": len(expected),
        "actual_count": len(actual),
        "missing": missing,
        "extra": extra,
        "failures": sorted(set(failures)),
    }


def build_root_quarantine_sidecars(
        payload: Mapping[str, Any],
        quarantine_records: Iterable[Mapping[str, Any]],
        *, source_resolution: Mapping[str, Any] | None = None,
        expected_root_count: int | None = None,
        expected_public_job_count: int | None = None,
        ) -> dict[str, Any]:
    """Build root/public-job quarantine sidecars from frozen evidence.

    This is deliberately a local, read-only transformation.  The public
    projection is the sole source of member IDs; quarantine record lists are
    checked against it and are never used to invent missing members.  Missing
    lineage, membership mismatches, or cross-root identity reuse remain
    fail-closed in the returned audit.
    """

    records = [dict(item) for item in (quarantine_records or [])
               if isinstance(item, Mapping)]
    projection_rows = _sidecar_rows(payload)
    rows_by_root: dict[str, list[dict[str, Any]]] = {}
    for row in projection_rows:
        root = _text(row.get("root_job_id") or row.get("stable_root_job_id"))
        job_id = _sidecar_stable_job_id(row)
        if root and job_id:
            rows_by_root.setdefault(root, []).append(row)
    for rows in rows_by_root.values():
        rows.sort(key=_sidecar_stable_job_id)

    root_sidecars: list[dict[str, Any]] = []
    public_job_sidecars: list[dict[str, Any]] = []
    failures: list[str] = []
    seen_roots: set[str] = set()
    seen_jobs: dict[str, str] = {}

    for record in sorted(records, key=lambda item: _text(
            item.get("root_job_id") or item.get("stable_root_job_id"))):
        root = _text(record.get("root_job_id") or record.get("stable_root_job_id"))
        if not root:
            failures.append("ROOT_QUARANTINE_ROOT_REQUIRED")
            continue
        if root in seen_roots:
            failures.append("ROOT_QUARANTINE_DUPLICATE_ROOT")
        seen_roots.add(root)

        source_lineage, lineage_stable, recoverable = _sidecar_source_lineage(
            payload, root, record, source_resolution)
        rows = rows_by_root.get(root, [])
        actual_ids = [_sidecar_stable_job_id(row) for row in rows]
        record_ids = [
            _sidecar_stable_job_id(item) for item in record.get("observed_openings", []) or []
            if isinstance(item, Mapping)
        ]
        if not rows:
            failures.append("ROOT_QUARANTINE_PUBLIC_JOB_MEMBERSHIP_MISSING:" + root)
        if sorted(actual_ids) != sorted(record_ids):
            failures.append("ROOT_QUARANTINE_PUBLIC_JOB_MEMBERSHIP_MISMATCH:" + root)
        if not source_lineage:
            failures.append("ROOT_QUARANTINE_LINEAGE_MISSING:" + root)

        reason_codes = sorted({_text(item) for item in (
            record.get("reason_codes") or record.get("reasons") or []) if _text(item)})
        active_occurrences = [
            item for item in (payload.get("tables") or {}).get(
                "job_source_occurrences", []) or []
            if isinstance(item, Mapping)
            and _text(item.get("job_id")) == root
            and _sidecar_active(item.get("active"))
        ]
        source_ids = sorted({_text(item.get("source_id")) for item in source_lineage
                             if _text(item.get("source_id"))})
        source_job_keys = sorted({_text(item.get("source_job_key"))
                                  for item in active_occurrences
                                  if _text(item.get("source_job_key"))})
        source_lineage_keys = sorted({_text(item.get("source_identity"))
                                      for item in source_lineage
                                      if _text(item.get("source_identity"))})
        resolution_status = _text(
            record.get("current_employer_resolution_status")
            or record.get("v3_residual_status")
            or record.get("employer_resolution_status"))
        sidecar: dict[str, Any] = {
            "contract_version": ROOT_QUARANTINE_CONTRACT_VERSION,
            "stable_root_job_id": root,
            "source_id": source_ids[0] if len(source_ids) == 1 else "",
            "source_ids": source_ids,
            "source_job_key": source_job_keys[0] if len(source_job_keys) == 1 else "",
            "source_job_keys": source_job_keys,
            "source_record_key": (
                source_lineage_keys[0]
                if len(source_lineage_keys) == 1
                and source_lineage_keys[0].startswith("source_record_key:")
                else ""),
            "source_record_keys_or_equivalent": source_lineage_keys,
            "quarantine_reason": ";".join(reason_codes),
            "reason_codes": reason_codes,
            "lineage_stable": lineage_stable,
            "lineage_status": "STABLE" if lineage_stable else "UNRESOLVED",
            "current_employer_resolution_status": resolution_status,
            "public_visible": False,
            "search_enabled": False,
            "recommendation_enabled": False,
            "updated_allowed": False,
            "closed_allowed": False,
            "reopened_allowed": False,
            "missing_streak_closure_allowed": False,
            "fetch_failed_is_closed": False,
            "automatic_production_apply": False,
            "affects_public_company_active_counts": False,
            "cross_root_isolated": True,
            "recoverable_source_history": recoverable,
            "destructive_actions_blocked": True,
            "source_lineage": source_lineage,
            "observed_openings": [],
            "member_public_jobs": sorted(actual_ids),
            "public_job_count": len(rows),
        }
        for row in rows:
            job_id = _sidecar_stable_job_id(row)
            opening = {
                "root_job_id": root,
                "public_job_id": job_id,
                "public_visible": False,
                "search_enabled": False,
                "recommendation_enabled": False,
            }
            sidecar["observed_openings"].append(opening)
            prior_root = seen_jobs.get(job_id)
            if prior_root and prior_root != root:
                failures.append("ROOT_QUARANTINE_PUBLIC_JOB_CROSS_ROOT:" + job_id)
                sidecar["cross_root_isolated"] = False
            seen_jobs[job_id] = root
            public_job_sidecars.append({
                "contract_version": ROOT_QUARANTINE_CONTRACT_VERSION,
                "stable_job_id": job_id,
                "public_job_id": job_id,
                "stable_root_job_id": root,
                "public_visible": False,
                "public_visibility": False,
                "search_enabled": False,
                "search_eligibility": False,
                "recommendation_enabled": False,
                "recommendation_eligibility": False,
                "closure_eligible": False,
                "closure_eligibility": False,
                "reopen_eligible": False,
                "reopen_eligibility": False,
                "missing_streak_closure_allowed": False,
                "missing_streak_behavior": "CLOSURE_BLOCKED_WHILE_QUARANTINED",
                "fetch_failed_is_closed": False,
                "automatic_production_apply": False,
            })
        root_sidecars.append(sidecar)

    root_sidecars.sort(key=lambda item: item["stable_root_job_id"])
    public_job_sidecars.sort(key=lambda item: item["public_job_id"])
    membership_audit = _audit_public_job_sidecars(
        root_sidecars, public_job_sidecars)
    failures.extend(membership_audit["failures"])
    audit = audit_root_quarantine_sidecars(
        root_sidecars,
        expected_root_count=expected_root_count,
        expected_public_job_count=expected_public_job_count,
    )
    if expected_root_count is not None and len(root_sidecars) != int(expected_root_count):
        failures.append("ROOT_QUARANTINE_ROOT_COUNT_MISMATCH")
    if expected_public_job_count is not None and len(public_job_sidecars) != int(expected_public_job_count):
        failures.append("ROOT_QUARANTINE_PUBLIC_JOB_COUNT_MISMATCH")
    failures = sorted(set(failures))
    status = "PASS" if audit["status"] == "PASS" and not failures else "FAIL_CLOSED"
    return {
        "contract_version": ROOT_QUARANTINE_CONTRACT_VERSION,
        "status": status,
        "root_sidecars": root_sidecars,
        "public_job_sidecars": public_job_sidecars,
        "root_count": len(root_sidecars),
        "public_job_count": len(public_job_sidecars),
        "root_coverage": len(root_sidecars) == int(expected_root_count)
        if expected_root_count is not None else True,
        "public_job_coverage": len(public_job_sidecars) == int(expected_public_job_count)
        if expected_public_job_count is not None else True,
        "root_member_reconciliation": membership_audit["status"],
        "public_job_membership_reconciliation": membership_audit,
        "audit": audit,
        "failures": failures,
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
    "build_root_quarantine_sidecars",
    "destructive_action_allowed", "make_quarantine_record", "quarantine_index",
    "evaluate_root_quarantine", "validate_quarantine_record",
]
