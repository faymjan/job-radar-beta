#!/usr/bin/env python3
"""Non-destructive rollback: disable serving flags and preserve all phase-one evidence.

SQLite tables are intentionally retained because dropping them would violate the
project's additive-migration and audit-retention rules.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import store


if __name__ == "__main__":
    c = store.conn()
    flags = (
        "ENABLE_FRESH_GRADUATE_VIEW", "ENABLE_PREVIOUS_GRADUATE_VIEW",
        "ENABLE_AUDIENCE_FILTERING", "ENABLE_SHADOW_SYNC",
        "ENABLE_OFFICIAL_PRIMARY_SWITCH",
    )
    for flag in flags:
        c.execute("""INSERT INTO system_meta(key,value) VALUES(?,?)
                     ON CONFLICT(key) DO UPDATE SET value=excluded.value""",
                  (f"rollback:{flag}", "0"))
    c.execute(
        """UPDATE employer_audience_migrations
              SET previous_state=migration_state,migration_state='LEGACY_ONLY',
                  state_version=state_version+1,
                  rollback_reason='phase1_non_destructive_rollback',
                  updated_at=? WHERE migration_state<>'LEGACY_ONLY'""",
        (store.now_iso(),))
    c.commit()
    c.close()
    print(json.dumps({
        "rollback": "non_destructive", "servingFlagsDisabled": flags,
        "evidenceTablesRetained": True, "jobsDeleted": 0,
    }, ensure_ascii=False, indent=2))
