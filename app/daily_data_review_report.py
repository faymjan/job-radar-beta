"""Deterministic, redacted review reports for daily data releases.

Release directories are immutable evidence.  This module deliberately writes
the human-facing Markdown, JSON summary, and checksum sidecar to a separate
directory, so an operator can review a pending release without modifying its
artifacts.  It accepts either the verified mapping returned by
``daily_data_pipeline.verify_release`` or a release directory, which it
verifies before reading.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any, Dict, Iterable, Mapping, Optional, Sequence, Tuple, Union


REPORT_FORMAT_VERSION = 1
SAMPLE_GROUPS = (
    "NEW", "UPDATED", "EXPIRED", "CLOSED", "REOPENED", "FETCH_FAILED",
    "NEEDS_REVIEW",
)
_COUNT_NAMES = (
    "new", "updated", "unchanged", "closed", "reopened", "fetch_failed",
    "invalid", "needs_review",
)
_SOURCE_REFERENCE_FIELDS = (
    "apply_url", "application_url", "canonical_url", "official_url",
    "source_url", "raw_url", "source_reference", "url",
)
_INTERNAL_UUID_RE = re.compile(
    r"(?<![0-9A-Za-z])"
    r"[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-"
    r"[0-9a-f]{12}(?![0-9A-Za-z])",
    re.IGNORECASE,
)
_INTERNAL_OPT_RE = re.compile(
    r"(?<![0-9A-Za-z])opt(?:[_:-][0-9A-Za-z._-]+|[0-9][0-9A-Za-z._-]*)"
    r"(?![0-9A-Za-z])",
    re.IGNORECASE,
)
_INTERNAL_COMPANY_KEY_VALUE_RE = re.compile(
    r"(?<![0-9A-Za-z])company[_:-]?key\s*(?:=|:)\s*[^\s,;|]+",
    re.IGNORECASE,
)
_INTERNAL_COMPANY_KEY_RE = re.compile(
    r"(?<![0-9A-Za-z])company[_:-]?key(?:[_:-][0-9A-Za-z._-]+)?"
    r"(?![0-9A-Za-z])",
    re.IGNORECASE,
)
_INTERNAL_PREFIX_RE = re.compile(
    r"(?<![0-9A-Za-z])(?:co|j|emp|job|company)[_-][0-9A-Za-z]{10,}"
    r"(?![0-9A-Za-z])",
    re.IGNORECASE,
)
_SENSITIVE_KEY_RE = re.compile(r"(?:^|_)(?:id|identity|uuid|key)(?:$|_)", re.I)
_SAFE_RELEASE_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")

_SOURCE_NAME_OVERRIDES = {
    "herbertsmithfreehills": "Herbert Smith Freehills",
    "rystad-energy": "Rystad Energy",
    "rystadenergy": "Rystad Energy",
    "shieldai": "Shield AI",
}
_CLOSURE_LABELS = {
    "expired_application_deadline": "Application deadline passed",
    "consecutive_complete_absences": "Missing after consecutive complete scans",
    "explicit_source_closure": "Source explicitly marked the job closed",
    "explicit_closed": "Source explicitly marked the job closed",
    "official_closed": "Source explicitly marked the job closed",
}


class ReviewReportError(ValueError):
    """A stable, fail-closed refusal to generate a review report."""

    def __init__(self, code: str, detail: str = "") -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}" if detail else code)


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))


def _json_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n"


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _text(value: Any, *, limit: int = 500) -> str:
    """Return one safe display line without exposing internal identifiers."""

    if value is None:
        return ""
    if isinstance(value, (Mapping, list, tuple, set)):
        value = _canonical_json(value)
    result = re.sub(r"\s+", " ", str(value)).strip()
    result = _INTERNAL_COMPANY_KEY_VALUE_RE.sub(
        "[redacted internal identifier]", result)
    result = _INTERNAL_UUID_RE.sub("[redacted internal identifier]", result)
    result = _INTERNAL_OPT_RE.sub("[redacted internal identifier]", result)
    result = _INTERNAL_COMPANY_KEY_RE.sub(
        "[redacted internal identifier]", result)
    result = _INTERNAL_PREFIX_RE.sub("[redacted internal identifier]", result)
    if len(result) > limit:
        return result[:max(0, limit - 3)].rstrip() + "..."
    return result


def _display(value: Any, *, fallback: str = "-") -> str:
    return _text(value) or fallback


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _is_within(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def _validated_release_data(value: Mapping[str, Any], *, release_dir: Optional[Path] = None
                            ) -> Dict[str, Any]:
    """Check cross-artifact invariants for a caller-supplied verified mapping.

    A mapping is intentionally treated as already checksum-verified: callers
    should pass the result of ``daily_data_pipeline.verify_release``.  A path
    goes through that verifier in :func:`load_verified_release`.
    """

    if not isinstance(value, Mapping):
        raise ReviewReportError("INVALID_VERIFIED_RELEASE")
    manifest = value.get("manifest")
    delta = value.get("delta")
    snapshot = value.get("snapshot")
    if not isinstance(manifest, Mapping) or not isinstance(delta, Mapping) or not isinstance(snapshot, Mapping):
        raise ReviewReportError("INVALID_VERIFIED_RELEASE", "manifest, delta, and snapshot are required")
    release_id = str(manifest.get("release_id") or "")
    if not release_id or not _SAFE_RELEASE_ID_RE.fullmatch(release_id):
        raise ReviewReportError("INVALID_RELEASE_ID")
    if str(delta.get("current_scan_id") or "") != str(manifest.get("source_scan_id") or ""):
        raise ReviewReportError("RELEASE_MANIFEST_MISMATCH", "source_scan_id")
    if str(snapshot.get("snapshot_id") or "") != str(manifest.get("snapshot_id") or ""):
        raise ReviewReportError("RELEASE_MANIFEST_MISMATCH", "snapshot_id")
    counts = delta.get("counts")
    if not isinstance(counts, Mapping):
        raise ReviewReportError("INVALID_DELTA_COUNTS")
    for name in _COUNT_NAMES:
        if _as_int(manifest.get(name + "_count"), -1) != _as_int(counts.get(name), -2):
            raise ReviewReportError("RELEASE_MANIFEST_MISMATCH", name + "_count")
    result: Dict[str, Any] = {
        "manifest": dict(manifest),
        "delta": dict(delta),
        "snapshot": dict(snapshot),
    }
    if value.get("manifest_checksum"):
        result["manifest_checksum"] = str(value["manifest_checksum"])
    if release_dir is not None:
        result["release_dir"] = str(release_dir)
    elif value.get("release_dir"):
        result["release_dir"] = str(value["release_dir"])
    return result


def load_verified_release(release_or_dir: Union[Mapping[str, Any], str, os.PathLike[str]]) -> Dict[str, Any]:
    """Load a verified release mapping, verifying paths before reading them."""

    if isinstance(release_or_dir, Mapping):
        return _validated_release_data(release_or_dir)
    if not isinstance(release_or_dir, (str, os.PathLike)):
        raise ReviewReportError("INVALID_RELEASE_INPUT")
    release_dir = Path(release_or_dir).expanduser().resolve()
    try:
        import daily_data_pipeline as pipeline
        verified = pipeline.verify_release(release_dir, require_approved=False)
    except Exception as exc:  # Pipeline errors are intentionally fail-closed.
        code = getattr(exc, "code", type(exc).__name__)
        raise ReviewReportError("RELEASE_VERIFICATION_FAILED", str(code)) from exc
    return _validated_release_data(verified, release_dir=release_dir)


def _humanize_source_token(value: Any) -> str:
    token = _text(value)
    if not token:
        return "Unknown source"
    normalized = token.lower()
    if normalized in _SOURCE_NAME_OVERRIDES:
        return _SOURCE_NAME_OVERRIDES[normalized]
    words = re.sub(r"[_-]+", " ", token).split()
    return " ".join(word[:1].upper() + word[1:] for word in words) or "Unknown source"


def source_label(source_id: Any) -> str:
    """Turn a scanner source key into a compact user-facing source label."""

    parts = [part for part in _text(source_id).split(":") if part]
    if parts and parts[0].lower() in {"ats", "source", "registry"}:
        parts = parts[1:]
    if not parts:
        return "Unknown source"
    if len(parts) == 1:
        return _humanize_source_token(parts[0])
    return _humanize_source_token(parts[0]) + " / " + _humanize_source_token(" ".join(parts[1:]))


def _source_health(manifest: Mapping[str, Any]) -> Dict[str, Any]:
    runs = []
    for source in manifest.get("source_runs") or []:
        if not isinstance(source, Mapping):
            continue
        health = _display(source.get("health"), fallback="FAILED").upper()
        status = _display(source.get("status"), fallback="FETCH_FAILED")
        runs.append({
            "source": source_label(source.get("source_id")),
            "health": health,
            "status": status,
            "records_scanned": max(0, _as_int(source.get("records_scanned"))),
            "error": _text(source.get("error_code")),
        })
    runs.sort(key=lambda item: (item["source"], item["health"], item["status"]))
    declared = _mapping(manifest.get("source_health"))
    if runs:
        healthy = sum(item["health"] == "HEALTHY" for item in runs)
        degraded = sum(item["health"] == "DEGRADED" for item in runs)
        failed = len(runs) - healthy - degraded
        total = len(runs)
    else:
        healthy = max(0, _as_int(declared.get("healthy")))
        degraded = max(0, _as_int(declared.get("degraded")))
        failed = max(0, _as_int(declared.get("failed")))
        total = healthy + degraded + failed
    return {
        "total": total,
        "healthy": healthy,
        "degraded": degraded,
        "failed": failed,
        "protected_from_closure": failed + degraded,
        "runs": runs,
        "exceptions": [item for item in runs if item["health"] != "HEALTHY"],
    }


def _closure_code(event: Mapping[str, Any], record: Mapping[str, Any]) -> str:
    evidence = _mapping(event.get("evidence"))
    value = evidence.get("closure") or record.get("closure_evidence")
    if isinstance(value, Mapping):
        value = value.get("closure") or value.get("reason")
    return _text(value).lower()


def _event_group(event: Mapping[str, Any]) -> Optional[str]:
    action = _text(event.get("action")).upper()
    record = _mapping(event.get("record"))
    if action == "CLOSED":
        closure = _closure_code(event, record)
        deadline_status = _text(record.get("deadline_status")).upper()
        return "EXPIRED" if closure == "expired_application_deadline" or deadline_status == "EXPIRED" else "CLOSED"
    if action == "EXPIRED":
        return "EXPIRED"
    return action if action in SAMPLE_GROUPS else None


def _first_text(records: Iterable[Mapping[str, Any]], fields: Sequence[str]) -> str:
    for record in records:
        for field in fields:
            value = record.get(field)
            if _text(value):
                return _text(value)
    return ""


def _source_reference(record: Mapping[str, Any]) -> str:
    evidence = _mapping(record.get("source_evidence"))
    for candidate in (record, evidence):
        for field in _SOURCE_REFERENCE_FIELDS:
            value = _text(candidate.get(field), limit=750)
            if value:
                return value
    return ""


def _record_state(record: Mapping[str, Any]) -> str:
    return _first_text((record,), ("lifecycle", "recruit_status", "deadline_status", "status"))


def _new_state(group: str, record: Mapping[str, Any]) -> str:
    if group == "EXPIRED":
        return "EXPIRED (hidden from public)"
    if group == "CLOSED":
        return "CLOSED (hidden from public)"
    if group == "FETCH_FAILED":
        return "FETCH_FAILED (protected from closure)"
    if group == "NEW":
        return _record_state(record) or "NEW"
    return group


def _list_text(value: Any) -> Sequence[str]:
    if not isinstance(value, (list, tuple, set)):
        return ()
    return tuple(item for item in (_text(item) for item in value) if item)


def _reason(event: Mapping[str, Any], group: str, record: Mapping[str, Any]) -> str:
    evidence = _mapping(event.get("evidence"))
    if group == "UPDATED":
        fields = _list_text(event.get("changed_fields"))
        return "Changed fields: " + ", ".join(fields) if fields else "Semantic job fields changed"
    if group in {"EXPIRED", "CLOSED"}:
        closure = _closure_code(event, record)
        if closure:
            return _CLOSURE_LABELS.get(closure, _text(closure))
        return "Closure evidence recorded"
    if group == "REOPENED":
        return "Source shows the job as open again"
    if group == "FETCH_FAILED":
        error = _text(evidence.get("error_code"))
        return "Fetch failed" + (": " + error if error else "")
    if group == "NEEDS_REVIEW":
        reasons = _list_text(evidence.get("reasons"))
        return ", ".join(reasons) if reasons else "Requires manual review"
    if group == "NEW":
        return "New source record"
    return group


def _evidence(event: Mapping[str, Any], group: str, record: Mapping[str, Any]) -> str:
    details = _mapping(event.get("evidence"))
    bits = []
    if group in {"EXPIRED", "CLOSED"}:
        deadline = _text(details.get("deadline_at") or record.get("deadline_at"))
        if deadline:
            bits.append("deadline=" + deadline)
        reference = _text(details.get("reference_date"))
        if reference:
            bits.append("checked=" + reference)
        missing = details.get("missing_successes")
        threshold = details.get("threshold")
        if missing not in (None, "") and threshold not in (None, ""):
            bits.append("complete absences=" + str(_as_int(missing)) + "/" + str(_as_int(threshold)))
    if group == "FETCH_FAILED":
        for key in ("health", "status"):
            value = _text(details.get(key))
            if value:
                bits.append(key + "=" + value)
    if group == "NEEDS_REVIEW":
        reasons = _list_text(details.get("reasons"))
        if reasons:
            bits.append("review=" + ", ".join(reasons))
    if group == "UPDATED":
        fields = _list_text(event.get("changed_fields"))
        if fields:
            bits.append("fields=" + ", ".join(fields))
    return "; ".join(bits) or "Source evidence retained in release artifact"


def _confidence(event: Mapping[str, Any], record: Mapping[str, Any]) -> str:
    evidence = _mapping(event.get("evidence"))
    source_evidence = _mapping(record.get("source_evidence"))
    return _display(_first_text(
        (evidence, record, source_evidence),
        ("confidence", "closure_confidence", "evidence_confidence")),
        fallback="Not provided")


def _sample(event: Mapping[str, Any], group: str) -> Dict[str, str]:
    record = _mapping(event.get("record"))
    prior = _mapping(event.get("previous_record"))
    source_id = event.get("source_id") or record.get("source_id")
    company = _first_text(
        (record, _mapping(record.get("source_evidence"))),
        ("canonical_employer_name", "company", "expected_company", "source_company"))
    title = _first_text((record,), ("position", "title", "job_title", "name"))
    location = _first_text((record,), ("location", "workplace", "city"))
    return {
        "company": _display(company, fallback="Not available"),
        "job_title": _display(title, fallback="Not available"),
        "location": _display(location, fallback="Not provided"),
        "source": source_label(source_id),
        "source_reference": _display(_source_reference(record), fallback="Not provided"),
        "previous_state": _display(_record_state(prior), fallback="Not previously tracked"),
        "new_state": _new_state(group, record),
        "reason": _reason(event, group, record),
        "evidence": _evidence(event, group, record),
        "confidence": _confidence(event, record),
    }


def _sample_sort_key(event: Mapping[str, Any], group: str) -> Tuple[str, ...]:
    sample = _sample(event, group)
    return tuple(sample[name] for name in (
        "source", "company", "job_title", "location", "source_reference", "reason")) + (
        _text(event.get("source_identity")), _text(event.get("job_id")),
    )


def _samples(delta: Mapping[str, Any], max_samples: int) -> Dict[str, Sequence[Dict[str, str]]]:
    grouped: Dict[str, list[Mapping[str, Any]]] = {group: [] for group in SAMPLE_GROUPS}
    for event in delta.get("events") or []:
        if not isinstance(event, Mapping):
            continue
        group = _event_group(event)
        if group:
            grouped[group].append(event)
    return {
        group: [_sample(event, group) for event in sorted(
            grouped[group], key=lambda event: _sample_sort_key(event, group))[:max_samples]]
        for group in SAMPLE_GROUPS
    }


def _safe_gate_value(value: Any) -> Any:
    """Keep gate context useful while dropping identifiers from nested data."""

    if isinstance(value, Mapping):
        result = {}
        for key, item in sorted(value.items(), key=lambda pair: str(pair[0])):
            text_key = str(key)
            if _SENSITIVE_KEY_RE.search(text_key):
                continue
            result[text_key] = _safe_gate_value(item)
        return result
    if isinstance(value, (list, tuple, set)):
        return [_safe_gate_value(item) for item in value]
    if isinstance(value, str):
        return _text(value)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return _text(value)


def _quality_gate(manifest: Mapping[str, Any]) -> Dict[str, Any]:
    gate = _mapping(manifest.get("quality_gate"))
    checks = []
    for check in gate.get("checks") or []:
        if not isinstance(check, Mapping):
            continue
        checks.append({
            "name": _display(check.get("name"), fallback="unnamed_check"),
            "status": _display(check.get("status"), fallback="UNKNOWN").upper(),
            "detail": _text(check.get("detail")),
            "actual": _safe_gate_value(check.get("actual")),
            "threshold": _safe_gate_value(check.get("threshold")),
        })
    checks.sort(key=lambda item: item["name"])
    status = _display(manifest.get("quality_gate_status") or gate.get("status"), fallback="UNKNOWN").upper()
    failures = [item for item in checks if item["status"] == "FAIL"]
    warnings = [item for item in checks if item["status"] in {"WARN", "WARNING"}]
    if status == "FAIL" and not failures:
        failures = [{
            "name": "quality_gate", "status": "FAIL", "detail": "Gate reported failure",
            "actual": None, "threshold": None,
        }]
    return {"status": status, "checks": checks, "failures": failures, "warnings": warnings}


def _projection(manifest: Mapping[str, Any]) -> Dict[str, Optional[int]]:
    metrics = _mapping(_mapping(manifest.get("quality_gate")).get("metrics"))
    visibility = _mapping(manifest.get("visibility_projection"))
    before_jobs = metrics.get("public_jobs")
    after_jobs = metrics.get("projected_public_jobs")
    before_companies = metrics.get("public_companies")
    after_companies = metrics.get("projected_public_companies")
    if after_jobs in (None, "") and before_jobs not in (None, ""):
        after_jobs = _as_int(before_jobs) + _as_int(visibility.get("net_public_jobs"))
    if after_companies in (None, "") and before_companies not in (None, ""):
        after_companies = _as_int(before_companies) + _as_int(visibility.get("net_public_companies"))

    def value_or_none(value: Any) -> Optional[int]:
        return None if value in (None, "") else _as_int(value)

    before_jobs_value = value_or_none(before_jobs)
    after_jobs_value = value_or_none(after_jobs)
    before_companies_value = value_or_none(before_companies)
    after_companies_value = value_or_none(after_companies)
    return {
        "public_jobs_before": before_jobs_value,
        "projected_public_jobs_after": after_jobs_value,
        "public_jobs_net_change": (
            None if before_jobs_value is None or after_jobs_value is None
            else after_jobs_value - before_jobs_value),
        "public_companies_before": before_companies_value,
        "projected_public_companies_after": after_companies_value,
        "public_companies_net_change": (
            None if before_companies_value is None or after_companies_value is None
            else after_companies_value - before_companies_value),
        "visibility": {
            "new_public_jobs": _as_int(visibility.get("new_public_jobs")),
            "reopened_public_jobs": _as_int(visibility.get("reopened_public_jobs")),
            "closed_public_jobs": _as_int(visibility.get("closed_public_jobs")),
            "updated_public_jobs_added": _as_int(visibility.get("updated_public_jobs_added")),
            "updated_public_jobs_removed": _as_int(visibility.get("updated_public_jobs_removed")),
            "new_public_companies": _as_int(visibility.get("new_public_companies")),
            "closed_public_companies": _as_int(visibility.get("closed_public_companies")),
        },
    }


def _quarantine_control(manifest: Mapping[str, Any]) -> Dict[str, Any]:
    """Render the release-level quarantine declaration without private IDs."""

    control = _mapping(manifest.get("quarantine_control"))
    version = max(0, _as_int(control.get("version")))
    root_count = max(0, _as_int(control.get("root_count")))
    if version >= 2:
        local_review_only = control.get("local_review_only") is True
        apply_allowed = bool(
            control.get("apply_allowed") is True and not local_review_only)
    else:
        local_review_only = control.get("local_review_only") is True or root_count > 0
        apply_allowed = bool(
            control.get("apply_allowed") is True and not local_review_only)
    return {
        "version": version,
        "root_count": root_count,
        "known_safe_baseline_root_count": (
            max(0, _as_int(control.get("known_safe_baseline_root_count")))
            if version >= 2 else 0),
        "blocking_baseline_root_count": (
            max(0, _as_int(control.get("blocking_baseline_root_count")))
            if version >= 2 else root_count),
        "known_safe_historical_review_event_count": max(
            0, _as_int(control.get(
                "known_safe_historical_review_event_count"))),
        "release_scoped_needs_review_count": max(
            0, _as_int(control.get("release_scoped_needs_review_count"))),
        "release_scoped_invalid_count": max(
            0, _as_int(control.get("release_scoped_invalid_count"))),
        "mutation_set_excludes_known_safe_quarantine": bool(
            control.get("mutation_set_excludes_known_safe_quarantine") is True),
        "local_review_only": local_review_only,
        "apply_allowed": apply_allowed,
    }


def _risks(delta: Mapping[str, Any], health: Mapping[str, Any],
           gate: Mapping[str, Any], counts: Mapping[str, int],
           quarantine: Mapping[str, Any]) -> Sequence[str]:
    result = []
    if _as_int(health.get("failed")):
        result.append(
            f"{_as_int(health.get('failed'))} source(s) failed; their jobs are protected from closure.")
    if _as_int(health.get("degraded")):
        result.append(
            f"{_as_int(health.get('degraded'))} source(s) are degraded and require review before closure.")
    duplicate_count = _as_int(_mapping(delta.get("diagnostics")).get("duplicate_identity_count"))
    if duplicate_count:
        result.append(f"{duplicate_count} duplicate source identity finding(s) require review.")
    scoped_review = (
        _as_int(quarantine.get("release_scoped_needs_review_count"))
        if _as_int(quarantine.get("version")) >= 2
        else _as_int(counts.get("needs_review")))
    if scoped_review:
        result.append(f"{scoped_review} release-scoped record(s) are pending manual review.")
    if quarantine.get("local_review_only"):
        result.append(
            f"{_as_int(quarantine.get('blocking_baseline_root_count'))} blocking baseline root(s) "
            f"and {scoped_review} release-scoped review item(s) keep this release "
            "local-review-only and prevent approval or apply.")
    for failure in gate.get("failures") or []:
        result.append("Quality-gate failure: " + _display(_mapping(failure).get("name")))
    for warning in gate.get("warnings") or []:
        result.append("Quality-gate warning: " + _display(_mapping(warning).get("name")))
    return tuple(dict.fromkeys(result))


def build_review_summary(verified_release: Mapping[str, Any], *, max_samples: int = 20) -> Dict[str, Any]:
    """Build a deterministic public-safe summary from a verified release."""

    if not isinstance(max_samples, int) or not 1 <= max_samples <= 20:
        raise ReviewReportError("INVALID_SAMPLE_LIMIT", "max_samples must be between 1 and 20")
    release = _validated_release_data(verified_release)
    manifest = _mapping(release["manifest"])
    delta = _mapping(release["delta"])
    counts = {name: _as_int(_mapping(delta.get("counts")).get(name)) for name in _COUNT_NAMES}
    health = _source_health(manifest)
    gate = _quality_gate(manifest)
    projection = _projection(manifest)
    quarantine = _quarantine_control(manifest)
    samples = _samples(delta, max_samples)
    closure = {
        "expired_by_deadline": _as_int(manifest.get("expired_by_deadline_count")),
        "explicitly_closed": _as_int(manifest.get("explicitly_closed_count")),
        "closed_by_consecutive_miss": _as_int(manifest.get("closed_by_consecutive_miss_count")),
    }
    artifacts = _mapping(manifest.get("artifacts"))
    result = {
        "format_version": REPORT_FORMAT_VERSION,
        "release": {
            "release_id": _text(manifest.get("release_id")),
            "previous_release_id": _text(manifest.get("previous_release_id")),
            "release_kind": _text(manifest.get("release_kind")),
            "status": _text(manifest.get("approval_status")),
            "mode": _text(manifest.get("pipeline_mode")),
            "scan_id": _text(manifest.get("source_scan_id")),
            "created_at": _text(manifest.get("created_at")),
            "scan_started_at": _text(manifest.get("scan_started_at")),
            "scan_finished_at": _text(manifest.get("scan_finished_at")),
            "scanner_version": _text(manifest.get("scanner_version")),
            "code_version": _text(manifest.get("code_version")),
            "local_review_only": quarantine["local_review_only"],
            "apply_allowed": quarantine["apply_allowed"],
            "quarantine_root_count": quarantine["root_count"],
        },
        "source_health": health,
        "counts": counts,
        "closure_breakdown": closure,
        "projection": projection,
        "quality_gate": gate,
        "quarantine_control": quarantine,
        "risks": _risks(delta, health, gate, counts, quarantine),
        "samples": samples,
        "source_artifacts": {
            "manifest_sha256": _text(release.get("manifest_checksum")),
            "delta_sha256": _text(_mapping(artifacts.get("delta")).get("sha256")),
            "snapshot_sha256": _text(_mapping(artifacts.get("snapshot")).get("sha256")),
        },
    }
    return result


def _number(value: Optional[int]) -> str:
    return "Not available" if value is None else format(value, ",")


def _markdown_cell(value: Any) -> str:
    text = _display(value)
    return text.replace("|", "\\|").replace("\n", " ")


def _duration(started_at: str, finished_at: str) -> str:
    # Deliberately leave timestamps unchanged instead of deriving a timezone-sensitive duration.
    return (started_at + " to " + finished_at) if started_at and finished_at else "Not available"


def render_review_markdown(summary: Mapping[str, Any]) -> str:
    """Render a concise deterministic Markdown report from :func:`build_review_summary`."""

    release = _mapping(summary.get("release"))
    health = _mapping(summary.get("source_health"))
    counts = _mapping(summary.get("counts"))
    closure = _mapping(summary.get("closure_breakdown"))
    projection = _mapping(summary.get("projection"))
    gate = _mapping(summary.get("quality_gate"))
    quarantine = _mapping(summary.get("quarantine_control"))
    lines = [
        "# JobRadar Daily Data Release Review",
        "",
        "## Release",
        "",
        "| Field | Value |",
        "| --- | --- |",
        "| Release | `" + _markdown_cell(release.get("release_id")) + "` |",
        "| Previous release | " + _markdown_cell(release.get("previous_release_id")) + " |",
        "| Status | " + _markdown_cell(release.get("status")) + " |",
        "| Mode | " + _markdown_cell(release.get("mode")) + " |",
        "| Apply eligibility | " + (
            "Cannot approve or apply (local review only; "
            + str(_as_int(quarantine.get("blocking_baseline_root_count")))
            + " blocking baseline root(s), "
            + str(_as_int(quarantine.get("release_scoped_needs_review_count")))
            + " release-scoped review item(s))"
            if quarantine.get("local_review_only")
            else "Eligible after normal approval; known-safe historical quarantine is excluded") + " |",
        "| Scan | `" + _markdown_cell(release.get("scan_id")) + "` |",
        "| Scan window | " + _markdown_cell(_duration(
            _text(release.get("scan_started_at")), _text(release.get("scan_finished_at")))) + " |",
        "",
        "## Scan Health",
        "",
        "| Total sources | Healthy | Degraded | Failed | Protected from closure |",
        "| ---: | ---: | ---: | ---: | ---: |",
        "| " + str(_as_int(health.get("total"))) + " | " + str(_as_int(health.get("healthy")))
        + " | " + str(_as_int(health.get("degraded"))) + " | " + str(_as_int(health.get("failed")))
        + " | " + str(_as_int(health.get("protected_from_closure"))) + " |",
    ]
    exceptions = health.get("exceptions") or []
    if exceptions:
        lines.extend([
            "",
            "| Source | Health | Status | Records | Error |",
            "| --- | --- | --- | ---: | --- |",
        ])
        for item in exceptions:
            source = _mapping(item)
            lines.append(
                "| " + _markdown_cell(source.get("source")) + " | "
                + _markdown_cell(source.get("health")) + " | "
                + _markdown_cell(source.get("status")) + " | "
                + str(_as_int(source.get("records_scanned"))) + " | "
                + _markdown_cell(source.get("error")) + " |")
    lines.extend([
        "",
        "## Job Changes",
        "",
        "| New | Updated | Unchanged | Closed | Reopened | Fetch failed | Invalid | Needs review |",
        "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        "| " + " | ".join(str(_as_int(counts.get(name))) for name in _COUNT_NAMES) + " |",
        "",
        "| Expired by deadline | Explicitly closed | Closed after consecutive misses |",
        "| ---: | ---: | ---: |",
        "| " + str(_as_int(closure.get("expired_by_deadline"))) + " | "
        + str(_as_int(closure.get("explicitly_closed"))) + " | "
        + str(_as_int(closure.get("closed_by_consecutive_miss"))) + " |",
        "",
        "## Projected Public Catalog",
        "",
        "| Metric | Before | Projected after approval | Net change |",
        "| --- | ---: | ---: | ---: |",
        "| Public jobs | " + _number(projection.get("public_jobs_before")) + " | "
        + _number(projection.get("projected_public_jobs_after")) + " | "
        + _number(projection.get("public_jobs_net_change")) + " |",
        "| Public companies | " + _number(projection.get("public_companies_before")) + " | "
        + _number(projection.get("projected_public_companies_after")) + " | "
        + _number(projection.get("public_companies_net_change")) + " |",
        "",
        "## Quality Gate",
        "",
        "Status: **" + _markdown_cell(gate.get("status")) + "**",
    ])
    attention = list(gate.get("failures") or []) + list(gate.get("warnings") or [])
    if attention:
        lines.extend([
            "",
            "| Check | Status | Detail |",
            "| --- | --- | --- |",
        ])
        for item in attention:
            check = _mapping(item)
            lines.append("| " + _markdown_cell(check.get("name")) + " | "
                         + _markdown_cell(check.get("status")) + " | "
                         + _markdown_cell(check.get("detail")) + " |")
    else:
        lines.extend(["", "All reported quality-gate checks passed."])
    risks = summary.get("risks") or []
    lines.extend(["", "## Risk Notes", ""])
    if risks:
        lines.extend("- " + _markdown_cell(item) for item in risks)
    else:
        lines.append("No report-level risks were identified.")
    lines.extend(["", "## Review Samples"])
    samples = _mapping(summary.get("samples"))
    for group in SAMPLE_GROUPS:
        lines.extend(["", "### " + group, ""])
        entries = samples.get(group) or []
        if not entries:
            lines.append("No samples.")
            continue
        lines.extend([
            "| Company | Job title | Location | Source | Source reference | Previous -> new state | Reason | Evidence | Confidence |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ])
        for entry in entries:
            item = _mapping(entry)
            prior_to_new = _display(item.get("previous_state")) + " -> " + _display(item.get("new_state"))
            lines.append("| " + " | ".join(_markdown_cell(item.get(field)) for field in (
                "company", "job_title", "location", "source", "source_reference"))
                + " | " + _markdown_cell(prior_to_new)
                + " | " + _markdown_cell(item.get("reason"))
                + " | " + _markdown_cell(item.get("evidence"))
                + " | " + _markdown_cell(item.get("confidence")) + " |")
    return "\n".join(lines) + "\n"


def _write_immutable_output(path: Path, content: str) -> None:
    if path.exists():
        if path.read_text(encoding="utf-8") != content:
            raise ReviewReportError("REVIEW_REPORT_CONFLICT", str(path.name))
        return
    temporary = None
    try:
        descriptor, temporary_name = tempfile.mkstemp(prefix="." + path.name + ".", dir=str(path.parent))
        temporary = Path(temporary_name)
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
        os.replace(temporary, path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def write_review_report(release_or_dir: Union[Mapping[str, Any], str, os.PathLike[str]],
                        output_dir: Union[str, os.PathLike[str]], *,
                        max_samples: int = 20) -> Dict[str, Any]:
    """Write Markdown, JSON, and checksum files outside an immutable release dir."""

    release = load_verified_release(release_or_dir)
    release_dir = release.get("release_dir")
    destination = Path(output_dir).expanduser().resolve()
    if release_dir and _is_within(destination, Path(release_dir).resolve()):
        raise ReviewReportError("REVIEW_OUTPUT_INSIDE_RELEASE_DIR")
    destination.mkdir(parents=True, exist_ok=True)
    summary = build_review_summary(release, max_samples=max_samples)
    release_id = str(summary["release"]["release_id"])
    json_name = release_id + ".review.json"
    markdown_name = release_id + ".review.md"
    checksum_name = release_id + ".review.sha256"
    json_text = _json_text(summary)
    markdown_text = render_review_markdown(summary)
    checksum_text = (
        _sha256_text(json_text) + "  " + json_name + "\n"
        + _sha256_text(markdown_text) + "  " + markdown_name + "\n")
    json_path = destination / json_name
    markdown_path = destination / markdown_name
    checksum_path = destination / checksum_name
    _write_immutable_output(json_path, json_text)
    _write_immutable_output(markdown_path, markdown_text)
    _write_immutable_output(checksum_path, checksum_text)
    return {
        "summary": summary,
        "json_path": str(json_path),
        "markdown_path": str(markdown_path),
        "checksum_path": str(checksum_path),
        "checksums": {
            json_name: _sha256_text(json_text),
            markdown_name: _sha256_text(markdown_text),
        },
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="jobradar-data-review-report",
        description="Generate a redacted review report from a verified daily release.")
    parser.add_argument("--release-dir", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--max-samples", type=int, default=20)
    args = parser.parse_args(argv)
    try:
        result = write_review_report(
            args.release_dir, args.output_dir, max_samples=args.max_samples)
    except ReviewReportError as exc:
        print(_json_text({"status": "FAIL_CLOSED", "error_code": exc.code,
                          "error_detail": exc.detail}), end="")
        return 2
    print(_json_text({
        "status": "REVIEW_REPORT_WRITTEN",
        "markdown_path": result["markdown_path"],
        "json_path": result["json_path"],
        "checksum_path": result["checksum_path"],
        "release_id": result["summary"]["release"]["release_id"],
    }), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
