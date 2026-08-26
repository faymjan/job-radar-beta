#!/usr/bin/env python3
"""JobRadar-scoped runtime anomaly monitor.

This host-side monitor observes exactly the app and profile-worker containers,
plus a bounded HTTPS health probe. It never mounts the Docker socket into a
container and never enumerates, restarts, or mutates Rice services.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
from pathlib import Path
import subprocess
import tempfile
import urllib.error
import urllib.request

import daily_data_alerting as alerting


CONTAINERS = {
    "app": "job-radar-beta-app",
    "profile_worker": "job-radar-beta-profile-worker-1",
}


def _now():
    return datetime.datetime.now(datetime.timezone.utc).replace(
        microsecond=0).isoformat().replace("+00:00", "Z")


def _instant(value):
    return datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def _docker_inspect(name, runner=subprocess.run):
    completed = runner(
        ["docker", "inspect", name], capture_output=True, text=True,
        timeout=10, check=True)
    item = json.loads(completed.stdout)[0]
    state = item.get("State") or {}
    return {
        "container_name": name,
        "container_id": str(item.get("Id") or "")[:64],
        "status": str(state.get("Status") or "unknown"),
        "health": str((state.get("Health") or {}).get("Status") or
                      state.get("Status") or "unknown"),
        "oom_killed": bool(state.get("OOMKilled")),
        "restart_count": int(item.get("RestartCount") or 0),
    }


def _oom_events(name, since, until, runner=subprocess.run):
    if not since:
        return 0
    completed = runner(
        ["docker", "events", "--since", since, "--until", until,
         "--filter", "container=" + name, "--filter", "event=oom",
         "--format", "{{json .}}"], capture_output=True, text=True,
        timeout=10, check=True)
    return sum(1 for line in completed.stdout.splitlines() if line.strip())


def _probe(url, opener=urllib.request.urlopen):
    try:
        response = opener(url, timeout=10)
        code = int(getattr(response, "status", 0) or response.getcode())
        return {"status_code": code, "healthy": 200 <= code < 500}
    except urllib.error.HTTPError as exc:
        return {"status_code": int(exc.code), "healthy": False}
    except Exception as exc:
        return {"status_code": 0, "healthy": False,
                "error_type": type(exc).__name__}


def collect_snapshot(previous=None, *, environ=None, runner=subprocess.run,
                     opener=urllib.request.urlopen, occurred_at=None):
    values = os.environ if environ is None else environ
    now = occurred_at or _now()
    containers = {}
    since = str((previous or {}).get("observed_at") or "")
    for component, name in CONTAINERS.items():
        try:
            item = _docker_inspect(name, runner=runner)
            item["oom_events_since_last_check"] = _oom_events(
                name, since, now, runner=runner)
        except Exception as exc:
            item = {
                "container_name": name, "container_id": "", "status": "unknown",
                "health": "unknown", "oom_killed": False, "restart_count": 0,
                "oom_events_since_last_check": 0,
                "observation_error_type": type(exc).__name__,
            }
        containers[component] = item
    url = str(values.get("JOBRADAR_ALERT_HEALTH_URL") or
              "https://jobradar.rice.vin/api/health")
    probe = _probe(url, opener=opener)
    window = max(60, int(str(values.get("JOBRADAR_ALERT_502_WINDOW_SECONDS") or "300")))
    samples = list((previous or {}).get("http_samples") or [])
    samples.append({"observed_at": now, "status_code": probe["status_code"]})
    cutoff = _instant(now) - datetime.timedelta(seconds=window)
    samples = [item for item in samples
               if _instant(item["observed_at"]) >= cutoff][-120:]
    return {
        "format_version": 1, "observed_at": now, "containers": containers,
        "health_probe": probe, "http_samples": samples,
        "http_window_seconds": window,
    }


def runtime_alerts(previous, current, *, environ=None):
    values = os.environ if environ is None else environ
    results = []
    occurred_at = current["observed_at"]
    for component, event_type in (
            ("app", "APP_OOM"), ("profile_worker", "PROFILE_WORKER_OOM")):
        item = current["containers"][component]
        if item.get("oom_killed") or int(item.get("oom_events_since_last_check") or 0):
            results.append(alerting.build_daily_pipeline_alert(
                severity="CRITICAL", event_type=event_type,
                fail_closed=True, production_changed=False,
                recommended_action="Inspect the scoped container and keep automation disabled.",
                occurred_at=occurred_at,
                component_health={component: item.get("health")},
                audit_reference="runtime:docker_oom_event"))
    for component, item in current["containers"].items():
        prior = ((previous or {}).get("containers") or {}).get(component) or {}
        prior_id = str(prior.get("container_id") or "")
        current_id = str(item.get("container_id") or "")
        restart_delta = int(item.get("restart_count") or 0) - int(
            prior.get("restart_count") or 0)
        replaced = bool(prior_id and current_id and prior_id != current_id)
        if restart_delta > 0 or replaced:
            results.append(alerting.build_daily_pipeline_alert(
                severity="CRITICAL", event_type="UNEXPECTED_RESTART",
                fail_closed=True, production_changed=False,
                recommended_action="Inspect the JobRadar component restart and OOM audit.",
                occurred_at=occurred_at,
                component_health={component: item.get("health")},
                audit_reference="runtime:unexpected_restart:" + component))
    threshold = max(1, int(str(values.get("JOBRADAR_ALERT_502_THRESHOLD") or "3")))
    count_502 = sum(int(item.get("status_code") or 0) == 502
                    for item in current.get("http_samples") or [])
    if count_502 >= threshold:
        results.append(alerting.build_daily_pipeline_alert(
            severity="CRITICAL", event_type="HTTP_502_SPIKE",
            affected_job_count=0, fail_closed=True, production_changed=False,
            recommended_action="Inspect the JobRadar app and reverse-proxy path; do not restart Rice.",
            occurred_at=occurred_at,
            component_health={"health_probe": current["health_probe"]},
            audit_reference="runtime:bounded_health_probe_502_window"))
    degraded = {
        component: item.get("health")
        for component, item in current["containers"].items()
        if item.get("health") not in {"healthy", "running"}
    }
    if not current["health_probe"].get("healthy") and count_502 < threshold:
        degraded["health_probe"] = current["health_probe"].get("status_code") or "error"
    if degraded:
        results.append(alerting.build_daily_pipeline_alert(
            severity="WARNING", event_type="SERVICE_HEALTH_DEGRADED",
            fail_closed=False, production_changed=False,
            recommended_action="Inspect scoped JobRadar health before automation.",
            occurred_at=occurred_at, component_health=degraded,
            audit_reference="runtime:service_health_degraded"))
    active_now = {item["event_type"] for item in results}
    for event_type in sorted(set((previous or {}).get("active_alert_events") or ())
                             - active_now):
        prior_alert = alerting.build_daily_pipeline_alert(
            severity=alerting.default_severity(event_type), event_type=event_type,
            fail_closed=True, production_changed=False,
            recommended_action="Continue scoped monitoring.", occurred_at=occurred_at,
            audit_reference="runtime:prior_active_event")
        results.append(alerting.build_recovery_alert(
            prior_alert, occurred_at=occurred_at,
            recommended_action="Runtime signal recovered; continue monitoring."))
    return results


class MonitorState:
    def __init__(self, path):
        self.path = Path(path)

    def load(self):
        if not self.path.is_file():
            return None
        return json.loads(self.path.read_text(encoding="utf-8"))

    def save(self, value):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(
            prefix=".runtime-monitor-", dir=str(self.path.parent), text=True)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(alerting.sanitize_value(value), handle, ensure_ascii=False,
                          sort_keys=True, separators=(",", ":"))
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
        finally:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass


def run_check(*, state_path, environ=None, acknowledge_current=False):
    values = os.environ if environ is None else environ
    state = MonitorState(state_path)
    previous = state.load()
    current = collect_snapshot(previous, environ=values)
    payloads = [] if acknowledge_current else runtime_alerts(
        previous, current, environ=values)
    current["active_alert_events"] = sorted({
        payload["event_type"] for payload in payloads
        if not payload["event_type"].endswith("_RECOVERED")})
    deliveries = [alerting.dispatch_operational_alert(
        payload, environ=values) for payload in payloads]
    state.save(current)
    return {
        "status": "ACKNOWLEDGED" if acknowledge_current else "CHECKED",
        "observed_at": current["observed_at"],
        "alert_count": len(payloads),
        "delivery_statuses": [item.get("status") for item in deliveries],
        "app_health": current["containers"]["app"]["health"],
        "profile_worker_health": current["containers"]["profile_worker"]["health"],
        "app_oom": current["containers"]["app"]["oom_killed"],
        "profile_worker_oom": current["containers"]["profile_worker"]["oom_killed"],
        "jobradar_scoped": True,
    }


def main():
    parser = argparse.ArgumentParser(prog="jobradar-runtime-monitor")
    parser.add_argument("command", choices=("check", "ack-current"))
    parser.add_argument("--state", default=os.environ.get(
        "JOBRADAR_RUNTIME_MONITOR_STATE",
        "/var/lib/job-radar-beta-alerting/runtime-monitor.json"))
    args = parser.parse_args()
    result = run_check(
        state_path=args.state, acknowledge_current=args.command == "ack-current")
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
