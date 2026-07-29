# -*- coding: utf-8 -*-
"""Tencent damaged-capture quarantine and company-lead regression."""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
TMP = tempfile.mkdtemp(prefix="jrb_tencent_sheet_p0_test_")
os.environ.update({
    "DATABASE_BACKEND": "sqlite",
    "DATABASE_URL": "",
    "SESSION_SECRET": "x" * 24,
    "SIGN_SECRET": "y" * 24,
    "CSRF_SECRET": "z" * 24,
    "SYNC_SECRET": "s" * 24,
    "JOBRADAR_DATA_DIR": TMP,
})
sys.path.insert(0, str(ROOT / "app"))

from collectors import SourceParseError, parse_company_leads
import store
import tasks


def _active_occurrences(source_id):
    connection = store.conn()
    try:
        return int(connection.execute(
            "SELECT COUNT(*) FROM job_source_occurrences "
            "WHERE source_id=? AND active=1",
            (source_id,),
        ).fetchone()[0])
    finally:
        connection.close()


def _active_company_leads(source_id):
    connection = store.conn()
    try:
        return int(connection.execute(
            "SELECT COUNT(*) FROM source_company_leads "
            "WHERE source_id=? AND active=1",
            (source_id,),
        ).fetchone()[0])
    finally:
        connection.close()


def _assert_reports():
    mapping = json.loads((
        ROOT / "reports/phase1_tencent_mapping_repair_20260729.json"
    ).read_text())
    assert len(mapping["sheets"]) == 9
    damaged = [
        row for row in mapping["sheets"]
        if row["classification"] == "DATA_FILE_DAMAGED"
    ]
    assert len(damaged) == 8
    assert all(row["errorCode"] == "CAPTURE_PAYLOAD_EMPTY" for row in damaged)
    assert all("not absence-eligible" in row["lkgState"] for row in damaged)
    assert all(row["repairedRows"] == 0 for row in damaged)
    lead = next(
        row for row in mapping["sheets"]
        if row["classification"] == "COMPANY_LEVEL_LEADS"
    )
    assert lead["documentId"] == "DSk5mSGV0Z1BEcklw"
    assert lead["sheetId"] == "BB08J2"
    assert lead["rawRows"] == 3787 and lead["nonEmptyRows"] == 3608
    assert lead["parsedRowsBeforeDedup"] == 3605
    assert lead["repairedRows"] == 3603 and lead["duplicateRows"] == 2
    assert mapping["summary"]["atomicJobsPublished"] == 0

    classification = json.loads((
        ROOT / "reports/phase1_tencent_empty_sheet_classification_20260729.json"
    ).read_text())
    assert sum(classification["classificationCounts"].values()) == 16
    assert classification["classificationCounts"] == {
        "GUIDANCE_NON_JOB": 7,
        "COMPANY_LEVEL_LEADS": 1,
        "DATA_FILE_DAMAGED": 8,
        "MAPPING_ERROR": 0,
        "EMPTY_DATA_REGION": 0,
    }


def main():
    try:
        _assert_reports()
        rows = [
            ["更新时间", "行业", "企业名称", "企业性质", "届次", "内推码",
             "批次", "网申地址", "备注"],
            ["46231", "游戏", "示例游戏", "民企", "26届,27届", "ABC123",
             "秋招提前批", "https://example.com/lead/1", ""],
            ["46230", "科技", "示例科技", "外企", "27届", "",
             "秋招", "https://example.com/lead/2", ""],
            ["46230", "科技", "示例科技", "外企", "27届", "",
             "秋招", "https://example.com/lead/2", ""],
        ]
        leads = parse_company_leads({"rows": rows}, "td27_delivery")
        assert len(leads) == 2
        assert all(lead["lead_key"].startswith("td27_delivery:lead:") for lead in leads)

        store.init_db()
        old_job = {
            "job_id": "tencent-lkg-job",
            "company": "保留公司",
            "position": "保留岗位",
            "location": "北京",
            "apply_url": "https://example.com/jobs/lkg",
            "sources": ["td27_delivery"],
        }
        store.upsert_job(
            old_job, source_records={"td27_delivery": dict(old_job)})
        store.upsert_source_occurrence(
            "td27_delivery", "td27_delivery:lkg", old_job["job_id"])
        jobs_before = store.count_jobs()
        occurrences_before = _active_occurrences("td27_delivery")

        first = tasks.import_authorized_source_payload(
            "td27_delivery", {"rows": rows}, origin="client_sync_test",
            normalize_openings=False)
        assert first["kind"] == "company_leads"
        assert first["rows"] == 2 and first["new"] == 2
        second = tasks.import_authorized_source_payload(
            "td27_delivery", {"rows": rows}, origin="client_sync_test",
            normalize_openings=False)
        assert second["rows"] == 2
        assert second["new"] == 0 and second["changed"] == 0
        assert store.count_jobs() == jobs_before
        assert _active_occurrences("td27_delivery") == occurrences_before

        try:
            tasks.import_authorized_source_payload(
                "td27_delivery", {"rows": [["", ""], ["", ""]]},
                origin="client_sync_test", normalize_openings=False)
        except SourceParseError:
            pass
        else:
            raise AssertionError("blank capture must remain quarantined")
        assert store.count_jobs() == jobs_before
        assert _active_occurrences("td27_delivery") == occurrences_before
        assert _active_company_leads("td27_delivery") == 2
        print("[OK] Tencent damaged payloads stay quarantined; company leads are idempotent and do not deactivate job LKG")
        return 0
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
