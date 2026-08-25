#!/usr/bin/env python3
"""Derive the row-level V3 residual set from frozen audit artifacts.

This is an evidence join, not a classifier.  The 695 roots come from the
read-only V2 residual query; the only roots removed are the exact 9 + 40 + 10
root keys recorded as closed by the V3 dry-run payload.  A later sidecar
builder supplies public-job membership from the production projection.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _rows(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [dict(item) for item in value if isinstance(item, dict)]


def derive(query_path: Path, payload_path: Path) -> dict[str, Any]:
    query = json.loads(query_path.read_text(encoding="utf-8"))
    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    query_rows = _rows(query.get("rows")) if isinstance(query, dict) else []
    if len(query_rows) != 695:
        raise ValueError(f"V3 residual query row count is {len(query_rows)}, expected 695")
    query_roots = [str(row.get("root") or "").strip() for row in query_rows]
    if not all(query_roots) or len(set(query_roots)) != len(query_roots):
        raise ValueError("V3 residual query root keys are missing or duplicated")

    groups = {
        "no_match_resolved": _rows(payload.get("no_match_resolved")),
        "internal_resolved": _rows(payload.get("internal_resolved")),
        "conflict_merge_plan": _rows(payload.get("conflict_merge_plan")),
    }
    closed_by_group: dict[str, list[str]] = {}
    for name, rows in groups.items():
        roots = [str(row.get("stable_root_job_id") or "").strip() for row in rows]
        if not all(roots) or len(set(roots)) != len(roots):
            raise ValueError(f"V3 closure group {name} has missing/duplicate roots")
        closed_by_group[name] = roots

    closed = set().union(*(set(values) for values in closed_by_group.values()))
    if len(closed) != 59:
        raise ValueError(f"V3 closure root count is {len(closed)}, expected 59")
    if any(set(a) & set(b) for i, a in enumerate(closed_by_group.values())
           for b in list(closed_by_group.values())[i + 1:]):
        raise ValueError("V3 closure groups overlap")
    unknown = sorted(closed - set(query_roots))
    if unknown:
        raise ValueError("V3 closure roots are absent from the query: " + ",".join(unknown[:8]))

    residual_rows = []
    for row in query_rows:
        root = str(row.get("root") or "").strip()
        if root in closed:
            continue
        # Preserve every source/query field verbatim except the upstream
        # ``job_id`` alias.  The read-only residual query uses that column for
        # the canonical root key, not for a public opening.  Keep it under an
        # audit-only name so downstream sidecar builders cannot mistake a root
        # key for a child membership claim.
        residual = dict(row)
        if "job_id" in residual:
            residual["source_query_job_id"] = residual.pop("job_id")
        # The upstream read-only query calls this column ``root``; normalize
        # only the stable-key alias expected by the sidecar builder.  The
        # original query value remains untouched for auditability.
        residual["stable_root_job_id"] = root
        residual["v3_residual_status"] = "EMPLOYER_UNRESOLVED_AFTER_V3"
        residual["reason_codes"] = ["EMPLOYER_UNRESOLVED_AFTER_V3"]
        residual_rows.append(residual)
    if len(residual_rows) != 636:
        raise ValueError(f"derived residual root count is {len(residual_rows)}, expected 636")

    return {
        "artifact_type": "V3_RESIDUAL_ROOT_MEMBERSHIP",
        "derivation_version": "v3-residual-membership-v2-root-job-id-audit-only",
        "query_input": {
            "path": str(query_path.resolve()),
            "sha256": sha256(query_path),
            "rows": len(query_rows),
        },
        "v3_payload_input": {
            "path": str(payload_path.resolve()),
            "sha256": sha256(payload_path),
        },
        "input_root_count": len(query_roots),
        "closed_root_groups": {
            name: {"count": len(roots), "roots": sorted(roots)}
            for name, roots in closed_by_group.items()
        },
        "closed_root_count": len(closed),
        "residual_root_count": len(residual_rows),
        "residual_rows": residual_rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--query", required=True, type=Path)
    parser.add_argument("--payload", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    result = derive(args.query, args.payload)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    args.out.chmod(0o600)
    print(json.dumps({
        "status": "PASS",
        "input_roots": result["input_root_count"],
        "closed_roots": result["closed_root_count"],
        "residual_roots": result["residual_root_count"],
        "out": str(args.out.resolve()),
    }, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
