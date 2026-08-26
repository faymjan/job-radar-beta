#!/usr/bin/env python3
"""Focused tests for local-only Daily Pipeline operational alert payloads."""

from pathlib import Path
import json
import os
import shutil
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import daily_data_alerting as alerting


def payload(**overrides):
    value = {
        "severity": "WARNING",
        "event_type": "QUALITY_GATE_FAILED",
        "affected_sources": ["ats:workday:nvidia", "ats:workday:nvidia", "ats:workable:rystad"],
        "affected_job_count": 12,
        "scan_id": "scan_123",
        "release_id": "dr_456",
        "fail_closed": True,
        "production_changed": False,
        "recommended_action": "Review failed source evidence before approving a release.",
        "occurred_at": "2026-08-18T01:02:03+08:00",
    }
    value.update(overrides)
    return value


class DailyDataAlertingTests(unittest.TestCase):
    def test_payload_and_rendering_are_deterministic(self):
        first = alerting.build_daily_pipeline_alert(**payload())
        second = alerting.build_daily_pipeline_alert(**payload())
        self.assertEqual(first, second)
        self.assertEqual(first["occurred_at"], "2026-08-17T17:02:03Z")
        self.assertEqual(first["affected_sources"], [
            "ats:workable:rystad", "ats:workday:nvidia"])
        self.assertEqual(alerting.render_alert_text(first), alerting.render_alert_text(second))
        self.assertEqual(alerting.render_alert_html(first), alerting.render_alert_html(second))
        self.assertIn("Affected jobs: 12", alerting.render_alert_text(first))
        self.assertIn("QUALITY_GATE_FAILED", alerting.alert_subject(first))

    def test_all_supported_severities_are_preserved(self):
        for severity in ("CRITICAL", "WARNING", "INFO"):
            item = alerting.build_daily_pipeline_alert(**payload(severity=severity))
            self.assertEqual(item["severity"], severity)
        with self.assertRaisesRegex(alerting.DailyDataAlertError, "severity"):
            alerting.build_daily_pipeline_alert(**payload(severity="DEBUG"))

    def test_known_operational_events_have_deliberate_severity(self):
        self.assertEqual(alerting.default_severity("production_apply_failure"), "CRITICAL")
        self.assertEqual(alerting.default_severity("QUALITY_GATE_FAILED"), "WARNING")
        self.assertEqual(alerting.default_severity("DAILY_SUMMARY"), "INFO")
        with self.assertRaisesRegex(alerting.DailyDataAlertError, "default severity"):
            alerting.default_severity("unknown_event")

    def test_required_fields_and_header_injection_fail_closed(self):
        for overrides in (
                {"event_type": ""},
                {"recommended_action": ""},
                {"affected_job_count": -1},
                {"affected_sources": "ats:workday:nvidia"},
                {"fail_closed": "false"},
                {"occurred_at": "2026-08-18T01:02:03"},
                {"event_type": "QUALITY_GATE\nBYPASS"}):
            with self.assertRaises(alerting.DailyDataAlertError):
                alerting.build_daily_pipeline_alert(**payload(**overrides))

    def test_only_configured_recipient_is_used(self):
        self.assertEqual(alerting.configured_alert_recipient({}), "")
        self.assertEqual(
            alerting.configured_alert_recipient({"JOBRADAR_ALERT_EMAIL": "ops@example.test"}),
            "ops@example.test")
        with self.assertRaisesRegex(alerting.DailyDataAlertError, "JOBRADAR_ALERT_EMAIL"):
            alerting.configured_alert_recipient({"JOBRADAR_ALERT_EMAIL": "ops@example.test, other@example.test"})

    def test_delivery_is_disabled_by_default_without_invoking_sender(self):
        calls = []
        result = alerting.deliver_alert(
            alerting.build_daily_pipeline_alert(**payload()),
            environ={"JOBRADAR_ALERT_EMAIL": "ops@example.test"},
            sender=calls.append)
        self.assertEqual(result, {"status": "DISABLED_BY_DEFAULT", "sent": False})
        self.assertEqual(calls, [])

    def test_unconfigured_recipient_and_missing_transport_never_send(self):
        message = alerting.build_daily_pipeline_alert(**payload())
        self.assertEqual(
            alerting.deliver_alert(message, enabled=True, environ={}, sender=lambda _: self.fail("sent")),
            {"status": "UNCONFIGURED", "sent": False})
        self.assertEqual(
            alerting.deliver_alert(message, enabled=True,
                                   environ={"JOBRADAR_ALERT_EMAIL": "ops@example.test"}),
            {"status": "NO_TRANSPORT", "sent": False})

    def test_explicit_injected_sender_gets_rendered_message_without_smtp(self):
        calls = []
        result = alerting.deliver_alert(
            alerting.build_daily_pipeline_alert(**payload(severity="CRITICAL")),
            enabled=True,
            environ={"JOBRADAR_ALERT_EMAIL": "ops@example.test"},
            sender=calls.append)
        self.assertEqual(result, {"status": "SENT", "sent": True})
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["to"], "ops@example.test")
        self.assertIn("CRITICAL", calls[0]["subject"])
        self.assertIn("Fail-closed: yes", calls[0]["text"])
        self.assertIn("Production changed: no", calls[0]["text"])

    def test_sender_failure_is_reported_without_leaking_exception_text(self):
        def broken_sender(_delivery):
            raise RuntimeError("smtp password=do-not-leak")

        result = alerting.deliver_alert(
            alerting.build_daily_pipeline_alert(**payload()), enabled=True,
            environ={"JOBRADAR_ALERT_EMAIL": "ops@example.test"}, sender=broken_sender)
        self.assertEqual(result, {
            "status": "DELIVERY_FAILED", "sent": False, "error_type": "RuntimeError"})

    def test_fingerprint_ignores_observation_timestamp_and_scan_id(self):
        first = alerting.build_daily_pipeline_alert(**payload(
            scan_id="scan-1", occurred_at="2026-08-18T01:00:00+08:00"))
        second = alerting.build_daily_pipeline_alert(**payload(
            scan_id="scan-2", occurred_at="2026-08-18T02:00:00+08:00"))
        self.assertEqual(alerting.alert_fingerprint(first),
                         alerting.alert_fingerprint(second))

    def test_same_incident_aggregation_is_deterministic_and_not_additive(self):
        first = alerting.build_daily_pipeline_alert(**payload(
            affected_sources=["source-a"], affected_job_count=4,
            occurred_at="2026-08-18T01:00:00+08:00"))
        second = alerting.build_daily_pipeline_alert(**payload(
            affected_sources=["source-a", "source-b"], affected_job_count=7,
            occurred_at="2026-08-18T02:00:00+08:00"))
        merged = alerting.aggregate_same_incident([first, second])
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["observation_count"], 2)
        self.assertEqual(merged[0]["affected_job_count"], 7)
        self.assertEqual(merged[0]["affected_sources"], ["source-a", "source-b"])

    def test_cooldown_suppresses_repeats_and_allows_recovery_notice(self):
        throttle = alerting.AlertThrottle(cooldown_seconds=3600)
        first = alerting.build_daily_pipeline_alert(**payload(
            occurred_at="2026-08-18T01:00:00+08:00"))
        second = alerting.build_daily_pipeline_alert(**payload(
            occurred_at="2026-08-18T01:30:00+08:00"))
        self.assertEqual(throttle.evaluate(first)["status"], "SEND")
        self.assertEqual(throttle.evaluate(second)["status"], "SUPPRESSED_COOLDOWN")
        recovery = alerting.build_recovery_alert(
            second, occurred_at="2026-08-18T03:00:00+08:00")
        self.assertEqual(throttle.evaluate(recovery)["status"], "RECOVERY")

    def test_recovery_without_active_incident_is_not_sent(self):
        message = alerting.build_daily_pipeline_alert(**payload())
        recovery = alerting.build_recovery_alert(message)
        self.assertEqual(alerting.AlertThrottle().evaluate(recovery)["status"],
                         "RECOVERY_NOT_ACTIVE")

    def test_secret_sanitizer_redacts_fields_headers_and_database_urls(self):
        unsafe = {
            "password": "mail-secret",
            "detail": (
                "DATABASE_URL=postgresql://operator:db-secret@db/jobradar "
                "Authorization: Bearer bearer-secret\nCookie: sid=cookie-secret"),
            "nested": {"api_key": "provider-secret", "safe": "visible"},
        }
        rendered = json.dumps(alerting.sanitize_value(unsafe), sort_keys=True)
        for secret in ("mail-secret", "db-secret", "bearer-secret",
                       "cookie-secret", "provider-secret"):
            self.assertNotIn(secret, rendered)
        self.assertIn("visible", rendered)
        self.assertIn("[REDACTED]", rendered)

    def test_config_status_reports_missing_names_without_values(self):
        value = alerting.email_config_status({
            "JOBRADAR_ALERT_EMAIL": "ops@example.test", "SMTP_HOST": "smtp.test",
            "SMTP_FROM": "sender@example.test", "SMTP_USER": "operator",
            "SMTP_PASSWORD": "never-return-this", "JOBRADAR_ALERTING_ENABLED": "1",
        })
        self.assertTrue(value["valid"])
        self.assertTrue(value["enabled"])
        self.assertNotIn("never-return-this", json.dumps(value))
        missing = alerting.email_config_status({})
        self.assertEqual(missing["missing_keys"], [
            "JOBRADAR_ALERT_EMAIL", "SMTP_FROM", "SMTP_HOST",
            "SMTP_PASSWORD", "SMTP_USER"])

    def test_smtp_provider_acceptance_and_controlled_subject(self):
        captured = []

        class FakeSMTP:
            def __init__(self, *_args, **_kwargs):
                pass
            def __enter__(self):
                return self
            def __exit__(self, *_args):
                return False
            def starttls(self, **_kwargs):
                pass
            def login(self, *_args):
                pass
            def send_message(self, message):
                captured.append(message)
                return {}

        root = tempfile.mkdtemp(prefix="alert-provider-")
        self.addCleanup(lambda: shutil.rmtree(root, ignore_errors=True))
        environ = {
            "JOBRADAR_ALERT_EMAIL": "ops@example.test", "SMTP_HOST": "smtp.test",
            "SMTP_FROM": "sender@example.test", "SMTP_PORT": "587",
            "SMTP_USER": "operator", "SMTP_PASSWORD": "provider-secret",
            "JOBRADAR_ALERT_MAX_ATTEMPTS": "2", "JOBRADAR_ALERT_AUDIT_DIR": root,
        }
        result = alerting.send_controlled_test_email(
            environ=environ, smtp_factory=FakeSMTP, sleep=lambda _: None)
        self.assertEqual(result["status"], "PROVIDER_ACCEPTED")
        self.assertTrue(result["accepted"])
        self.assertEqual(result["audit_status"], "PASS")
        self.assertEqual(captured[0]["Subject"],
                         "[JobRadar][TEST] Production alert channel verification")
        body = captured[0].get_body(preferencelist=("plain",)).get_content()
        self.assertIn("THIS_IS_A_TEST=true", body)
        self.assertIn("PRODUCTION_DATA_CHANGED=false", body)

    def test_smtp_retry_is_bounded_and_auth_failure_is_not_retried(self):
        calls = []

        class TimeoutSMTP:
            def __init__(self, *_args, **_kwargs):
                calls.append("connect")
                raise TimeoutError("password=must-not-escape")

        delivery = alerting.build_delivery(
            alerting.build_daily_pipeline_alert(**payload()),
            {"JOBRADAR_ALERT_EMAIL": "ops@example.test"})
        environ = {"JOBRADAR_ALERT_EMAIL": "ops@example.test",
                   "SMTP_HOST": "smtp.test", "SMTP_FROM": "from@example.test",
                   "SMTP_USER": "operator", "SMTP_PASSWORD": "provider-secret"}
        result = alerting.send_via_smtp(
            delivery, environ=environ, attempts=3, smtp_factory=TimeoutSMTP,
            sleep=lambda _: None)
        self.assertEqual(result["attempts"], 3)
        self.assertEqual(len(calls), 3)
        self.assertNotIn("must-not-escape", json.dumps(result))

    def test_durable_dedupe_occurrence_recovery_and_failure_audit(self):
        root = tempfile.mkdtemp(prefix="alert-audit-")
        self.addCleanup(lambda: shutil.rmtree(root, ignore_errors=True))
        store = alerting.AlertAuditStore(
            root, cooldown_seconds=3600, failure_retry_seconds=3600)
        first = alerting.build_daily_pipeline_alert(**payload(
            occurred_at="2026-08-18T01:00:00Z"))
        repeat = alerting.build_daily_pipeline_alert(**payload(
            occurred_at="2026-08-18T01:10:00Z"))
        sender_calls = []
        sender = lambda delivery: (sender_calls.append(delivery) or {
            "status": "DELIVERY_FAILED", "accepted": False,
            "error_type": "TimeoutError"})
        first_result = alerting.dispatch_operational_alert(
            first, store=store, sender=sender, force_enabled=True,
            environ={"JOBRADAR_ALERT_EMAIL": "ops@example.test"})
        second_result = alerting.dispatch_operational_alert(
            repeat, store=store, sender=sender, force_enabled=True,
            environ={"JOBRADAR_ALERT_EMAIL": "ops@example.test"})
        self.assertEqual(first_result["status"], "DELIVERY_FAILED")
        self.assertEqual(first_result["primary_operation_state"], "PRESERVED")
        self.assertEqual(second_result["status"], "SUPPRESSED_COOLDOWN")
        self.assertEqual(second_result["occurrence_count"], 2)
        audit_text = Path(root, "delivery-audit.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("password", audit_text.lower())
        recovery = alerting.build_recovery_alert(
            repeat, occurred_at="2026-08-18T03:00:00Z")
        recovered = store.decide(recovery)
        self.assertEqual(recovered["status"], "RECOVERY")

    def test_release_gate_integration_maps_mass_closure_and_review(self):
        manifest = {
            "source_scan_id": "scan-1", "release_id": "dr-1",
            "created_at": "2026-08-18T01:00:00Z", "closed_count": 600,
            "new_count": 1, "updated_count": 2, "reopened_count": 0,
            "needs_review_count": 3, "affected_companies": ["co-1"],
            "approval_status": "REJECTED_QUALITY", "source_health": {"failed": 0},
            "source_runs": [], "quality_gate": {"checks": [{
                "name": "mass_closure", "status": "FAIL"}]},
        }
        events = alerting.alerts_for_release(manifest)
        by_type = {item["event_type"]: item for item in events}
        self.assertEqual(by_type["MASS_CLOSURE_RISK"]["severity"], "CRITICAL")
        self.assertTrue(by_type["MASS_CLOSURE_RISK"]["fail_closed"])
        self.assertFalse(by_type["MASS_CLOSURE_RISK"]["production_changed"])
        self.assertEqual(by_type["RELEASE_BLOCKED"]["severity"], "WARNING")

    def test_source_failure_spike_and_apply_failure_contracts(self):
        scan = {"snapshot_id": "scan-1", "created_at": "2026-08-18T01:00:00Z",
                "sources": [
                    {"source_id": "a", "health": "FAILED", "records_scanned": 0},
                    {"source_id": "b", "health": "FAILED", "records_scanned": 0},
                    {"source_id": "c", "health": "HEALTHY", "records_scanned": 10},
                    {"source_id": "d", "health": "HEALTHY", "records_scanned": 10},
                ]}
        event = alerting.alerts_for_scan(scan)[0]
        self.assertEqual(event["event_type"], "SOURCE_FAILURE_SPIKE")
        failure = alerting.alert_for_apply_failure(
            RuntimeError("DATABASE_URL=postgresql://u:p@host/db"),
            release_id="dr-1", rollback_status="COMPLETE")
        self.assertEqual(failure["severity"], "CRITICAL")
        self.assertFalse(failure["production_changed"])
        self.assertNotIn("postgresql://u:p", json.dumps(failure))


if __name__ == "__main__":
    unittest.main()
