#!/usr/bin/env python3
"""Refresh DB-free WPS opening artifacts after deterministic splitter changes."""

import argparse
import collections
import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "app"))

import opening_normalization


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, payload):
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def relative(path):
    return str(path.resolve().relative_to(ROOT))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--normalized", type=Path, required=True)
    parser.add_argument("--lineage", type=Path, required=True)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--checkpoint", type=Path, required=True)
    args = parser.parse_args()

    normalized = load(args.normalized)
    lineage = load(args.lineage)
    receipt = load(args.receipt)
    checkpoint = load(args.checkpoint)
    generated_at = datetime.now(ZoneInfo("Asia/Shanghai")).replace(
        microsecond=0).isoformat()

    candidates = []
    parent_candidates = {}
    methods = collections.Counter()
    for job in normalized.get("normalized_jobs") or []:
        job_candidates = opening_normalization.candidates_for_record(job)
        for candidate in job_candidates:
            candidate.update({
                "parent_job_id": job["job_id"],
                "company": job.get("company") or "",
                "location": job.get("location") or "",
                "batch": job.get("batch") or "",
                "apply_url": job.get("apply_url") or "",
                "notice_url": job.get("notice_url") or "",
                "deadline_status": job.get("deadline_status") or "UNKNOWN",
                "source_document_id": job.get("source_document_id") or "",
                "source_sheet_id": job.get("source_sheet_id") or "",
                "source_row_numbers": job.get("source_row_numbers") or [],
            })
            methods[candidate["method"]] += 1
            candidates.append(candidate)
        ids = [candidate["opening_id"] for candidate in job_candidates]
        job["opening_candidate_ids"] = ids
        parent_candidates[job["job_id"]] = ids

    candidates.sort(key=lambda item: item["opening_id"])
    normalized["generated_at"] = generated_at
    normalized["opening_extraction_version"] = opening_normalization.EXTRACTION_VERSION
    normalized["opening_candidates"] = candidates
    counts = normalized["counts"]
    counts["opening_candidates"] = len(candidates)
    counts["parents_with_opening_candidates"] = sum(
        bool(value) for value in parent_candidates.values())
    counts["parents_without_accepted_opening_candidates"] = (
        len(parent_candidates) - counts["parents_with_opening_candidates"])
    counts["candidate_methods"] = dict(sorted(methods.items()))

    lineage["generated_at"] = generated_at
    lineage["counts"]["opening_candidates"] = len(candidates)
    for row in lineage.get("lineage") or []:
        row["opening_candidate_ids"] = parent_candidates.get(
            row.get("structured_job_id"), [])

    write(args.normalized, normalized)
    write(args.lineage, lineage)

    classification = receipt.get("parser_validation")
    if not isinstance(classification, dict):
        raise ValueError("receipt parser_validation must be an object")
    classification["opening_extraction_version"] = opening_normalization.EXTRACTION_VERSION
    classification["opening_candidate_count"] = len(candidates)
    classification["parents_without_accepted_opening_candidates"] = counts[
        "parents_without_accepted_opening_candidates"]
    classification["normalized_output_sha256"] = sha256(args.normalized)
    classification["lineage_output_sha256"] = sha256(args.lineage)
    write(args.receipt, receipt)

    checkpoint["completed_at"] = generated_at
    checkpoint["opening_candidates"] = len(candidates)
    checkpoint["artifact_sha256"][relative(args.normalized)] = sha256(args.normalized)
    checkpoint["artifact_sha256"][relative(args.lineage)] = sha256(args.lineage)
    checkpoint["artifact_sha256"][relative(args.receipt)] = sha256(args.receipt)
    checkpoint["notes"] = [
        note.replace("opening-split-v9", opening_normalization.EXTRACTION_VERSION)
        for note in checkpoint.get("notes") or []
    ]
    write(args.checkpoint, checkpoint)

    print(json.dumps({
        "opening_extraction_version": opening_normalization.EXTRACTION_VERSION,
        "structured_jobs": len(parent_candidates),
        "parents_with_candidates": counts["parents_with_opening_candidates"],
        "opening_candidates": len(candidates),
        "unresolved_parents": counts["parents_without_accepted_opening_candidates"],
        "normalized_sha256": sha256(args.normalized),
        "lineage_sha256": sha256(args.lineage),
        "receipt_sha256": sha256(args.receipt),
        "checkpoint_sha256": sha256(args.checkpoint),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
