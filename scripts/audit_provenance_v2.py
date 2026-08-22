#!/usr/bin/env python3
"""Audit a normalized GPT governance payload under provenance-v2."""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import governance_import


def file_sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("payload")
    parser.add_argument("--patch-rows", required=True)
    parser.add_argument("--previous-failure-count", type=int, default=547)
    parser.add_argument("--expected-payload-sha", default="")
    parser.add_argument("--report", default="")
    args = parser.parse_args(argv)
    payload_path = Path(args.payload)
    patch_path = Path(args.patch_rows)
    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    patch = json.loads(patch_path.read_text(encoding="utf-8"))
    payload_sha = file_sha(payload_path)
    patch_keys = {(str(row.get("kind") or "").strip(), str(row.get("key") or "").strip()) for row in patch}
    validation = governance_import.validate_payload(payload)
    modes = collections.Counter(
        str(row.get("evidence", {}).get("provenance_mode") or "EXTERNAL_URL")
        for row in payload.get("rows", [])
    )
    effective_internal = sum(count for mode, count in modes.items() if mode != "EXTERNAL_URL")
    patch_internal = sum(1 for row in patch if row.get("recommended_provenance_mode") != "EXTERNAL_URL")
    inferred_internal = sum(
        1 for row in payload.get("rows", [])
        if row.get("evidence", {}).get("inferred_from_policy") is True
    )
    report = {
        "ok": bool(validation.get("ok")) and len(patch) == args.previous_failure_count,
        "contract_version": "provenance-v2",
        "payload_sha256": payload_sha,
        "expected_payload_sha256": args.expected_payload_sha,
        "payload_sha_verify": (not args.expected_payload_sha or payload_sha == args.expected_payload_sha),
        "previous_invalid_provenance": args.previous_failure_count,
        "provenance_patch_rows": len(patch),
        "revalidated_internal_provenance": patch_internal,
        "effective_internal_provenance": effective_internal,
        "unpatched_policy_repaired": inferred_internal,
        "remaining_invalid_provenance": len(validation.get("errors") or []),
        "validation": validation,
        "mode_counts": dict(sorted(modes.items())),
        "patch_key_count": len(patch_keys),
    }
    if args.report:
        Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] and report["payload_sha_verify"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
