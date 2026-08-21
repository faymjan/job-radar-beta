#!/usr/bin/env python3
"""Validate a sanitized GPT result JSON and print a no-write import plan."""

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))

import governance_handoff


def main(argv=None):
    parser = argparse.ArgumentParser(description="dry-run GPT governance result validator")
    parser.add_argument("--kind", required=True, choices=tuple(governance_handoff.KIND_FIELDS))
    parser.add_argument("--input-json", required=True)
    parser.add_argument("--existing-json", default="", help="optional key -> existing fact map")
    args = parser.parse_args(argv)
    payload = json.load(open(args.input_json, "r", encoding="utf-8"))
    if isinstance(payload, dict):
        payload = payload.get(args.kind) or payload.get("rows") or []
    existing = {}
    if args.existing_json:
        existing = json.load(open(args.existing_json, "r", encoding="utf-8"))
    result = governance_handoff.dry_run_import(args.kind, payload, existing)
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
