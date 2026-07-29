#!/usr/bin/env python3
"""Guarded whole-catalog audit against a disposable PostgreSQL snapshot."""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
sys.path.insert(0, os.path.dirname(__file__))

from postgres_test_guard import load_target, verify_connection


def main():
    target = load_target(require_writes=False)
    os.environ.update({"DATABASE_BACKEND": "postgresql", "DATABASE_URL": target.url,
                       "JOBRADAR_DATA_DIR": "/private/tmp/jobradar-pg-duplicate-audit-test"})
    import db
    import job_duplicate_audit
    import store
    connection = store.conn()
    try:
        verify_connection(connection, target)
        store.init_db()
        report = job_duplicate_audit.run(connection)
        assert report["database"]["database"] == target.database
        assert report["duplicateGroups"]["source_record_key"]["groups"] == 0
        assert report["companyDetailUniqueness"]["companyJobCountEqualsUniquePublicJobs"]
        assert report["catalogConsistency"]["checks"]["jobCompanyActiveRows"]["ok"]
        assert report["possibleMatchCount"] >= 0
        assert report["publicUniqueJobs"]["after"] <= report["publicUniqueJobs"]["before"]
        print("postgresql job duplicate audit: PASS")
    finally:
        connection.close()
        db.close_pool()


if __name__ == "__main__":
    raise SystemExit(main())
