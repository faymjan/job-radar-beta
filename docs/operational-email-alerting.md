# JobRadar operational email alerting and Level-1 automation contract

This document covers Daily/Release operational alerts. VIP job digests remain a
separate product notification flow. Operational alert delivery is a sidecar:
delivery failures are audited and never change scan, gate, release, rollback, or
apply transaction state.

## Production configuration

All values are injected through the production environment. No recipient or
provider credential has a code fallback.

- `JOBRADAR_ALERT_EMAIL`: one operational recipient.
- `JOBRADAR_ALERTING_ENABLED`: disabled until the real provider test passes.
- `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`,
  `SMTP_SSL`: existing SMTP provider contract.
- `JOBRADAR_ALERT_COOLDOWN_SECONDS`: same-incident cooldown.
- `JOBRADAR_ALERT_FAILURE_RETRY_SECONDS`: delay before a failed delivery can be
  attempted again.
- `JOBRADAR_ALERT_MAX_ATTEMPTS`: bounded provider attempts, clamped to 1–3.
- `JOBRADAR_ALERT_502_WINDOW_SECONDS`, `JOBRADAR_ALERT_502_THRESHOLD`: bounded
  external health-probe window.

Secrets must be entered only through the protected production environment file
or an equivalent secret manager. Configuration and audit commands report key
presence, never values.

## Severity and delivery behavior

Critical events cover apply/transaction/ledger/data/lineage failures, mass
closure, app or worker OOM, unexpected restart, and a sustained HTTP 502 window.
Warnings cover blocked baselines/releases, failed quality/source-health gates,
identity drift, excessive review, service degradation, and backup/restore proof
anomalies. Normal Daily and Release summaries are informational.

Every alert contains environment, UTC timestamp, severity, stable event type,
scan/release IDs when available, bounded source/job/company counts, fail-closed
and production-changed flags, component health, recommended action, audit
reference, and a deterministic dedupe key. A recursive sanitizer redacts secret
keys, authentication and Cookie headers, API/session tokens, SMTP passwords, and
credentials embedded in database URLs before rendering or audit persistence.

The filesystem audit under `JOBRADAR_ALERT_AUDIT_DIR` stores an atomic incident
state plus append-only checksummed JSONL decisions/delivery outcomes. It provides
dedupe, configurable cooldown, occurrence counts, bounded failure retry, and one
recovery notice. It requires no PostgreSQL migration; production remains schema
0030.

## Runtime coverage

`daily_data_monitor.py` runs on the host and targets only
`job-radar-beta-app` and `job-radar-beta-profile-worker-1`. It combines targeted
Docker state and OOM events with a bounded HTTPS health probe. It does not mount
the Docker socket into a container, use host networking/IPC, enumerate or mutate
Rice services, or restart any service. A controlled deployment must run
`ack-current` before enabling its timer so the expected container replacement is
not classified as an unexpected restart.

The alert-monitor timer is distinct from the Daily scheduler. It may be enabled
only after a real provider-accepted test. The Daily timer remains disabled.

## Secret-safe production acceptance

Run these commands on the production host after configuration is entered through
the protected terminal/environment:

```bash
python3 app/daily_data_alerting.py config-check
python3 app/daily_data_alerting.py send-test --confirm-production-test
python3 app/daily_data_monitor.py ack-current
```

The controlled message subject is exactly
`[JobRadar][TEST] Production alert channel verification`, and its body identifies
`THIS_IS_A_TEST=true` and `PRODUCTION_DATA_CHANGED=false`. SMTP acceptance is not
the same as inbox delivery; the operator must separately confirm the inbox.

## Level-1 Daily automation readiness

The future Level-1 coordinator uses a non-blocking single-flight file lock and
an atomic phase file. A persistent missed run starts one catch-up attempt. If a
prior process still owns the lock, the next trigger returns
`SCAN_ALREADY_RUNNING` without creating another scan. A crash after scanning
resumes the recorded immutable scan artifact rather than advancing a cursor or
creating another scan. Release creation is always `MANUAL_APPROVAL`; the
coordinator has no approve or apply path. The production cursor remains owned by
the existing database transaction.

The business timezone is explicitly `Asia/Shanghai`. The provided Daily timer
has no install target and must remain disabled until later manual scans validate
missing streaks 1/2/3, CLOSED, REOPENED, false-close, and false-reopen behavior.
Level 2 is not ready and Level 3 is not recommended.
