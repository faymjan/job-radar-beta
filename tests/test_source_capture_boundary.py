"""Static guard: cloud systemd may not invoke login-based document capture."""
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_systemd_is_receiver_only():
    service = (ROOT / "deploy/systemd/job-radar-beta-collect.service").read_text()
    assert "sync-cron" in service
    assert "monitor-document-sources" not in service
    assert "monitor-ats" not in service
    assert "monitor-ncss" not in service
    assert "cloud_receiver" in service


def test_manifestless_document_monitor_does_not_capture():
    source = (ROOT / "app/job_radar.py").read_text()
    block = source.split('if cmd == "monitor-document-sources":', 1)[1]
    block = block.split('if cmd == "data-fusion":', 1)[0]
    assert "source_authorization.verify_all" not in block
    assert "source_authorization.capture_public_sources" not in block
    assert "tasks.sync_cron" in block


def test_cloud_receiver_rejects_login_capture():
    import os
    import sys
    sys.path.insert(0, str(ROOT / "app"))
    import source_authorization
    previous = os.environ.get("JOBRADAR_RUNTIME_ROLE")
    os.environ["JOBRADAR_RUNTIME_ROLE"] = "cloud_receiver"
    try:
        assert source_authorization.cloud_capture_disabled()
        result = source_authorization.verify_provider("tencent_docs")
        assert result["error"] == "cloud_capture_disabled"
        status, payload = source_authorization.start("td1", "boundary-test")
        assert status == "cloud_capture_disabled"
        assert payload["runtime"]["storesEncryptedSession"] is False
    finally:
        if previous is None:
            os.environ.pop("JOBRADAR_RUNTIME_ROLE", None)
        else:
            os.environ["JOBRADAR_RUNTIME_ROLE"] = previous


def test_launch_agent_has_no_secret_or_cookie_and_is_scheduled():
    plist = (ROOT / "client_sync/launchd/com.job-radar.client-sync.plist").read_text()
    assert "<key>SYNC_SECRET</key>" not in plist
    assert "<key>Cookie</key>" not in plist
    assert "StartInterval" in plist
    assert "86400" in plist
    assert "install_launch_agent.sh" in plist


def test_p0_reports_keep_unresolved_source_rows_quarantined():
    import json
    status = json.loads((ROOT / "reports/phase1-fresh-p0/phase1_status_parse_p0_20260729.json").read_text())
    assert status["status"] == "P0" and status["count"] == 315
    assert all(row["publicVisibilityImpact"] == "remain_public_visible" for row in status["rows"])
    sheets = json.loads((ROOT / "reports/phase1_tencent_mapping_repair_20260729.json").read_text())
    assert len(sheets["sheets"]) == 9
    assert all(not row["lkgState"].startswith("lost") for row in sheets["sheets"])
