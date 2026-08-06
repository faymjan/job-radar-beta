#!/usr/bin/env python3
"""Generate the read-only second-stage dry-run for a confirmed mapping workbook."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import company_confirmed_mapping as confirmed  # noqa: E402


def parse_args():
    stage_one = ROOT / ".runtime/reports/company-manual-verification-filled-20260804"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, help="Confirmed .xlsx workbook")
    parser.add_argument(
        "--prior-dry-run",
        default=str(stage_one / "company-manual-verification-dry-run.json"),
    )
    parser.add_argument(
        "--prior-hierarchy",
        default=str(stage_one / "company-organization-hierarchy-review.json"),
    )
    parser.add_argument("--original-manual-input", required=True)
    parser.add_argument(
        "--output-dir",
        default=str(ROOT / ".runtime/reports/company-manual-verification-confirmed-mapping-20260804"),
    )
    return parser.parse_args()


def main():
    options = parse_args()
    report, paths = confirmed.run_confirmed_mapping_dry_run(
        Path(options.input).expanduser().resolve(),
        Path(options.prior_dry_run).expanduser().resolve(),
        Path(options.prior_hierarchy).expanduser().resolve(),
        Path(options.original_manual_input).expanduser().resolve(),
        Path(options.output_dir).expanduser().resolve(),
    )
    print(json.dumps({
        "status": "SECOND_STAGE_DRY_RUN_COMPLETE",
        "database_modified_count": 0,
        "migration_executed": False,
        "summary": report["summary"],
        "reports": {name: path.name for name, path in paths.items()},
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
