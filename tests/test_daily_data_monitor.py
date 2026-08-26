#!/usr/bin/env python3
"""Controlled runtime alert simulations; no production failure injection."""

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import daily_data_monitor as monitor


def snapshot(*, app_oom=False, worker_oom=False, app_restarts=0,
             worker_restarts=0, app_id="app-one", worker_id="worker-one",
             samples=None):
    return {
        "format_version": 1, "observed_at": "2026-08-26T07:00:00Z",
        "containers": {
            "app": {"container_id": app_id, "health": "healthy",
                    "oom_killed": app_oom, "oom_events_since_last_check": 0,
                    "restart_count": app_restarts},
            "profile_worker": {"container_id": worker_id, "health": "running",
                               "oom_killed": worker_oom,
                               "oom_events_since_last_check": 0,
                               "restart_count": worker_restarts},
        },
        "health_probe": {"status_code": 200, "healthy": True},
        "http_samples": samples or [], "http_window_seconds": 300,
    }


class DailyDataMonitorTests(unittest.TestCase):
    def test_oom_events_map_to_critical_alerts(self):
        events = monitor.runtime_alerts(
            snapshot(), snapshot(app_oom=True, worker_oom=True))
        self.assertEqual({item["event_type"] for item in events},
                         {"APP_OOM", "PROFILE_WORKER_OOM"})
        self.assertTrue(all(item["severity"] == "CRITICAL" for item in events))

    def test_restart_delta_and_container_replacement_alert(self):
        events = monitor.runtime_alerts(
            snapshot(), snapshot(app_restarts=1, worker_id="worker-two"))
        self.assertEqual([item["event_type"] for item in events],
                         ["UNEXPECTED_RESTART", "UNEXPECTED_RESTART"])

    def test_bounded_502_window_threshold(self):
        samples = [{"observed_at": f"2026-08-26T07:0{value}:00Z",
                    "status_code": 502} for value in range(3)]
        events = monitor.runtime_alerts(
            snapshot(), snapshot(samples=samples),
            environ={"JOBRADAR_ALERT_502_THRESHOLD": "3"})
        self.assertEqual(events[-1]["event_type"], "HTTP_502_SPIKE")
        no_spike = monitor.runtime_alerts(
            snapshot(), snapshot(samples=samples[:2]),
            environ={"JOBRADAR_ALERT_502_THRESHOLD": "3"})
        self.assertFalse(any(item["event_type"] == "HTTP_502_SPIKE"
                             for item in no_spike))

    def test_healthy_unchanged_runtime_is_silent_and_scoped(self):
        self.assertEqual(monitor.runtime_alerts(snapshot(), snapshot()), [])
        self.assertEqual(set(monitor.CONTAINERS.values()), {
            "job-radar-beta-app", "job-radar-beta-profile-worker-1"})

    def test_active_runtime_incident_emits_one_recovery(self):
        previous = snapshot(app_oom=True)
        previous["active_alert_events"] = ["APP_OOM"]
        events = monitor.runtime_alerts(previous, snapshot())
        self.assertEqual([item["event_type"] for item in events],
                         ["APP_OOM_RECOVERED"])
        self.assertEqual(events[0]["severity"], "INFO")


if __name__ == "__main__":
    unittest.main()
