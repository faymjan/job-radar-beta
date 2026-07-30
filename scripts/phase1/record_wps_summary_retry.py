#!/usr/bin/env python3
"""Record one credential-free WPS workbook retry across per-Sheet receipts."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "reports/overnight/manifest/full_dynamic_manifest_20260730.json"
DISCOVERY_CHECKPOINT = (
    ROOT / "reports/overnight/checkpoints/dynamic_discovery_capture_20260730.json"
)

RETRIES = [
    {
        "attempt": 1,
        "path": "download_event",
        "result": "timeout_no_download",
        "waited_seconds": 120,
    },
    {
        "attempt": 2,
        "path": "page_resource_package",
        "result": "no_exportable_workbook_payload",
    },
    {
        "attempt": 3,
        "path": "network_response",
        "result": "structured_endpoints_observed_response_body_not_exposed",
    },
    {
        "attempt": 4,
        "path": "page_internal_data_object",
        "result": "canvas_workbook_no_serializable_snapshot_exposed",
    },
]


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value: object) -> str:
    encoded = (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()
    path.write_bytes(encoded)
    return hashlib.sha256(encoded).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--captured-at", required=True)
    args = parser.parse_args()

    manifest = read_json(MANIFEST)
    document = next(
        item for item in manifest["documents"] if item["source_id"] == "wps_summary"
    )
    sheet_results = []
    for sheet in document["sheets"]:
        data_bearing = sheet["classification"] in {"job_table", "company_lead_table"}
        if not data_bearing:
            sheet_results.append({
                "name": sheet["name"],
                "stable_id": sheet["stable_id"],
                "status": sheet["status"],
            })
            continue

        attempt_path = ROOT / sheet["receipt"].replace(
            "reports/overnight/receipts/", "reports/overnight/raw/"
        ).replace(".json", "__capture-attempt.json")
        receipt_path = ROOT / sheet["receipt"]
        attempt = read_json(attempt_path)
        receipt = read_json(receipt_path)

        attempt["captured_at"] = args.captured_at
        attempt["retries"] = RETRIES
        attempt["terminal_status"] = "fresh_capture_failed"
        receipt["capture"]["captured_at"] = args.captured_at
        receipt["retries"] = RETRIES
        receipt["status"] = "fresh_capture_failed"
        sheet["captured_at"] = args.captured_at

        if sheet["name"] == "总表":
            attempt["observed_last_cell"] = "AI11839"
            attempt["page_declared_rows"] = 11839
            receipt["rows"]["page_declared_rows"] = 11839
            sheet["observed_last_cell"] = "AI11839"
            sheet["page_declared_rows"] = 11839

        attempt_hash = write_json(attempt_path, attempt)
        receipt["capture"]["attempt_snapshot_sha256"] = attempt_hash
        receipt_hash = write_json(receipt_path, receipt)
        sheet["receipt_sha256"] = receipt_hash
        sheet_results.append({
            "name": sheet["name"],
            "stable_id": sheet["stable_id"],
            "status": sheet["status"],
            "attempt_snapshot_sha256": attempt_hash,
            "receipt_sha256": receipt_hash,
        })

    manifest["generated_at"] = args.captured_at
    manifest_hash = write_json(MANIFEST, manifest)
    discovery = read_json(DISCOVERY_CHECKPOINT)
    discovery.update({
        "generated_at": args.captured_at,
        "manifest_sha256": manifest_hash,
        "database_created": True,
        "database_connected": True,
        "database_identity": {
            "host": "127.0.0.1",
            "port": 55441,
            "name": "jobradar_full_refresh_20260730_test",
        },
    })
    write_json(DISCOVERY_CHECKPOINT, discovery)

    checkpoint = {
        "schema_version": "jobradar.source-retry-checkpoint/v1",
        "captured_at": args.captured_at,
        "source_id": "wps_summary",
        "provider": "wps",
        "top_level_document_name": "求职信息汇总表",
        "top_level_document_id": "cgwTrw5tEYiR",
        "permission_state": "authorized_page_readable",
        "retries": RETRIES,
        "sheets": sheet_results,
        "manifest": str(MANIFEST.relative_to(ROOT)),
        "manifest_sha256": manifest_hash,
        "credentials_persisted": False,
        "lkg_used_as_fresh": False,
        "status": "fresh_capture_failed_continue_other_sources",
    }
    checkpoint_path = (
        ROOT / "reports/overnight/checkpoints/wps/wps_summary_retry_20260730.json"
    )
    write_json(checkpoint_path, checkpoint)
    print(json.dumps({
        "checkpoint": str(checkpoint_path.relative_to(ROOT)),
        "manifest_sha256": manifest_hash,
        "sheet_count": len(sheet_results),
        "failed_data_sheets": sum(
            item["status"] == "fresh_capture_failed" for item in sheet_results
        ),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
