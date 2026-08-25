#!/usr/bin/env python3
"""Audit one immutable daily release and export only true semantic review.

The input release and approved baseline are read-only evidence. Outputs are
written outside both immutable directories. No production connection is used.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import sys
from typing import Any, Mapping


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import daily_data_pipeline as pipeline  # noqa: E402


AUDIT_VERSION = "first-daily-release-review-v1"
HISTORICAL_QUARANTINE_REASONS = {
    "BASELINE_QUARANTINED",
    "BASELINE_QUARANTINED_MISSING_FROM_HEALTHY_SOURCE",
}
EMPLOYER_REASONS = {
    "CANONICAL_EMPLOYER_BINDING_REQUIRED",
    "HUMAN_GOVERNED_COMPANY_CONFLICT",
    "UNSAFE_PUBLIC_COMPANY_NAME",
}
LOCATION_REASONS = {
    "LOCATION_UNRESOLVED", "LOCATION_CONFLICT", "JOB_LOCATION_REVIEW_REQUIRED",
}
INDUSTRY_REASONS = {"INDUSTRY_UNRESOLVED", "INDUSTRY_CONFLICT"}
NATURE_REASONS = {
    "ENTERPRISE_NATURE_UNRESOLVED", "ENTERPRISE_NATURE_CONFLICT",
    "COMPANY_NATURE_UNRESOLVED", "COMPANY_NATURE_CONFLICT",
}


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))


def _sha256_json(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _text(value: Any) -> str:
    return str(value or "").strip()


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _reasons(event: Mapping[str, Any]) -> list[str]:
    values = _mapping(event.get("evidence")).get("reasons") or []
    return sorted({_text(value) for value in values if _text(value)})


def _event_root(event: Mapping[str, Any]) -> str:
    evidence = _mapping(event.get("evidence"))
    record = _mapping(event.get("record"))
    return (_text(evidence.get("quarantine_root_id"))
            or _text(event.get("job_id"))
            or _text(record.get("job_id"))
            or "j_review_" + _sha256_json({
                "source_id": event.get("source_id"),
                "source_identity": event.get("source_identity"),
            })[:28])


def _category(event: Mapping[str, Any], quarantine_roots: set[str],
              governed_employers: Mapping[str, Any]) -> str:
    action = _text(event.get("action")).upper()
    evidence = _mapping(event.get("evidence"))
    reasons = set(_reasons(event))
    root = _event_root(event)
    if action == "FETCH_FAILED":
        return "SOURCE_FETCH_FAILED"
    if action == "INVALID":
        return "INVALID"
    if (reasons == {"CONSECUTIVE_MISSING_PENDING"}
            and _text(event.get("job_id"))
            and 0 < int(evidence.get("missing_successes") or 0)
            < int(evidence.get("threshold") or 0)):
        return "DETERMINISTIC_RESOLVABLE"
    if reasons and reasons <= HISTORICAL_QUARANTINE_REASONS and root in quarantine_roots:
        return "REUSE_EXISTING_GOVERNANCE"
    record = _mapping(event.get("record"))
    company_id = _text(record.get("company_id") or record.get("canonical_employer_id"))
    if reasons & EMPLOYER_REASONS and company_id in governed_employers:
        return "REUSE_EXISTING_GOVERNANCE"
    if evidence.get("known_safe_new_quarantine") is True:
        return "KNOWN_SAFE_NEW_QUARANTINE"
    return "TRUE_SEMANTIC_REVIEW"


def _review_row(event: Mapping[str, Any], scan_id: str, parent_release_id: str,
                governed_employers: Mapping[str, Any], category: str) -> dict[str, Any]:
    record = dict(_mapping(event.get("record")))
    evidence = dict(_mapping(event.get("evidence")))
    company_id = _text(record.get("company_id") or record.get("canonical_employer_id"))
    employer = dict(_mapping(governed_employers.get(company_id)))
    source_identity = _text(event.get("source_identity"))
    content_hash = (_text(record.get("semantic_fingerprint"))
                    or _sha256_json(record))
    reasons = _reasons(event)
    root = _event_root(event)
    return {
        "stable_root_job_id": root,
        "stable_job_id": _text(event.get("job_id") or record.get("job_id")),
        "source_id": _text(event.get("source_id") or record.get("source_id")),
        "source_job_key": source_identity,
        "source_record_key": source_identity,
        "content_hash": content_hash,
        "scan_id": scan_id,
        "parent_release_id": parent_release_id,
        "raw_title": _text(record.get("position") or record.get("title")),
        "raw_company": _text(record.get("source_company") or record.get("company")),
        "raw_location": _text(record.get("location")),
        "raw_fields": _canonical_json(record),
        "source_url": _text(record.get("apply_url") or record.get("canonical_url")),
        "existing_canonical_id": company_id,
        "existing_canonical_name": _text(
            employer.get("canonical_name") or record.get("company")),
        "existing_governance_facts": _canonical_json(employer),
        "existing_evidence": _canonical_json(
            record.get("source_evidence") or evidence),
        "requested_decision": "RESOLVE_" + "+".join(reasons or ["SEMANTIC_REVIEW"]),
        "allowed_enums": "CONFIRMED|UNABLE_TO_CONFIRM|CONFLICT",
        "reason": ";".join(reasons),
        "classification": category,
        "stable_backfill_key": "daily_review_" + _sha256_json({
            "root": root,
            "source_id": event.get("source_id"),
            "source_identity": source_identity,
            "content_hash": content_hash,
        })[:32],
    }


def _distribution(events: list[Mapping[str, Any]], field: str,
                  limit: int = 50) -> list[dict[str, Any]]:
    counts = Counter(
        _text(_mapping(event.get("record")).get(field)) or "<blank>"
        for event in events)
    return [{"value": value, "count": count}
            for value, count in counts.most_common(limit)]


def _source_counts(events: list[Mapping[str, Any]], action: str) -> dict[str, int]:
    return dict(sorted(Counter(
        _text(event.get("source_id")) for event in events
        if _text(event.get("action")).upper() == action).items()))


def _company_top(events: list[Mapping[str, Any]], action: str,
                 limit: int = 20) -> list[dict[str, Any]]:
    counts = Counter()
    for event in events:
        if _text(event.get("action")).upper() != action:
            continue
        record = _mapping(event.get("record"))
        company = _text(record.get("company") or record.get("source_company")) or "<blank>"
        counts[company] += 1
    return [{"company": company, "count": count}
            for company, count in counts.most_common(limit)]


def _diff_audit(events: list[Mapping[str, Any]], previous_snapshot: Mapping[str, Any]
                ) -> dict[str, Any]:
    prior_rows = [dict(row) for row in previous_snapshot.get("records") or []
                  if isinstance(row, Mapping)]
    prior_identities = {
        (_text(row.get("source_id")), _text(row.get("source_identity")))
        for row in prior_rows}
    prior_urls = {
        (_text(row.get("source_id")), _text(row.get("apply_url")))
        for row in prior_rows if _text(row.get("apply_url"))}
    false_new = []
    false_updated = []
    samples: dict[str, dict[str, list[dict[str, Any]]]] = defaultdict(
        lambda: {"NEW": [], "UPDATED": []})
    new_events = [event for event in events if event.get("action") == "NEW"]
    updated_events = [event for event in events if event.get("action") == "UPDATED"]
    for event in new_events:
        record = _mapping(event.get("record"))
        key = (_text(event.get("source_id")), _text(event.get("source_identity")))
        url_key = (key[0], _text(record.get("apply_url")))
        reasons = []
        if key in prior_identities:
            reasons.append("EXACT_SOURCE_IDENTITY_ALREADY_IN_BASELINE")
        if url_key[1] and url_key in prior_urls:
            reasons.append("EXACT_SOURCE_URL_ALREADY_IN_BASELINE")
        if reasons:
            false_new.append({"source_id": key[0], "source_identity": key[1],
                              "reasons": reasons})
        bucket = samples[key[0]]["NEW"]
        if len(bucket) < 10:
            bucket.append({
                "source_identity": key[1],
                "title": _text(record.get("position")),
                "company": _text(record.get("company")),
                "verdict": "FALSE_NEW" if reasons else "SUPPORTED_NEW",
                "evidence": reasons or ["ABSENT_FROM_PRIOR_STABLE_IDENTITY_AND_URL"],
            })
    for event in updated_events:
        record = _mapping(event.get("record"))
        previous = _mapping(event.get("previous_record"))
        changed = list(event.get("changed_fields") or [])
        actual = [field for field in changed
                  if _canonical_json(record.get(field))
                  != _canonical_json(previous.get(field))]
        false = not changed or not actual
        if false:
            false_updated.append({
                "source_id": _text(event.get("source_id")),
                "source_identity": _text(event.get("source_identity")),
                "declared_changed_fields": changed,
            })
        bucket = samples[_text(event.get("source_id"))]["UPDATED"]
        if len(bucket) < 10:
            bucket.append({
                "source_identity": _text(event.get("source_identity")),
                "title": _text(record.get("position")),
                "company": _text(record.get("company")),
                "verdict": "FALSE_UPDATED" if false else "SUPPORTED_UPDATED",
                "changed_fields": actual,
            })
    prior_by_source = Counter(_text(row.get("source_id")) for row in prior_rows)
    new_by_source = Counter(_text(event.get("source_id")) for event in new_events)
    current_by_source = Counter(
        _text(event.get("source_id")) for event in events
        if event.get("action") in {"NEW", "UPDATED", "UNCHANGED"})
    spikes = []
    for source_id, current_count in sorted(current_by_source.items()):
        new_count = new_by_source[source_id]
        ratio = (new_count / current_count) if current_count else 0.0
        if new_count >= 50 and ratio >= 0.90:
            spikes.append({
                "source_id": source_id,
                "prior_records": prior_by_source[source_id],
                "current_records": current_count,
                "new_records": new_count,
                "new_ratio": round(ratio, 6),
                "assessment": (
                    "EXPECTED_SOURCE_BOOTSTRAP" if prior_by_source[source_id] == 0
                    else "REVIEW_IDENTITY_SPIKE"),
            })
    return {
        "false_new_count": len(false_new),
        "false_new_rate": round(len(false_new) / len(new_events), 8)
        if new_events else 0.0,
        "false_updated_count": len(false_updated),
        "false_updated_rate": round(len(false_updated) / len(updated_events), 8)
        if updated_events else 0.0,
        "false_new_findings": false_new[:100],
        "false_updated_findings": false_updated[:100],
        "samples_by_source": dict(sorted(samples.items())),
        "suspicious_spikes": spikes,
        "identity_drift_detected": bool(false_new or false_updated or any(
            item["assessment"] == "REVIEW_IDENTITY_SPIKE" for item in spikes)),
    }


def audit_release(release: Mapping[str, Any], previous_snapshot: Mapping[str, Any],
                  governance: Mapping[str, Any] | None = None) -> dict[str, Any]:
    manifest = dict(_mapping(release.get("manifest")))
    delta = dict(_mapping(release.get("delta")))
    events = [dict(event) for event in delta.get("events") or []
              if isinstance(event, Mapping)]
    governance_index = _mapping(_mapping(governance).get("governance_index"))
    governed_employers = _mapping(governance_index.get("employers_by_id"))
    quarantine_roots = {
        _text(record.get("root_job_id"))
        for record in previous_snapshot.get("baseline_quarantine") or []
        if isinstance(record, Mapping) and _text(record.get("root_job_id"))}
    scan_id = _text(manifest.get("source_scan_id"))
    parent_release_id = _text(manifest.get("release_id"))
    review_events = [event for event in events
                     if event.get("action") in {"NEEDS_REVIEW", "FETCH_FAILED", "INVALID"}]
    rows = []
    categories = Counter()
    for event in review_events:
        category = _category(event, quarantine_roots, governed_employers)
        categories[category] += 1
        rows.append(_review_row(
            event, scan_id, parent_release_id, governed_employers, category))
    true_semantic = [row for row in rows
                     if row["classification"] == "TRUE_SEMANTIC_REVIEW"]
    needs_review_events = [event for event in events
                           if event.get("action") == "NEEDS_REVIEW"]
    reason_counts = Counter(reason for event in needs_review_events
                            for reason in (_reasons(event) or ["<unspecified>"]))
    unique_roots = {_event_root(event) for event in needs_review_events}
    change_events = [event for event in events
                     if event.get("action") in {"NEW", "UPDATED", "UNCHANGED"}]
    diff = _diff_audit(events, previous_snapshot)
    closed_count = int(_mapping(delta.get("counts")).get("closed") or 0)
    missing_pending = [event for event in needs_review_events
                       if _reasons(event) == ["CONSECUTIVE_MISSING_PENDING"]]
    closure_thresholds = sorted({
        int(_mapping(event.get("evidence")).get("threshold") or 0)
        for event in missing_pending})
    if closed_count:
        zero_closed_reason = "NOT_APPLICABLE_CLOSED_EVENTS_PRESENT"
    elif missing_pending and all(
            int(_mapping(event.get("evidence")).get("missing_successes") or 0)
            < int(_mapping(event.get("evidence")).get("threshold") or 0)
            for event in missing_pending):
        zero_closed_reason = (
            "CLOSURE_DETECTION_RAN;_ALL_HEALTHY_MISSES_BELOW_CONSECUTIVE_THRESHOLD_"
            + "_OR_".join(str(value) for value in closure_thresholds))
    else:
        zero_closed_reason = "NO_EXPLICIT_OR_THRESHOLD_CLOSURE_EVIDENCE"
    counts = {key: int(value) for key, value in _mapping(delta.get("counts")).items()}
    review_reconciliation = sum(categories.values()) == len(review_events)
    report = {
        "audit_version": AUDIT_VERSION,
        "status": "PASS" if review_reconciliation and not diff[
            "identity_drift_detected"] else "FAIL_CLOSED",
        "release_id": parent_release_id,
        "scan_id": scan_id,
        "counts": counts,
        "review": {
            "input_rows": counts.get("needs_review", 0),
            "unique_roots": len(unique_roots),
            "deterministic_resolved": categories["DETERMINISTIC_RESOLVABLE"],
            "governance_reused": categories["REUSE_EXISTING_GOVERNANCE"],
            "known_safe_new_quarantine": categories["KNOWN_SAFE_NEW_QUARANTINE"],
            "true_semantic_review": categories["TRUE_SEMANTIC_REVIEW"],
            "source_fetch_failed": categories["SOURCE_FETCH_FAILED"],
            "invalid": categories["INVALID"],
            "classification_reconciliation": review_reconciliation,
            "needs_review_by_source": _source_counts(events, "NEEDS_REVIEW"),
            "needs_review_by_reason": dict(sorted(reason_counts.items())),
            "rows": rows,
        },
        "summary": {
            "new_by_source": _source_counts(events, "NEW"),
            "updated_by_source": _source_counts(events, "UPDATED"),
            "new_by_company_top20": _company_top(events, "NEW"),
            "updated_by_company_top20": _company_top(events, "UPDATED"),
            "location_distribution": _distribution(change_events, "location"),
            "industry_distribution": _distribution(change_events, "industry"),
            "suspicious_spikes": diff["suspicious_spikes"],
        },
        "diff_audit": {
            **diff,
            "zero_closed_reason": zero_closed_reason,
            "closure_detection_ran": bool(missing_pending or closed_count),
            "diff_correctness_gate": (
                "FAIL_CLOSED" if diff["identity_drift_detected"] else "PASS"),
        },
        "web_gpt_handoff_required": bool(true_semantic),
        "true_semantic_rows": true_semantic,
    }
    return report


def _sheet_for_row(row: Mapping[str, Any]) -> str:
    reasons = set(_text(row.get("reason")).split(";"))
    if reasons & EMPLOYER_REASONS:
        return "Employer Review"
    if reasons & LOCATION_REASONS:
        return "Job Location Review"
    if reasons & INDUSTRY_REASONS:
        return "Industry Review"
    if reasons & NATURE_REASONS:
        return "Enterprise Nature Review"
    return "Conflicts"


def write_webgpt_handoff(report: Mapping[str, Any], path: Path) -> dict[str, Any]:
    rows = list(report.get("true_semantic_rows") or [])
    if not rows:
        raise ValueError("WEB_GPT_HANDOFF_NOT_REQUIRED")
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
    except ImportError as exc:
        raise RuntimeError("openpyxl is required for Web GPT handoff") from exc
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook = Workbook()
    summary = workbook.active
    summary.title = "Summary"
    summary.append(["field", "value"])
    for key, value in (
            ("audit_version", report.get("audit_version")),
            ("release_id", report.get("release_id")),
            ("scan_id", report.get("scan_id")),
            ("input_rows", len(rows)),
            ("input_roots", len({row["stable_root_job_id"] for row in rows})),
            ("instructions", "Fill decisions only; never invent production IDs.")):
        summary.append([key, value])
    fields = list(rows[0])
    sheets = {}
    for name in (
            "Employer Review", "Job Location Review", "Industry Review",
            "Enterprise Nature Review", "Conflicts"):
        sheet = workbook.create_sheet(name)
        sheet.append(fields)
        sheets[name] = sheet
    for row in rows:
        sheets[_sheet_for_row(row)].append([row.get(field, "") for field in fields])
    for sheet in workbook.worksheets:
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="1F4E78")
        for column in sheet.columns:
            letter = column[0].column_letter
            width = min(max(len(str(cell.value or "")) for cell in column) + 2, 60)
            sheet.column_dimensions[letter].width = max(width, 12)
    workbook.save(path)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return {
        "input_file": str(path),
        "input_rows": len(rows),
        "input_roots": len({row["stable_root_job_id"] for row in rows}),
        "sha256": digest,
    }


def _read_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError("JSON_OBJECT_REQUIRED:" + str(path))
    return value


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--release-dir", required=True)
    parser.add_argument("--baseline-dir", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--timestamp", required=True)
    parser.add_argument("--expected-release-id")
    parser.add_argument("--expected-scan-id")
    args = parser.parse_args()
    release_dir = Path(args.release_dir).resolve()
    baseline_dir = Path(args.baseline_dir).resolve()
    output_dir = Path(args.output_dir).resolve()
    release = pipeline.verify_release(release_dir, require_approved=False)
    manifest = release["manifest"]
    if args.expected_release_id and manifest.get("release_id") != args.expected_release_id:
        raise ValueError("RELEASE_ID_MISMATCH")
    if args.expected_scan_id and manifest.get("source_scan_id") != args.expected_scan_id:
        raise ValueError("SCAN_ID_MISMATCH")
    previous_snapshot = _read_json(baseline_dir / "snapshot.json")
    governance_path = baseline_dir / "governance.json"
    governance = _read_json(governance_path) if governance_path.is_file() else {}
    report = audit_release(release, previous_snapshot, governance)
    output_dir.mkdir(parents=True, exist_ok=True)
    report_path = output_dir / ("first-daily-release-review-" + args.timestamp + ".json")
    report_text = json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    report_path.write_text(report_text, encoding="utf-8")
    handoff = None
    if report["web_gpt_handoff_required"]:
        handoff = write_webgpt_handoff(
            report,
            output_dir / ("first-daily-needs-review-" + args.timestamp + ".xlsx"))
    result = {
        "status": report["status"],
        "report": str(report_path),
        "report_sha256": hashlib.sha256(report_text.encode("utf-8")).hexdigest(),
        "web_gpt_handoff_required": report["web_gpt_handoff_required"],
        "handoff": handoff,
    }
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
