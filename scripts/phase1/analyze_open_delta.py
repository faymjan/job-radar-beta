#!/usr/bin/env python3
"""Classify the exact-OPEN set delta without collapsing it to one count."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


CLOSED_MARKERS = ("关闭", "已结束", "停止招聘", "暂停招聘", "closed")


def load_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text(
        encoding="utf-8").splitlines() if line.strip().startswith("{")]


def sources(item):
    value = item.get("sources") or []
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = [value]
    return [str(source) for source in value]


def classify_removed(item):
    recruit = str(item.get("recruit_status") or "").casefold()
    if item.get("status") == "OFFICIAL_CLOSED" or any(
            marker in recruit for marker in CLOSED_MARKERS):
        return "explicitly_closed"
    if item.get("status") == "EXPIRED":
        return "reasonable_deadline_expiry"
    if item.get("status") == "UNKNOWN":
        return "status_parse_error"
    return "other"


def sample(items, limit=5):
    return [{
        "jobId": item.get("job_id"),
        "company": item.get("company"),
        "position": item.get("position"),
        "status": item.get("status"),
        "deadlineAt": item.get("deadline_at"),
        "deadlineRaw": item.get("deadline_raw"),
        "sources": sources(item),
    } for item in items[:limit]]


def analyze(before_count, after_count, removed, added, added_before):
    categories = {
        key: [] for key in (
            "explicitly_closed", "reasonable_deadline_expiry",
            "status_parse_error", "source_restricted", "other")
    }
    for item in removed:
        categories[classify_removed(item)].append(item)

    old_added_ids = {item.get("job_id") for item in added_before}
    added_new = [item for item in added if item.get("job_id") not in old_added_ids]
    added_reclassified = [item for item in added if item.get("job_id") in old_added_ids]
    removed_other = categories["other"]
    net = {
        "explicitly_closed": -len(categories["explicitly_closed"]),
        "reasonable_deadline_expiry": -len(categories["reasonable_deadline_expiry"]),
        "status_parse_error": -len(categories["status_parse_error"]),
        "source_restricted": 0,
        "other": len(added) - len(removed_other),
    }
    if sum(net.values()) != after_count - before_count:
        raise ValueError("category net contributions do not reconcile")
    return {
        "beforeExactOpen": before_count,
        "afterExactOpen": after_count,
        "netDelta": after_count - before_count,
        "grossSetChange": {
            "removedFromExactOpen": len(removed),
            "addedToExactOpen": len(added),
            "newFreshJobsAddedToExactOpen": len(added_new),
            "existingJobsReclassifiedToExactOpen": len(added_reclassified),
        },
        "categoryCounts": {
            key: {
                "removed": len(categories[key]),
                "added": len(added) if key == "other" else 0,
                "netContribution": net[key],
                "samples": sample(categories[key]),
            } for key in categories
        },
        "addedSamples": sample(added),
        "interpretation": (
            "Exact OPEN is one deadline bucket, not the full active/public set. "
            "CLOSING_SOON and DUE_TODAY remain active but leave this exact bucket."
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before-count", type=int, required=True)
    parser.add_argument("--after-count", type=int, required=True)
    parser.add_argument("--removed-after", required=True)
    parser.add_argument("--added-after", required=True)
    parser.add_argument("--added-before", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    result = analyze(
        args.before_count, args.after_count,
        load_jsonl(args.removed_after), load_jsonl(args.added_after),
        load_jsonl(args.added_before))
    Path(args.output).write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    raise SystemExit(main())
