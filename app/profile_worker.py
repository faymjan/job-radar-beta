"""External worker for profile scoring jobs.

The worker is deliberately a separate process/container from the HTTP server:
an analysis failure can mark one job failed without taking down web requests.
"""

import os
import time

import scoring
import store


def run_once():
    job = store.claim_profile_analysis_job()
    if not job:
        return False
    uid = job["user_id"]
    try:
        scoring.rescore_user(uid)
    except Exception:
        store.update_profile_analysis(uid, job["profile_version"], "failed", "analysis_failed")
        return True
    store.update_profile_analysis(uid, job["profile_version"], "completed")
    return True


def run_forever():
    poll = max(0.1, float(os.environ.get("PROFILE_WORKER_POLL_SECONDS", "1")))
    while True:
        if not run_once():
            time.sleep(poll)

