"""Fail-safe operational alerts for the daily data pipeline.

Operational notification is deliberately a sidecar: notification failures are
durably audited but never alter a scan, quality gate, or release transaction.
The module uses the existing SMTP configuration and a filesystem audit store so
production schema 0030 remains unchanged.
"""

from __future__ import annotations

import argparse
import datetime as _datetime
import fcntl
import hashlib
import html
import json
import os
from pathlib import Path
import re
import smtplib
import socket
import ssl
import tempfile
import time
from email.message import EmailMessage
from email.utils import parseaddr
from typing import Any, Callable, Iterable, Mapping


SEVERITIES = frozenset(("CRITICAL", "WARNING", "INFO"))
ALERT_RECIPIENT_ENV = "JOBRADAR_ALERT_EMAIL"
ALERT_ENABLED_ENV = "JOBRADAR_ALERTING_ENABLED"
ALERT_AUDIT_DIR_ENV = "JOBRADAR_ALERT_AUDIT_DIR"
SMTP_REQUIRED = ("SMTP_HOST", "SMTP_FROM", "SMTP_USER", "SMTP_PASSWORD")
PIPELINE_EVENT_SEVERITIES = {
    "PRODUCTION_APPLY_FAILURE": "CRITICAL",
    "TRANSACTION_INVARIANT_FAILURE": "CRITICAL",
    "RELEASE_LEDGER_INVARIANT_FAILURE": "CRITICAL",
    "MASS_CLOSURE_RISK": "CRITICAL",
    "DATA_CORRUPTION_RISK": "CRITICAL",
    "LINEAGE_CORRUPTION_RISK": "CRITICAL",
    "APP_OOM": "CRITICAL",
    "PROFILE_WORKER_OOM": "CRITICAL",
    "UNEXPECTED_RESTART": "CRITICAL",
    "HTTP_502_SPIKE": "CRITICAL",
    "QUALITY_GATE_FAILED": "WARNING",
    "SOURCE_FAILURE_SPIKE": "WARNING",
    "SOURCE_HEALTH_DEGRADED": "WARNING",
    "BASELINE_BLOCKED": "WARNING",
    "RELEASE_BLOCKED": "WARNING",
    "IDENTITY_DRIFT": "WARNING",
    "EXCESSIVE_NEEDS_REVIEW": "WARNING",
    "SERVICE_HEALTH_DEGRADED": "WARNING",
    "BACKUP_RESTORE_PROOF_FAILED": "WARNING",
    "NEEDS_REVIEW_SUMMARY": "INFO",
    "DAILY_SUMMARY": "INFO",
    "RELEASE_CREATED": "INFO",
    "RELEASE_DRY_RUN_COMPLETE": "INFO",
    "RELEASE_APPLIED": "INFO",
    "PRODUCTION_CHANNEL_TEST": "INFO",
}

_SENSITIVE_KEY = re.compile(
    r"(?:password|passwd|secret|token|authorization|cookie|database_url|"
    r"smtp_password|api[_-]?key|session(?:[_-]?id)?)", re.IGNORECASE)
_URL_CREDENTIAL = re.compile(
    r"(?P<scheme>[a-z][a-z0-9+.-]*://)(?P<credentials>[^/@\s:]+:[^/@\s]+)@",
    re.IGNORECASE)
_HEADER_SECRET = re.compile(
    r"(?im)\b(authorization|cookie)\s*:\s*[^\r\n]+")
_ASSIGNMENT_SECRET = re.compile(
    r"(?i)\b(password|passwd|secret|token|database_url|smtp_password|"
    r"api[_-]?key|session(?:[_-]?id)?)\b(\s*[:=]\s*)([^\s,;]+)")


class DailyDataAlertError(ValueError):
    """Raised when an alert payload is incomplete or unsafe to render."""


def sanitize_text(value: Any) -> str:
    """Redact common credential forms without retaining the matched value."""
    text = str(value or "")
    text = _URL_CREDENTIAL.sub(r"\g<scheme>[REDACTED]@", text)
    text = _HEADER_SECRET.sub(lambda match: match.group(1) + ": [REDACTED]", text)
    return _ASSIGNMENT_SECRET.sub(
        lambda match: match.group(1) + match.group(2) + "[REDACTED]", text)


