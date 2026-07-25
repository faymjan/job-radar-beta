#!/usr/bin/env python3
"""Apply the additive phase-one graduate-employment schema with count guards."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import graduate_data
import store


PROTECTED = ("jobs", "job_openings", "job_source_records", "users", "applications")


def counts():
    c = store.conn()
    result = {table: c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
              for table in PROTECTED}
    c.close()
    return result


if __name__ == "__main__":
    before = counts()
    store.init_db()
    employers = graduate_data.seed_employers()
    mappings = graduate_data.seed_source_mappings()
    after = counts()
    if before != after:
        raise SystemExit(f"protected_count_changed:{before!r}:{after!r}")
    print(json.dumps({
        "migration": "20260725_graduate_employment_phase1",
        "additive": True, "before": before, "after": after,
        "employers": employers, "sourceMappings": mappings,
    }, ensure_ascii=False, indent=2))
