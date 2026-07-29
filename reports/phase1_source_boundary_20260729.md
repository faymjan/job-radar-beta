# Source capture boundary (P0 checkpoint)

The checked-in unit is `deploy/systemd/job-radar-beta-collect.service`. Its
runtime host is the cloud host running the `job-radar-beta-app` Docker
container; the unit itself does not contain a hostname or provider credential.
The complete command is:

```text
/usr/bin/docker exec -e JOBRADAR_RUNTIME_ROLE=cloud_receiver \
  job-radar-beta-app python job_radar.py sync-cron
```

The container depends on Docker (`After=` and `Requires=`), the application
database configured by its deployment environment, and the `/api/sync/upload`
staging directory. The access target is the JobRadar application database and
staged client upload queue only. Data flow is:

```text
Mac Chrome/user export -> client_sync -> /api/sync/upload
  -> signature/idempotency/integrity validation -> staging
  -> sync-cron claim -> reconcile -> atomic serving publish -> deadline/canonical recompute
```

The service no longer runs `monitor-document-sources`, `monitor-ats`,
`monitor-ncss`, Playwright, `verify_all`, or `capture_public_sources`. A
manifestless `monitor-document-sources` invocation is also receiver-only and
delegates to `tasks.sync_cron()`. No cloud process is allowed to hold a
Tencent/WPS/Feishu login cookie.

macOS scheduling is formalized by
`client_sync/launchd/install_launch_agent.sh`. It materializes the LaunchAgent
with the local repository and `$HOME` paths, requires the user's mode-600
keystore, installs `~/Library/LaunchAgents/com.job-radar.client-sync.plist`,
and enables a 24-hour interval. The plist contains no secret or cookie.

Current release status remains
`PHASE1_SOURCE_MONITORING_CODE_READY_WITH_P0_BLOCKERS` until the eight damaged
Tencent Sheet payloads are recaptured and the external Mac two-run evidence is
supplied. The ninth reviewed Sheet is a company-level lead source; its 3,603
stable records were published through the application pipeline without
creating atomic jobs.
