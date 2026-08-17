#!/usr/bin/env python3
"""Build private baseline-recovery evidence and a root-deduplicated review pack.

This program is intentionally local-only.  It reads the encrypted-at-rest
style production governance export created by the read-only exporter and
writes only beneath ``.runtime`` (or a caller-owned ``/tmp`` test directory).
It never opens a database, scans a source, or changes a release ledger.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import os
import stat
import sys
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit, urlunsplit


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import baseline_governance_recovery as recovery


def _text(value: Any) -> str:
    return str(value or "").strip()


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _write_private(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2,
                               sort_keys=True) + "\n", encoding="utf-8")
    path.chmod(0o600)


def _write_private_gzip(path: Path, value: Any) -> None:
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, sort_keys=True,
                  separators=(",", ":"))
        handle.write("\n")
    path.chmod(0o600)


def _safe_review_text(value: Any) -> str:
    text = _text(value)
    return "[withheld internal placeholder]" if recovery.unsafe_public_name(text) else text


def _safe_source_label(value: Any, source_url: Any = "") -> str:
    """Keep a platform label while withholding internal lineage identifiers."""
    text = _text(value)
    if (not text or recovery.unsafe_public_name(text)
            or text.casefold().startswith(("review:", "assignment:", "occurrence:"))):
        return "[withheld internal source reference]"
    # Short opaque registry keys (for example ``fs24``) are not useful to a
    # reviewer.  Prefer the public source hostname when the evidence includes
    # one; otherwise keep the value private rather than exposing an ID.
    if not any(marker in text for marker in (":", ".", "/", " ")):
        try:
            parsed = urlsplit(_text(source_url))
        except ValueError:
            parsed = None
        if parsed and parsed.hostname:
            return parsed.hostname
        return "[withheld internal source reference]"
    return text


def _safe_reason(value: Any) -> str:
    """Render a reason code without leaking private review/source keys."""
    text = _text(value)
    if (not text or text.casefold().startswith((
            "review:", "assignment:", "source:", "occurrence:"))):
        return "governance evidence reference withheld"
    return "governance evidence reference withheld" if recovery.unsafe_public_name(text) else text


def _safe_source_url(value: Any) -> str:
    text = _text(value)
    try:
        parsed = urlsplit(text)
    except ValueError:
        return ""
    if (parsed.scheme.casefold() not in {"http", "https"}
            or not parsed.hostname or parsed.username or parsed.password):
        return ""
    host = parsed.hostname.casefold()
    try:
        port = parsed.port
    except ValueError:
        return ""
    if port and port not in {80, 443}:
        host = host + ":" + str(port)
    # A review needs a safe source reference, never query credentials,
    # tracking values, or opaque internal parameters.
    return urlunsplit((parsed.scheme.casefold(), host, parsed.path or "/", "", ""))


def _source_evidence(payload: Mapping[str, Any]) -> dict[str, list[dict[str, str]]]:
    records: dict[tuple[str, str], list[Mapping[str, Any]]] = defaultdict(list)
    for row in (payload.get("tables") or {}).get("job_source_records", []):
        if isinstance(row, Mapping):
            records[(_text(row.get("source_id")), _text(row.get("job_id")))].append(row)
    result: dict[str, list[dict[str, str]]] = defaultdict(list)
    for occurrence in (payload.get("tables") or {}).get("job_source_occurrences", []):
        if not isinstance(occurrence, Mapping):
            continue
        root = _text(occurrence.get("job_id"))
        source = _text(occurrence.get("source_id"))
        for record in records.get((source, root), []):
            source_url = _safe_source_url(
                record.get("apply_url") or record.get("notice_url"))
            result[root].append({
                "source": _safe_source_label(source, source_url),
                "company": _safe_review_text(record.get("company")),
                "position": _safe_review_text(record.get("position")),
                "location": _safe_review_text(record.get("location")),
                "url": source_url,
            })
    return result


def _review_rows(payload: Mapping[str, Any], result: Mapping[str, Any]) -> list[dict[str, str]]:
    opportunities: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for row in (payload.get("public_projection") or {}).get("opportunities", []):
        if isinstance(row, Mapping):
            opportunities[_text(row.get("root_job_id"))].append(row)
    evidence = _source_evidence(payload)
    categories: dict[str, set[str]] = defaultdict(set)
    reason_by_root: dict[str, set[str]] = defaultdict(set)
    candidates: dict[str, set[str]] = defaultdict(set)
    for row in result["source_identity"]["occurrences"]:
        if row.get("decision") != "AUTO_RESOLVED":
            root = _text(row.get("canonical_job_id"))
            categories[root].add("IDENTITY_REVIEW")
            reason_by_root[root].update(
                _safe_reason(value) for value in
                (row.get("evidence") or [row.get("decision")]))
    for row in result["employer"]["resolutions"]:
        if row.get("decision") == "AUTO_RESOLVED":
            continue
        root = _text(row.get("root_job_id"))
        categories[root].add("CONFLICT_REVIEW" if row.get("decision") == "CONFLICT"
                             else "EMPLOYER_REVIEW")
        reason_by_root[root].update(
            _safe_reason(value) for value in
            (row.get("evidence_references") or [row.get("decision")]))
        candidates[root].update(
            _safe_review_text(value) for value in row.get("source_names") or []
            if not recovery.unsafe_public_name(value))
    for row in result["internal_names"]["resolutions"]:
        if row.get("decision") != "AUTO_RESOLVED":
            root = _text(row.get("root_job_id"))
            categories[root].add("INTERNAL_NAME_REVIEW")
            reason_by_root[root].add("no_safe_governed_display_name")
    for row in result["baseline"].get("quarantine", []):
        root = _text(row.get("root_job_id"))
        if root and not categories[root]:
            categories[root].add("IDENTITY_REVIEW")
        reason_by_root[root].update(
            _safe_reason(value) for value in (row.get("reason_codes") or []))
    for root in sorted(categories):
        public_rows = opportunities.get(root, [])
        display = _safe_review_text(public_rows[0].get("company")) if public_rows else ""
        positions = sorted({_safe_review_text(row.get("position"))
                            for row in public_rows if _text(row.get("position"))})
        locations = sorted({_safe_review_text(row.get("location"))
                            for row in public_rows if _text(row.get("location"))})
        source_rows = evidence.get(root, [])
        sources = sorted({row["source"] for row in source_rows if row["source"]})
        urls = sorted({row["url"] for row in source_rows if row["url"]})
        source_names = sorted({row["company"] for row in source_rows if row["company"]})
        yield {
            "review_category": ";".join(sorted(categories[root])),
            "current_display_name": display,
            "job_titles": " | ".join(positions[:8]),
            "locations": " | ".join(locations[:8]),
            "sources": " | ".join(
                _safe_source_label(value) for value in sources[:8]),
            "source_urls": " | ".join(urls[:8]),
            "source_company_evidence": " | ".join(source_names[:8]),
            "candidate_subjects": " | ".join(sorted(candidates[root])[:8]),
            "why_machine_cannot_decide": " | ".join(sorted(reason_by_root[root])[:8]),
            "recommended_action": "Confirm source identity/employer/display linkage; keep current public state frozen until confirmed.",
        }


def _write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    fields = [
        "review_category", "current_display_name", "job_titles", "locations",
        "sources", "source_urls", "source_company_evidence", "candidate_subjects",
        "why_machine_cannot_decide", "recommended_action",
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    path.chmod(0o600)


def _assert_private(path: Path) -> None:
    resolved = path.resolve()
    allowed = ((ROOT / ".runtime").resolve(), Path("/tmp").resolve())
    if not any(resolved == parent or parent in resolved.parents for parent in allowed):
        raise ValueError("output must stay under .runtime or /tmp")


def build(input_path: Path, output_dir: Path) -> dict[str, Any]:
    _assert_private(output_dir)
    if output_dir.exists():
        raise ValueError("output directory already exists")
    with gzip.open(input_path, "rt", encoding="utf-8") as handle:
        payload = json.load(handle)
    if payload.get("schema_version") != "0027":
        raise ValueError("expected schema version 0027")
    if (payload.get("provenance") or {}).get("read_only") is not True:
        raise ValueError("input does not prove a read-only export")
    summary = payload.get("summary") or {}
    reported_missing = summary.get("active_public_occurrences")
    if reported_missing is None:
        reported_missing = summary.get("active_occurrence_count")
    if reported_missing is None:
        reported_missing = sum(
            1 for row in (payload.get("tables") or {}).get(
                "job_source_occurrences", [])
            if isinstance(row, Mapping) and row.get("active") in (True, 1, "1", "true", "True"))
    result = recovery.recover_governance(
        payload,
        reported_missing=int(reported_missing or 0),
        expected_public_jobs=len((payload.get("public_projection") or {}).get("opportunities") or []),
        expected_public_companies=len((payload.get("public_projection") or {}).get("companies") or []),
    )
    candidate = recovery.build_scanner_compatible_candidate(
        payload, result["source_identity"], result["employer"], result["internal_names"],
        created_at=_text((payload.get("provenance") or {}).get("exported_at")))
    temporary = Path(tempfile.mkdtemp(prefix=".baseline-review-", dir=str(output_dir.parent)))
    temporary.chmod(0o700)
    try:
        resolution = {
            "format_version": 1,
            "source_identity": result["source_identity"],
            "employer": result["employer"],
            "internal_names": result["internal_names"],
            "residual_root_overlap": result["residual_root_overlap"],
            "quarantine": result["baseline"]["quarantine"],
        }
        _write_private(temporary / "baseline-governance-resolution.json", resolution)
        _write_private_gzip(temporary / "baseline-candidate.json.gz", {
            "baseline": result["baseline"], "scanner_candidate": candidate,
        })
        review_rows = list(_review_rows(payload, result))
        _write_csv(temporary / "daytime-review.csv", review_rows)
        summary = {
            "format_version": 1,
            "input_sha256": _sha256(input_path),
            "baseline_audit": result["baseline"]["audit"],
            "residual_root_overlap": result["residual_root_overlap"],
            "scanner_candidate": {
                "status": candidate["status"],
                "compatibility": candidate["compatibility"],
                "metrics": candidate["metrics"],
            },
            "review_root_count": len(review_rows),
            "production_database_write_count": 0,
            "real_scan_run": False,
        }
        _write_private(temporary / "summary.json", summary)
        markdown = "\n".join((
            "# Daytime Baseline Review",
            "",
            f"- Unique residual roots: {result['residual_root_overlap']['unique_residual_root_count']}",
            f"- Quarantined roots: {result['baseline']['audit']['quarantined_root_count']}",
            f"- Quarantined public openings: {candidate['metrics']['quarantined_public_jobs']}",
            f"- Scanner candidate: {candidate['status']}",
            f"- Full-baseline gate: {result['baseline']['audit']['production_equivalent_baseline']}",
            "",
            "Review `daytime-review.csv` by root; no internal IDs are included in that CSV.",
            "`manifest.sha256` is the external verifier for the immutable manifest.",
            "",
        ))
        (temporary / "DAYTIME_REVIEW.md").write_text(markdown, encoding="utf-8")
        (temporary / "DAYTIME_REVIEW.md").chmod(0o600)
        payload_files = sorted(item for item in temporary.iterdir() if item.is_file())
        checksums = "\n".join(
            f"{_sha256(item)}  {item.name}" for item in payload_files) + "\n"
        (temporary / "checksums.sha256").write_text(checksums, encoding="ascii")
        (temporary / "checksums.sha256").chmod(0o600)
        manifest = {
            "artifact_type": "LOCAL_BASELINE_GOVERNANCE_REVIEW",
            "format_version": 1,
            "source_export_sha256": _sha256(input_path),
            "schema_version": "0027",
            "read_only_source": True,
            "manifest_digest_path": "manifest.sha256",
            "files": {item.name: _sha256(item) for item in
                      sorted(temporary.iterdir()) if item.is_file()},
        }
        _write_private(temporary / "manifest.json", manifest)
        manifest_sha256 = _sha256(temporary / "manifest.json")
        (temporary / "manifest.sha256").write_text(
            manifest_sha256 + "  manifest.json\n", encoding="ascii")
        (temporary / "manifest.sha256").chmod(0o600)
        os.replace(temporary, output_dir)
    except Exception:
        import shutil
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    return {
        "output_dir": str(output_dir.resolve()),
        "artifact_sha256": _sha256(output_dir / "manifest.json"),
        "manifest_sha256": _sha256(output_dir / "manifest.json"),
        "summary": summary,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-gzip", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(build(args.input_gzip, args.output_dir), ensure_ascii=False,
                         indent=2, sort_keys=True))
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "FAIL_CLOSED", "error": str(exc)},
                         ensure_ascii=False), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
