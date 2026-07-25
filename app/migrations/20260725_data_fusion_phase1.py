#!/usr/bin/env python3
"""Apply the additive multi-source fusion asset layer.

The script never writes to production ``jobs`` or removes any legacy source
row.  It is safe to run repeatedly; the bounded pilot is deterministic.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import data_fusion
import store


PROTECTED = ("jobs", "job_source_records", "users", "applications")


def counts():
    c = store.conn()
    values = {name: c.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
              for name in PROTECTED}
    c.close()
    return values


if __name__ == "__main__":
    before = counts()
    result = data_fusion.run_fusion(company_limit=100, job_limit=5000)
    after = counts()
    if before != after:
        raise SystemExit(f"protected_count_changed:{before!r}:{after!r}")
    print(json.dumps({
        "migration": "20260725_data_fusion_phase1",
        "additive": True,
        "before": before,
        "after": after,
        "result": {key: value for key, value in result.items() if key != "reports"},
        "reports": result.get("reports", {}),
    }, ensure_ascii=False, indent=2))