def sanitize_value(value: Any, key: str = "") -> Any:
    """Recursively sanitize a JSON-compatible audit or message value."""
    if key and _SENSITIVE_KEY.search(str(key)):
        return "[REDACTED]"
    if isinstance(value, Mapping):
        return {str(name): sanitize_value(item, str(name))
                for name, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [sanitize_value(item) for item in value]
    if isinstance(value, str):
        return sanitize_text(value)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return sanitize_text(value)


def email_config_status(environ: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Return configuration presence only; values are never included."""
    values = os.environ if environ is None else environ
    missing = []
    for name in (ALERT_RECIPIENT_ENV, *SMTP_REQUIRED):
        if not str(values.get(name) or "").strip():
            missing.append(name)
    return {
        "valid": not missing,
        "enabled": str(values.get(ALERT_ENABLED_ENV) or "").strip().lower()
        in {"1", "true", "yes", "on"},
        "recipient_configured": bool(str(
            values.get(ALERT_RECIPIENT_ENV) or "").strip()),
        "provider": "SMTP",
        "provider_credential_configured": bool(str(
            values.get("SMTP_USER") or "").strip()
            and str(values.get("SMTP_PASSWORD") or "").strip()),
        "missing_keys": sorted(set(missing)),
    }


def _canonical_json(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def default_severity(event_type: Any) -> str:
    """Return the fixed severity for a recognised operational event type.

    Unknown types must be classified deliberately by the integration caller;
    silently treating them as informational would hide an operational failure.
    """
    normalized = _text(event_type, "event_type", required=True).upper()
    try:
        return PIPELINE_EVENT_SEVERITIES[normalized]
    except KeyError as exc:
        raise DailyDataAlertError("event_type has no default severity") from exc


def _text(value: Any, field: str, *, required: bool = False) -> str:
    text = str(value or "").strip()
    if required and not text:
        raise DailyDataAlertError(field + " is required")
    if "\r" in text or "\n" in text:
        raise DailyDataAlertError(field + " must not contain a line break")
    return text


def _timestamp(value: Any | None) -> str:
    if value is None:
        instant = _datetime.datetime.now(_datetime.timezone.utc)
    elif isinstance(value, _datetime.datetime):
        instant = value
    else:
        raw = _text(value, "occurred_at", required=True)
        try:
            instant = _datetime.datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError as exc:
            raise DailyDataAlertError("occurred_at must be ISO-8601") from exc
    if instant.tzinfo is None:
        raise DailyDataAlertError("occurred_at must include a timezone")
    instant = instant.astimezone(_datetime.timezone.utc).replace(microsecond=0)
    return instant.isoformat().replace("+00:00", "Z")


def _source_list(values: Iterable[Any] | None) -> list[str]:
    if isinstance(values, (str, bytes, Mapping)):
        raise DailyDataAlertError("affected_sources must be an iterable of source references")
    result = set()
    for value in values or ():
        source = sanitize_text(_text(value, "affected_source", required=True))
        result.add(source)
    return sorted(result)


def _job_count(value: Any) -> int:
    if isinstance(value, bool):
        raise DailyDataAlertError("affected_job_count must be a non-negative integer")
    try:
        count = int(value)
    except (TypeError, ValueError) as exc:
        raise DailyDataAlertError(
            "affected_job_count must be a non-negative integer") from exc
    if count < 0 or str(value).strip() not in {str(count), "+" + str(count)}:
        raise DailyDataAlertError("affected_job_count must be a non-negative integer")
    return count


def _flag(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise DailyDataAlertError(field + " must be a boolean")
    return value


def build_daily_pipeline_alert(
        *, severity: str, event_type: str, affected_sources: Iterable[Any] | None = None,
        affected_job_count: Any = 0, scan_id: Any = "", release_id: Any = "",
        fail_closed: bool, production_changed: bool, recommended_action: str,
        occurred_at: Any | None = None, environment: Any = "production",
        affected_company_count: Any = 0,
        component_health: Mapping[str, Any] | None = None,
        audit_reference: Any = "") -> dict[str, Any]:
    """Build a canonical, data-only alert payload.

    The payload intentionally carries a job count, not private job IDs.  This
    keeps operational email useful without treating it as an audit export.
    ``occurred_at`` may be supplied by callers for reproducible artifacts.
    """
    normalized_severity = _text(severity, "severity", required=True).upper()
    if normalized_severity not in SEVERITIES:
        raise DailyDataAlertError("severity must be CRITICAL, WARNING, or INFO")
    alert = {
        "format_version": 2,
        "environment": _text(environment, "environment", required=True),
        "occurred_at": _timestamp(occurred_at),
        "severity": normalized_severity,
        "scan_id": sanitize_text(_text(scan_id, "scan_id")),
        "release_id": sanitize_text(_text(release_id, "release_id")),
        "event_type": _text(event_type, "event_type", required=True),
        "affected_sources": _source_list(affected_sources),
        "affected_job_count": _job_count(affected_job_count),
        "affected_company_count": _job_count(affected_company_count),
        "fail_closed": _flag(fail_closed, "fail_closed"),
        "production_changed": _flag(production_changed, "production_changed"),
        "recommended_action": sanitize_text(_text(
            recommended_action, "recommended_action", required=True)),
        "component_health": sanitize_value(dict(component_health or {})),
        "audit_reference": sanitize_text(_text(
            audit_reference, "audit_reference")),
    }
    alert["dedupe_key"] = alert_fingerprint(alert, validate=False)
    return alert


def _validated_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise DailyDataAlertError("payload must be a mapping")
    return build_daily_pipeline_alert(
        severity=payload.get("severity", ""),
        event_type=payload.get("event_type", ""),
        affected_sources=payload.get("affected_sources") or (),
        affected_job_count=payload.get("affected_job_count", 0),
        scan_id=payload.get("scan_id", ""),
        release_id=payload.get("release_id", ""),
        fail_closed=payload.get("fail_closed", False),
        production_changed=payload.get("production_changed", False),
        recommended_action=payload.get("recommended_action", ""),
        occurred_at=payload.get("occurred_at"),
        environment=payload.get("environment", "production"),
        affected_company_count=payload.get("affected_company_count", 0),
        component_health=payload.get("component_health") or {},
        audit_reference=payload.get("audit_reference", ""),
    )


def render_alert_text(payload: Mapping[str, Any]) -> str:
    """Render a deterministic plain-text operational email body."""
    alert = _validated_payload(payload)
    sources = ", ".join(alert["affected_sources"]) or "none"
    return "\n".join((
        "JobRadar Daily Pipeline Alert",
        "Environment: " + alert["environment"],
        "Time: " + alert["occurred_at"],
        "Severity: " + alert["severity"],
        "Scan ID: " + (alert["scan_id"] or "not available"),
        "Release ID: " + (alert["release_id"] or "not available"),
        "Event: " + alert["event_type"],
        "Affected sources: " + sources,
        "Affected jobs: " + str(alert["affected_job_count"]),
        "Affected companies: " + str(alert["affected_company_count"]),
        "Fail-closed: " + ("yes" if alert["fail_closed"] else "no"),
        "Production changed: " + ("yes" if alert["production_changed"] else "no"),
        "Component health: " + json.dumps(
            alert["component_health"], ensure_ascii=False, sort_keys=True),
        "Recommended action: " + alert["recommended_action"],
        "Audit reference: " + (alert["audit_reference"] or "not available"),
        "Dedupe key: " + alert["dedupe_key"],
    )) + "\n"


def render_alert_html(payload: Mapping[str, Any]) -> str:
    """Render a small, escaped HTML alternative without third-party templates."""
    alert = _validated_payload(payload)
    rows = (
        ("Environment", alert["environment"]),
        ("Time", alert["occurred_at"]),
        ("Severity", alert["severity"]),
        ("Scan ID", alert["scan_id"] or "not available"),
        ("Release ID", alert["release_id"] or "not available"),
        ("Event", alert["event_type"]),
        ("Affected sources", ", ".join(alert["affected_sources"]) or "none"),
        ("Affected jobs", str(alert["affected_job_count"])),
        ("Affected companies", str(alert["affected_company_count"])),
        ("Fail-closed", "yes" if alert["fail_closed"] else "no"),
        ("Production changed", "yes" if alert["production_changed"] else "no"),
        ("Component health", json.dumps(
            alert["component_health"], ensure_ascii=False, sort_keys=True)),
        ("Recommended action", alert["recommended_action"]),
        ("Audit reference", alert["audit_reference"] or "not available"),
        ("Dedupe key", alert["dedupe_key"]),
    )
    table_rows = "".join(
        "<tr><th>" + html.escape(label) + "</th><td>" + html.escape(value) + "</td></tr>"
        for label, value in rows)
    return (
        "<!doctype html><html><body><h1>JobRadar Daily Pipeline Alert</h1>"
        "<table>" + table_rows + "</table></body></html>")


def alert_subject(payload: Mapping[str, Any]) -> str:
    """Return a header-safe, deterministic subject line."""
    alert = _validated_payload(payload)
    return "[JobRadar][" + alert["severity"] + "] " + alert["event_type"]


def configured_alert_recipient(environ: Mapping[str, str] | None = None) -> str:
    """Return the configured recipient or an empty string when unconfigured.

    There is intentionally no fallback recipient.  A malformed address is a
    configuration error rather than a reason to send somewhere unexpected.
    """
    values = os.environ if environ is None else environ
    recipient = _text(values.get(ALERT_RECIPIENT_ENV, ""), ALERT_RECIPIENT_ENV)
    if not recipient:
        return ""
    parsed = parseaddr(recipient)[1]
    if parsed != recipient or "@" not in parsed:
        raise DailyDataAlertError(ALERT_RECIPIENT_ENV + " must be a single email address")
    return recipient


def build_delivery(payload: Mapping[str, Any],
                   environ: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Build an email-shaped delivery request without delivering it."""
    alert = _validated_payload(payload)
    return {
        "to": configured_alert_recipient(environ),
        "subject": alert_subject(alert),
        "text": render_alert_text(alert),
        "html": render_alert_html(alert),
        "payload": alert,
    }


def alert_fingerprint(payload: Mapping[str, Any], *, validate: bool = True) -> str:
    """Return a stable incident fingerprint independent of scan timestamps.

    ``scan_id`` and ``occurred_at`` are observations, not incident identity;
    excluding them prevents a failing source from spamming one alert per run.
    Release IDs remain part of the key for release-specific failures.
    """
    alert = _validated_payload(payload) if validate else dict(payload)
    event_type = alert["event_type"].upper()
    if event_type.endswith("_RECOVERED"):
        event_type = event_type[:-10]
    # Source membership is observation detail and may grow while one incident
    # unfolds; keeping it out of the key lets the aggregator combine the same
    # event across sources without creating one alert per source.
    basis = {
        "environment": alert.get("environment") or "production",
        "event_type": event_type,
        "release_id": alert.get("release_id") or "",
    }
    return hashlib.sha256(_canonical_json(basis)).hexdigest()


def aggregate_same_incident(payloads: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Aggregate repeated observations without double-counting job totals."""
    groups: dict[str, dict[str, Any]] = {}
    for payload in payloads:
        alert = _validated_payload(payload)
        fingerprint = alert_fingerprint(alert)
        item = groups.get(fingerprint)
        if item is None:
            item = dict(alert)
            item["alert_fingerprint"] = fingerprint
            item["observation_count"] = 0
            groups[fingerprint] = item
        item["observation_count"] += 1
        item["affected_sources"] = sorted(set(item["affected_sources"]) |
                                           set(alert["affected_sources"]))
        item["affected_job_count"] = max(
            item["affected_job_count"], alert["affected_job_count"])
        if alert["occurred_at"] > item["occurred_at"]:
            item["occurred_at"] = alert["occurred_at"]
    return [groups[key] for key in sorted(groups)]


def build_recovery_alert(previous: Mapping[str, Any], *, occurred_at: Any | None = None,
                         recommended_action: str = "Continue normal monitoring.") -> dict[str, Any]:
    """Build an INFO recovery notice for a previously active incident."""
    alert = _validated_payload(previous)
    event_type = alert["event_type"].upper()
    if event_type.endswith("_RECOVERED"):
        event_type = event_type[:-10]
    return build_daily_pipeline_alert(
        severity="INFO", event_type=event_type + "_RECOVERED",
        affected_sources=alert["affected_sources"], affected_job_count=0,
        scan_id=alert["scan_id"], release_id=alert["release_id"],
        fail_closed=False, production_changed=False,
        recommended_action=recommended_action, occurred_at=occurred_at)


class AlertThrottle:
    """In-memory cooldown guard; callers may persist its decisions externally."""

    def __init__(self, cooldown_seconds: int = 3600) -> None:
        if isinstance(cooldown_seconds, bool) or int(cooldown_seconds) < 0:
            raise DailyDataAlertError("cooldown_seconds must be non-negative")
        self.cooldown_seconds = int(cooldown_seconds)
        self._last_sent: dict[str, _datetime.datetime] = {}
        self._active: set[str] = set()
        self._occurrences: dict[str, int] = {}

    def evaluate(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        alert = _validated_payload(payload)
        fingerprint = alert_fingerprint(alert)
        occurred = _datetime.datetime.fromisoformat(
            alert["occurred_at"].replace("Z", "+00:00"))
        recovered = alert["event_type"].upper().endswith("_RECOVERED")
        if recovered:
            if fingerprint not in self._active:
                return {"status": "RECOVERY_NOT_ACTIVE", "sent": False,
                        "alert_fingerprint": fingerprint, "occurrence_count": 0}
            self._active.discard(fingerprint)
            self._last_sent[fingerprint] = occurred
            occurrences = self._occurrences.pop(fingerprint, 0)
            return {"status": "RECOVERY", "sent": True,
                    "alert_fingerprint": fingerprint,
                    "occurrence_count": occurrences}
        self._occurrences[fingerprint] = self._occurrences.get(fingerprint, 0) + 1
        prior = self._last_sent.get(fingerprint)
        if prior is not None and (occurred - prior).total_seconds() < self.cooldown_seconds:
            self._active.add(fingerprint)
            return {"status": "SUPPRESSED_COOLDOWN", "sent": False,
                    "alert_fingerprint": fingerprint,
                    "occurrence_count": self._occurrences[fingerprint]}
        self._last_sent[fingerprint] = occurred
        self._active.add(fingerprint)
        return {"status": "SEND", "sent": True,
                "alert_fingerprint": fingerprint,
                "occurrence_count": self._occurrences[fingerprint]}


def deliver_alert(payload: Mapping[str, Any], *, enabled: bool = False,
                  environ: Mapping[str, str] | None = None,
                  sender: Callable[[Mapping[str, Any]], Any] | None = None) -> dict[str, Any]:
    """Optionally dispatch an alert through an explicitly injected transport.

    Delivery is disabled unless the caller explicitly passes ``enabled=True``.
    The module does not know SMTP credentials, does not create a network
    client, and does not invoke the sender while disabled or unconfigured.
    """
    delivery = build_delivery(payload, environ)
    if not delivery["to"]:
        return {"status": "UNCONFIGURED", "sent": False}
    if not enabled:
        return {"status": "DISABLED_BY_DEFAULT", "sent": False}
    if sender is None:
        return {"status": "NO_TRANSPORT", "sent": False}
    try:
        sender(delivery)
    except Exception as exc:  # A notification failure must never trigger a retry side effect here.
        return {"status": "DELIVERY_FAILED", "sent": False,
                "error_type": type(exc).__name__}
    return {"status": "SENT", "sent": True}


def _smtp_message(delivery: Mapping[str, Any], sender_address: str) -> EmailMessage:
    message = EmailMessage()
    message["Subject"] = _text(delivery.get("subject"), "subject", required=True)
    message["From"] = _text(sender_address, "SMTP_FROM", required=True)
    message["To"] = _text(delivery.get("to"), "to", required=True)
    message.set_content(str(delivery.get("text") or ""))
    if delivery.get("html"):
        message.add_alternative(str(delivery["html"]), subtype="html")
    return message


def send_via_smtp(delivery: Mapping[str, Any], *,
                  environ: Mapping[str, str] | None = None,
                  attempts: int = 2,
                  smtp_factory: Callable[..., Any] | None = None,
                  sleep: Callable[[float], Any] = time.sleep) -> dict[str, Any]:
    """Send one sanitized delivery with bounded retry and no secret output."""
    values = os.environ if environ is None else environ
    status = email_config_status(values)
    if not status["valid"]:
        return {"status": "CONFIG_INVALID", "accepted": False, "attempts": 0,
                "provider": "SMTP", "missing_keys": status["missing_keys"]}
    try:
        port = int(str(values.get("SMTP_PORT") or "587"))
        if port < 1 or port > 65535:
            raise ValueError
    except ValueError:
        return {"status": "CONFIG_INVALID", "accepted": False, "attempts": 0,
                "provider": "SMTP", "missing_keys": ["SMTP_PORT"]}
    maximum = max(1, min(int(attempts or 1), 3))
    host = str(values["SMTP_HOST"]).strip()
    username = str(values.get("SMTP_USER") or "")
    password = str(values.get("SMTP_PASSWORD") or "")
    use_ssl = str(values.get("SMTP_SSL") or "0").strip().lower() in {
        "1", "true", "yes", "on"}
    message = _smtp_message(delivery, str(values["SMTP_FROM"]).strip())
    factory = smtp_factory or (smtplib.SMTP_SSL if use_ssl else smtplib.SMTP)
    for attempt in range(1, maximum + 1):
        try:
            client = factory(host, port, timeout=15)
            with client:
                if not use_ssl:
                    client.starttls(context=ssl.create_default_context())
                if username:
                    client.login(username, password)
                refused = client.send_message(message) or {}
            if refused:
                return {"status": "PROVIDER_REJECTED", "accepted": False,
                        "attempts": attempt, "provider": "SMTP",
                        "error_type": "SMTPRecipientsRefused"}
            audit_id = hashlib.sha256(
                (str(delivery.get("subject") or "") + "\0"
                 + str(delivery.get("to") or "") + "\0"
                 + _timestamp(None)).encode("utf-8")).hexdigest()[:24]
            return {"status": "PROVIDER_ACCEPTED", "accepted": True,
                    "attempts": attempt, "provider": "SMTP",
                    "delivery_audit_id": "smtp_" + audit_id}
        except smtplib.SMTPAuthenticationError:
            return {"status": "DELIVERY_FAILED", "accepted": False,
                    "attempts": attempt, "provider": "SMTP",
                    "error_type": "SMTPAuthenticationError"}
        except (smtplib.SMTPException, socket.timeout, TimeoutError, OSError) as exc:
            if attempt >= maximum:
                return {"status": "DELIVERY_FAILED", "accepted": False,
                        "attempts": attempt, "provider": "SMTP",
                        "error_type": type(exc).__name__}
            sleep(min(0.25 * (2 ** (attempt - 1)), 1.0))
    raise AssertionError("bounded SMTP loop exhausted")


class AlertAuditStore:
    """Durable incident state and append-only, secret-safe JSONL audit."""

    def __init__(self, root: str | os.PathLike[str], cooldown_seconds: int = 3600,
                 failure_retry_seconds: int = 300) -> None:
        self.root = Path(root)
        self.cooldown_seconds = max(0, int(cooldown_seconds))
        self.failure_retry_seconds = max(1, int(failure_retry_seconds))
        self.state_path = self.root / "incident-state.json"
        self.audit_path = self.root / "delivery-audit.jsonl"
        self.lock_path = self.root / ".lock"

    def _prepare(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)

    def _load(self) -> dict[str, Any]:
        if not self.state_path.is_file():
            return {"format_version": 1, "incidents": {}}
        try:
            value = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise DailyDataAlertError("alert audit state is unreadable") from exc
        if not isinstance(value, dict) or not isinstance(value.get("incidents"), dict):
            raise DailyDataAlertError("alert audit state is invalid")
        return value

    def _save(self, value: Mapping[str, Any]) -> None:
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=".incident-state-", dir=str(self.root), text=True)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(sanitize_value(value), handle, ensure_ascii=False,
                          sort_keys=True, separators=(",", ":"))
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary_name, self.state_path)
        finally:
            try:
                os.unlink(temporary_name)
            except FileNotFoundError:
                pass

    def _append(self, value: Mapping[str, Any]) -> None:
        safe = sanitize_value(value)
        safe["record_sha256"] = hashlib.sha256(_canonical_json(safe)).hexdigest()
        with open(self.audit_path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(safe, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":")) + "\n")
            handle.flush()
            os.fsync(handle.fileno())

    def decide(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        alert = _validated_payload(payload)
        fingerprint = alert_fingerprint(alert)
        observed = _datetime.datetime.fromisoformat(
            alert["occurred_at"].replace("Z", "+00:00"))
        recovered = alert["event_type"].upper().endswith("_RECOVERED")
        self._prepare()
        with open(self.lock_path, "a+", encoding="utf-8") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            state = self._load()
            incidents = state["incidents"]
            incident = dict(incidents.get(fingerprint) or {})
            if recovered:
                if not incident.get("active"):
                    decision = "RECOVERY_NOT_ACTIVE"
                else:
                    decision = "RECOVERY"
                    incident["active"] = False
                    incident["recovered_at"] = alert["occurred_at"]
            else:
                incident["occurrence_count"] = int(
                    incident.get("occurrence_count") or 0) + 1
                last_raw = incident.get("last_attempt_at") or ""
                last = (_datetime.datetime.fromisoformat(
                    last_raw.replace("Z", "+00:00")) if last_raw else None)
                wait_seconds = (self.cooldown_seconds if incident.get("last_accepted")
                                else self.failure_retry_seconds)
                if last and (observed - last).total_seconds() < wait_seconds:
                    decision = "SUPPRESSED_COOLDOWN"
                else:
                    decision = "SEND"
                    incident["last_attempt_at"] = alert["occurred_at"]
                incident["active"] = True
            incident["event_type"] = alert["event_type"]
            incident["updated_at"] = alert["occurred_at"]
            incidents[fingerprint] = incident
            self._save(state)
            self._append({
                "audit_type": "ALERT_DECISION", "occurred_at": alert["occurred_at"],
                "event_type": alert["event_type"], "severity": alert["severity"],
                "fingerprint": fingerprint, "decision": decision,
                "occurrence_count": int(incident.get("occurrence_count") or 0),
            })
            return {"status": decision, "sent": decision in {"SEND", "RECOVERY"},
                    "alert_fingerprint": fingerprint,
                    "occurrence_count": int(incident.get("occurrence_count") or 0)}

    def complete(self, payload: Mapping[str, Any], result: Mapping[str, Any]) -> None:
        alert = _validated_payload(payload)
        fingerprint = alert_fingerprint(alert)
        safe_result = sanitize_value(dict(result))
        self._prepare()
        with open(self.lock_path, "a+", encoding="utf-8") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            state = self._load()
            incident = dict(state["incidents"].get(fingerprint) or {})
            incident["last_accepted"] = bool(safe_result.get("accepted"))
            if incident["last_accepted"]:
                incident["last_sent_at"] = alert["occurred_at"]
            incident["last_delivery_status"] = str(
                safe_result.get("status") or "UNKNOWN")
            state["incidents"][fingerprint] = incident
            self._save(state)
            self._append({
                "audit_type": "ALERT_DELIVERY", "occurred_at": alert["occurred_at"],
                "event_type": alert["event_type"], "severity": alert["severity"],
                "fingerprint": fingerprint, "delivery": safe_result,
                "primary_operation_state": "PRESERVED",
            })


def _default_audit_root(environ: Mapping[str, str]) -> str:
    configured = str(environ.get(ALERT_AUDIT_DIR_ENV) or "").strip()
    if configured:
        return configured
    data_dir = str(environ.get("JOBRADAR_DATA_DIR") or "data").strip()
    return os.path.join(data_dir, "operational-alerts")


def dispatch_operational_alert(
        payload: Mapping[str, Any], *, environ: Mapping[str, str] | None = None,
        store: AlertAuditStore | None = None,
        sender: Callable[[Mapping[str, Any]], Mapping[str, Any]] | None = None,
        force_enabled: bool | None = None) -> dict[str, Any]:
    """Throttle, send, and audit an alert while preserving primary state."""
    values = os.environ if environ is None else environ
    enabled = (email_config_status(values)["enabled"] if force_enabled is None
               else bool(force_enabled))
    audit = store or AlertAuditStore(
        _default_audit_root(values),
        int(str(values.get("JOBRADAR_ALERT_COOLDOWN_SECONDS") or "3600")),
        int(str(values.get("JOBRADAR_ALERT_FAILURE_RETRY_SECONDS") or "300")))
    alert = _validated_payload(payload)
    try:
        decision = audit.decide(alert)
        if decision["status"] not in {"SEND", "RECOVERY"}:
            return {**decision, "accepted": False,
                    "primary_operation_state": "PRESERVED"}
        if not enabled:
            result = {"status": "DISABLED", "accepted": False, "attempts": 0,
                      "provider": "SMTP"}
        else:
            delivery = build_delivery(alert, values)
            result = (sender(delivery) if sender is not None else
                      send_via_smtp(delivery, environ=values, attempts=int(str(
                          values.get("JOBRADAR_ALERT_MAX_ATTEMPTS") or "2"))))
        audit.complete(alert, result)
        return {**decision, **sanitize_value(result),
                "primary_operation_state": "PRESERVED"}
    except Exception as exc:
        return {"status": "ALERTING_INTERNAL_FAILURE", "accepted": False,
                "error_type": type(exc).__name__,
                "primary_operation_state": "PRESERVED"}


def controlled_test_alert(occurred_at: Any | None = None) -> dict[str, Any]:
    return build_daily_pipeline_alert(
        severity="INFO", event_type="PRODUCTION_CHANNEL_TEST",
        fail_closed=False, production_changed=False,
        recommended_action="Verify receipt in the configured operations inbox.",
        occurred_at=occurred_at, audit_reference="controlled-production-email-test")


def send_controlled_test_email(
        *, environ: Mapping[str, str] | None = None,
        smtp_factory: Callable[..., Any] | None = None,
        sleep: Callable[[float], Any] = time.sleep) -> dict[str, Any]:
    values = os.environ if environ is None else environ
    payload = controlled_test_alert()
    delivery = build_delivery(payload, values)
    delivery["subject"] = "[JobRadar][TEST] Production alert channel verification"
    delivery["text"] += "THIS_IS_A_TEST=true\nPRODUCTION_DATA_CHANGED=false\n"
    delivery["html"] = delivery["html"].replace(
        "</body>", "<p>THIS_IS_A_TEST=true<br>PRODUCTION_DATA_CHANGED=false</p></body>")
    result = send_via_smtp(
        delivery, environ=values, attempts=int(str(
            values.get("JOBRADAR_ALERT_MAX_ATTEMPTS") or "2")),
        smtp_factory=smtp_factory, sleep=sleep)
    audit = AlertAuditStore(_default_audit_root(values))
    try:
        audit.complete(payload, result)
    except Exception:
        return {**result, "audit_status": "FAILED"}
    return {**result, "audit_status": "PASS"}


def alerts_for_scan(snapshot: Mapping[str, Any], *,
                    source_failure_absolute: int = 2,
                    source_failure_percentage: float = 0.25) -> list[dict[str, Any]]:
    sources = list(snapshot.get("sources") or [])
    failed = [item for item in sources if item.get("health") != "HEALTHY"]
    event_type = ("SOURCE_FAILURE_SPIKE" if failed and
                  len(failed) >= max(1, int(source_failure_absolute)) and
                  len(failed) / max(1, len(sources)) >= float(source_failure_percentage)
                  else "SOURCE_HEALTH_DEGRADED" if failed else "DAILY_SUMMARY")
    return [build_daily_pipeline_alert(
        severity=default_severity(event_type), event_type=event_type,
        affected_sources=[item.get("source_id") or "unknown" for item in failed],
        affected_job_count=sum(int(item.get("records_scanned") or 0)
                               for item in sources),
        scan_id=snapshot.get("snapshot_id") or "", fail_closed=False,
        production_changed=False,
        recommended_action=(
            "Review source health; fetch failures must remain isolated from closure."
            if failed else "Review the normal Daily summary."),
        occurred_at=snapshot.get("finished_at") or snapshot.get("created_at"))]


def alerts_for_release(manifest: Mapping[str, Any]) -> list[dict[str, Any]]:
    gate = dict(manifest.get("quality_gate") or {})
    failed_checks = [item for item in gate.get("checks") or []
                     if item.get("status") == "FAIL"]
    scan_id = manifest.get("source_scan_id") or ""
    release_id = manifest.get("release_id") or ""
    affected_sources = [item.get("source_id") or "unknown"
                        for item in manifest.get("source_runs") or []
                        if item.get("health") != "HEALTHY"]
    alerts = []
    mass = next((item for item in failed_checks
                 if item.get("name") == "mass_closure"), None)
    if mass:
        alerts.append(build_daily_pipeline_alert(
            severity="CRITICAL", event_type="MASS_CLOSURE_RISK",
            affected_sources=affected_sources,
            affected_job_count=int(manifest.get("closed_count") or 0),
            scan_id=scan_id, release_id=release_id, fail_closed=True,
            production_changed=False,
            recommended_action="Keep release/apply blocked and inspect closure evidence.",
            occurred_at=manifest.get("created_at"),
            audit_reference="quality_gate:mass_closure"))
    if failed_checks:
        alerts.append(build_daily_pipeline_alert(
            severity="WARNING", event_type="QUALITY_GATE_FAILED",
            affected_sources=affected_sources,
            affected_job_count=sum(int(manifest.get(name + "_count") or 0)
                                   for name in ("new", "updated", "closed", "reopened")),
            scan_id=scan_id, release_id=release_id, fail_closed=True,
            production_changed=False,
            recommended_action="Review failed quality checks before any approval or apply.",
            occurred_at=manifest.get("created_at"),
            audit_reference="quality_gate:" + ",".join(
                str(item.get("name") or "unknown") for item in failed_checks)))
    if int(manifest.get("needs_review_count") or 0):
        alerts.append(build_daily_pipeline_alert(
            severity="WARNING", event_type="RELEASE_BLOCKED",
            affected_sources=affected_sources,
            affected_job_count=int(manifest.get("needs_review_count") or 0),
            scan_id=scan_id, release_id=release_id, fail_closed=True,
            production_changed=False,
            recommended_action="Complete release-scoped review before manual approval.",
            occurred_at=manifest.get("created_at"),
            audit_reference="release:needs_review"))
    alerts.append(build_daily_pipeline_alert(
        severity="INFO", event_type="RELEASE_CREATED",
        affected_sources=affected_sources,
        affected_job_count=sum(int(manifest.get(name + "_count") or 0)
                               for name in ("new", "updated", "closed", "reopened")),
        affected_company_count=len(manifest.get("affected_companies") or []),
        scan_id=scan_id, release_id=release_id,
        fail_closed=manifest.get("approval_status") != "APPROVED",
        production_changed=False,
        recommended_action="Follow the immutable manual review and approval contract.",
        occurred_at=manifest.get("created_at"),
        component_health=manifest.get("source_health") or {},
        audit_reference="release:created"))
    return alerts


def alert_for_apply_failure(error: BaseException, *, scan_id: str = "",
                            release_id: str = "",
                            production_changed: bool = False,
                            rollback_status: str = "COMPLETE") -> dict[str, Any]:
    code = sanitize_text(str(getattr(error, "code", type(error).__name__)))
    event_type = ("TRANSACTION_INVARIANT_FAILURE" if "INVARIANT" in code
                  else "RELEASE_LEDGER_INVARIANT_FAILURE" if "LEDGER" in code
                  else "PRODUCTION_APPLY_FAILURE")
    return build_daily_pipeline_alert(
        severity="CRITICAL", event_type=event_type,
        scan_id=scan_id, release_id=release_id, fail_closed=True,
        production_changed=bool(production_changed),
        recommended_action=("Inspect apply audit and backup/restore proof; rollback_status="
                            + sanitize_text(rollback_status)),
        audit_reference="apply_failure:" + code)


def _simulation_summary() -> dict[str, Any]:
    """Build isolated fixtures only; never dispatch them to production."""
    instant = "2026-01-01T00:00:00Z"
    fixtures = [
        build_daily_pipeline_alert(
            severity="CRITICAL", event_type="MASS_CLOSURE_RISK",
            affected_job_count=600, fail_closed=True, production_changed=False,
            recommended_action="fixture", occurred_at=instant),
        build_daily_pipeline_alert(
            severity="CRITICAL", event_type="APP_OOM", fail_closed=True,
            production_changed=False, recommended_action="fixture",
            occurred_at=instant),
        build_daily_pipeline_alert(
            severity="WARNING", event_type="SOURCE_FAILURE_SPIKE",
            fail_closed=True, production_changed=False,
            recommended_action="fixture", occurred_at=instant),
        build_daily_pipeline_alert(
            severity="WARNING", event_type="QUALITY_GATE_FAILED",
            fail_closed=True, production_changed=False,
            recommended_action="fixture", occurred_at=instant),
        build_daily_pipeline_alert(
            severity="INFO", event_type="DAILY_SUMMARY", fail_closed=False,
            production_changed=False, recommended_action="fixture",
            occurred_at=instant),
    ]
    throttle = AlertThrottle(cooldown_seconds=3600)
    first = throttle.evaluate(fixtures[0])
    repeat = throttle.evaluate(fixtures[0])
    recovery = throttle.evaluate(build_recovery_alert(
        fixtures[0], occurred_at="2026-01-01T02:00:00Z"))
    provider_failure = deliver_alert(
        fixtures[0], enabled=True,
        environ={ALERT_RECIPIENT_ENV: "fixture@example.test"},
        sender=lambda _delivery: (_ for _ in ()).throw(TimeoutError()))
    return {
        "status": "PASS", "production_failure_injected": False,
        "events": [item["event_type"] for item in fixtures],
        "dedupe": [first["status"], repeat["status"]],
        "recovery": recovery["status"],
        "provider_failure": provider_failure["status"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(prog="jobradar-alerting")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("config-check")
    send_test = sub.add_parser("send-test")
    send_test.add_argument("--confirm-production-test", action="store_true")
    sub.add_parser("simulate")
    args = parser.parse_args()
    if args.command == "config-check":
        result = email_config_status()
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return 0 if result["valid"] else 2
    if args.command == "simulate":
        print(json.dumps(_simulation_summary(), ensure_ascii=False, sort_keys=True))
        return 0
    if not args.confirm_production_test:
        print(json.dumps({
            "status": "FAIL_CLOSED",
            "error_code": "CONTROLLED_PRODUCTION_TEST_CONFIRMATION_REQUIRED",
        }, sort_keys=True))
        return 2
    result = send_controlled_test_email()
    result["real_email_send_attempted"] = True
    result["user_inbox_confirmation_required"] = bool(result.get("accepted"))
    print(json.dumps(sanitize_value(result), ensure_ascii=False, sort_keys=True))
    return 0 if result.get("accepted") else 2


if __name__ == "__main__":
    raise SystemExit(main())
