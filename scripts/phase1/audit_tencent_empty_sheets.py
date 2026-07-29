#!/usr/bin/env python3
"""Classify Tencent sheets with physical rows but zero structured jobs."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path


GUIDANCE_KEYS = {
    "td1:pxm0u9", "td_spring26:ftwtwz", "td_spring26:uou3fn",
    "td4:ev4trx", "td27_delivery:6dipzo", "td_niuma_delivery:o7lb4u",
    "td_niuma_delivery:ffm7do",
}
JOB_BEARING_KEYS = {
    "td_spring26:BB08J2", "td_spring26:697ld1", "td_spring26:7ygb35",
    "td27_delivery:kh2o4d", "td27_delivery:BB08J2",
    "td27_delivery:5zaxmq", "td_niuma_delivery:BB08J2",
    "td_niuma_delivery:8izlxh", "td_niuma_delivery:rg50mb",
}


def file_stats(path):
    raw = path.read_bytes()
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.reader(handle, delimiter="\t"))
    nonempty = sum(
        1 for row in rows if any(str(cell or "").strip() for cell in row))
    return {
        "fileRows": len(rows),
        "nonEmptyFileRows": nonempty,
        "fileSha256": hashlib.sha256(raw).hexdigest(),
    }


def audit(manifest, staging_dir):
    results = []
    for sheet in manifest.get("sheets", []):
        source_id = str(sheet.get("source_id") or "")
        if not source_id.startswith("td"):
            continue
        physical = int(sheet.get("expectedPhysicalRows") or 0)
        if physical <= 0:
            continue
        key = f"{source_id}:{sheet.get('sheet_id') or ''}"
        # The validated fresh report proves the only non-empty Tencent sheet
        # with zero jobs is td27_delivery:BB08J2. The remaining candidates are
        # the manifest's zero-cell sheets.
        if int(sheet.get("clipboardRows") or 0) > 0 and key != "td27_delivery:BB08J2":
            continue
        filename = str(sheet.get("filename") or "")
        path = staging_dir / filename
        stats = file_stats(path) if filename and path.is_file() else {
            "fileRows": 0, "nonEmptyFileRows": 0, "fileSha256": ""}
        expected_hash = str(sheet.get("sha256") or "")
        hash_ok = bool(expected_hash and stats["fileSha256"].startswith(expected_hash))
        if not filename or not path.is_file() or not hash_ok:
            category = "CORRUPT_DATA"
            evidence = "missing file or SHA-256 mismatch"
        elif key in GUIDANCE_KEYS:
            category = "GUIDANCE_NON_JOB"
            evidence = "sheet purpose is instructions, guidance, referral codes, or interview resources"
        elif key in JOB_BEARING_KEYS and stats["nonEmptyFileRows"] == 0:
            category = "DATA_FILE_DAMAGED"
            evidence = (
                "job-bearing sheet has physical rows but the captured TSV contains only "
                "empty cells; quarantine the capture and preserve LKG")
        elif key in JOB_BEARING_KEYS:
            category = "MAPPING_ERROR"
            evidence = (
                "job-bearing sheet contains usable cells but extraction produced no "
                "company+position mapping")
        else:
            category = "EMPTY_DATA_REGION"
            evidence = "validated cells are empty and the sheet is not job-bearing"
        results.append({
            "sourceId": source_id,
            "sheetId": sheet.get("sheet_id") or "",
            "sheetName": sheet.get("sheet_name") or "",
            "physicalRows": physical,
            "structuredJobs": 0,
            "classification": category,
            "publishEligible": False,
            "absenceEligible": False,
            "evidence": evidence,
            "sha256Verified": hash_ok,
            **stats,
        })
    counts = {}
    for item in results:
        counts[item["classification"]] = counts.get(item["classification"], 0) + 1
    for category in (
            "EMPTY_DATA_REGION", "GUIDANCE_NON_JOB", "MAPPING_ERROR",
            "DATA_FILE_DAMAGED", "CORRUPT_DATA"):
        counts.setdefault(category, 0)
    return {"sheetCount": len(results), "classificationCounts": counts, "sheets": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--staging-dir", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    result = audit(manifest, Path(args.staging_dir))
    Path(args.output).write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    raise SystemExit(main())
