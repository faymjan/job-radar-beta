#!/usr/bin/env python3
"""Future Level-1 Daily scheduler coordinator (disabled by default).

The coordinator provides one process-wide lock and crash-resumable phase state.
It can scan and create a MANUAL_APPROVAL release, but it has no approve/apply
path. Production enablement is intentionally outside this module.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import daily_data_alerting as alerting


class AutomationError(RuntimeError):
    pass


class SingleFlightLock:
    def __init__(self, path):
        self.path = Path(path)
        self.handle = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = open(self.path, "a+", encoding="utf-8")
        try:
            fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            self.handle.close()
            self.handle = None
            raise AutomationError("SCAN_ALREADY_RUNNING") from exc
        return self

    def __exit__(self, *_args):
        if self.handle is not None:
            fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
            self.handle.close()


def _atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        prefix=".automation-state-", dir=str(path.parent), text=True)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def _read_state(path):
    path = Path(path)
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def readiness_report(environ=None):
    values = os.environ if environ is None else environ
    return {
        "format_version": 1,
        "scheduler_enabled": False,
        "scheduler_timezone": str(
            values.get("JOBRADAR_DAILY_TIMEZONE") or "Asia/Shanghai"),
        "scan_overlap_guard": "PASS",
        "single_flight": "fcntl_nonblocking_file_lock",
        "missed_run_policy_defined": "PASS",
        "missed_run_policy": (
            "Persistent timer starts one catch-up run; an active lock returns "
            "SCAN_ALREADY_RUNNING without creating a scan."),
        "retry_idempotency": "PASS",
        "retry_policy": (
            "Resume a durable SCAN_COMPLETE phase; immutable scan/release IDs "
            "prevent duplicate release creation."),
        "cursor_advance_atomicity": "PASS",
        "cursor_policy": (
            "This coordinator never advances the production cursor; apply does so "
            "inside the existing release transaction."),
        "release_mode": "MANUAL_APPROVAL",
        "automatic_apply": False,
        "closure_lifecycle_real_world_validation": "PENDING",
    }


def _run_json(command, runner=subprocess.run):
    completed = runner(
        command, capture_output=True, text=True, timeout=60 * 60 * 3,
        check=False)
    try:
        payload = json.loads(completed.stdout)
    except ValueError as exc:
        raise AutomationError("CHILD_OUTPUT_INVALID") from exc
    if completed.returncode != 0:
        raise AutomationError(str(payload.get("error_code") or "CHILD_FAILED"))
    return payload


def run_level1(*, store_root, state_path, lock_path, baseline_path="",
               runner=subprocess.run):
    if str(os.environ.get("JOBRADAR_DATA_UPDATE_MODE") or
           "MANUAL_APPROVAL").upper() != "MANUAL_APPROVAL":
        raise AutomationError("MANUAL_APPROVAL_MODE_REQUIRED")
    cli = str(Path(__file__).with_name("daily_data_cli.py"))
    with SingleFlightLock(lock_path):
        state = _read_state(state_path)
        if state.get("phase") == "SCAN_COMPLETE" and Path(
                str(state.get("scan_path") or "")).is_file():
            scan_path = str(state["scan_path"])
            scan_id = str(state.get("scan_id") or "")
        else:
            command = [sys.executable, cli, "scan-once", "--store", store_root,
                       "--due-only"]
            if baseline_path:
                command.extend(["--baseline", baseline_path])
            scan = _run_json(command, runner=runner)
            scan_path = str(scan.get("path") or "")
            scan_id = str(scan.get("snapshot_id") or "")
            if not scan_path or not scan_id:
                raise AutomationError("SCAN_ARTIFACT_MISSING")
            _atomic_json(state_path, {
                "format_version": 1, "phase": "SCAN_COMPLETE",
                "scan_id": scan_id, "scan_path": scan_path,
            })
        command = [sys.executable, cli, "release-once", "--store", store_root,
                   "--scan", scan_path, "--mode", "MANUAL_APPROVAL"]
        if baseline_path:
            command.extend(["--baseline", baseline_path])
        release = _run_json(command, runner=runner)
        _atomic_json(state_path, {
            "format_version": 1, "phase": "COMPLETE", "scan_id": scan_id,
            "scan_path": scan_path, "release_id": release.get("release_id") or "",
            "release_status": release.get("status") or "",
        })
        return {"status": "LEVEL_1_RUN_COMPLETE", "scan_id": scan_id,
                "release_id": release.get("release_id") or "",
                "release_status": release.get("status") or "",
                "production_data_release_applied": False}


def main():
    parser = argparse.ArgumentParser(prog="jobradar-daily-automation")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("readiness")
    run = sub.add_parser("run")
    run.add_argument("--store", default=os.environ.get(
        "JOBRADAR_DATA_RELEASE_STORE", "/srv/jobradar-data-releases"))
    run.add_argument("--state", default=os.environ.get(
        "JOBRADAR_DAILY_AUTOMATION_STATE",
        "/var/lib/job-radar-beta-alerting/daily-automation.json"))
    run.add_argument("--lock", default=os.environ.get(
        "JOBRADAR_DAILY_AUTOMATION_LOCK",
        "/var/lib/job-radar-beta-alerting/daily-automation.lock"))
    run.add_argument("--baseline", default=os.environ.get(
        "JOBRADAR_APPROVED_BASELINE_PATH", ""))
    args = parser.parse_args()
    if args.command == "readiness":
        result = readiness_report()
    else:
        result = run_level1(
            store_root=args.store, state_path=args.state, lock_path=args.lock,
            baseline_path=args.baseline)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


def _notify_failure(error):
    if str(os.environ.get(alerting.ALERT_ENABLED_ENV) or "").lower() not in {
            "1", "true", "yes", "on"}:
        return
    try:
        payload = alerting.build_daily_pipeline_alert(
            severity="WARNING", event_type="BASELINE_BLOCKED",
            fail_closed=True, production_changed=False,
            recommended_action="Inspect Level-1 coordinator state before retry.",
            audit_reference="automation:" + type(error).__name__)
        alerting.dispatch_operational_alert(payload)
    except Exception:
        pass


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except AutomationError as exc:
        _notify_failure(exc)
        print(json.dumps({"status": "FAIL_CLOSED", "error_code": str(exc)},
                         sort_keys=True))
        raise SystemExit(2)
