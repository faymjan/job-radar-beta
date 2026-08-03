#!/usr/bin/env python3
"""Import free-form company verification notes into a read-only dry-run package."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import company_manual_verification as manual  # noqa: E402


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, help="User-returned .csv or .xlsx file")
    parser.add_argument(
        "--output-dir",
        default=str(ROOT / ".runtime/reports"),
        help="Directory for the JSON/CSV/HTML/SQL dry-run package",
    )
    resolver = parser.add_mutually_exclusive_group()
    resolver.add_argument(
        "--database-url",
        default=os.environ.get("JOBRADAR_DATABASE_URL", ""),
        help="Optional PostgreSQL URL; the connection is forced read-only",
    )
    resolver.add_argument(
        "--entity-catalog",
        help="Optional .json/.csv exact-name entity catalog for offline dry-runs",
    )
    return parser.parse_args()


def main():
    options = parse_args()
    input_path = Path(options.input).expanduser().resolve()
    output_dir = Path(options.output_dir).expanduser().resolve()
    if not input_path.is_file():
        raise SystemExit("input file does not exist")

    resolver = manual.NullResolver()
    try:
        if options.database_url:
            resolver = manual.PostgresReadOnlyResolver(options.database_url)
        elif options.entity_catalog:
            resolver = manual.load_catalog(Path(options.entity_catalog).expanduser().resolve())
        rows = manual.read_input(input_path)
        results = manual.structure_rows(rows, resolver=resolver)
        report = manual.build_report(results, input_path, resolver.database_kind)
        paths = manual.write_outputs(report, output_dir)
    finally:
        resolver.close()

    # Deliberately print only counts and report filenames, never notes, URLs, or connection data.
    print(json.dumps({
        "status": "DRY_RUN_COMPLETE",
        "database_modified_count": 0,
        "summary": report["summary"],
        "reports": {name: path.name for name, path in paths.items()},
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
