#!/usr/bin/env python3
"""Explicit rollback for the *new* fusion asset rows only.

This does not touch production jobs, legacy source records, users, applications
or the immutable spreadsheet version history.  ``--confirm`` is required so a
normal deployment cannot accidentally remove the pilot asset layer.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import store


TABLES = (
    "job_match_confidence",
    "job_field_enrichment",
    "job_quality_scores",
    "fusion_source_job_record",
    "fusion_canonical_jobs",
    "employer_entity_mapping",
    "source_import_batch",
    "raw_job_source_record",
    "data_enrichment_queue",
)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--confirm", action="store_true",
                        help="确认只清理融合资产层，不影响旧生产表")
    args = parser.parse_args()
    if not args.confirm:
        raise SystemExit("rollback_requires_--confirm")
    store.init_db()
    c = store.conn()
    before = {table: c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
              for table in TABLES}
    for table in TABLES:
        c.execute(f"DELETE FROM {table}")
    c.commit()
    c.close()
    print(json.dumps({"rollback": "20260725_data_fusion_phase1",
                      "deleted_only_from": list(TABLES), "before": before},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
