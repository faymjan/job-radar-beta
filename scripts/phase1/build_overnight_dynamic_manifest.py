#!/usr/bin/env python3
"""Build the credential-free browser discovery manifest and failure receipts."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "reports" / "overnight"
SCHEMA_VERSION = "jobradar.dynamic-manifest/v2"
CAPTURED_AT = "2026-07-30T03:10:00+08:00"


TENCENT_DOCUMENTS = [
    (
        "td1", "2027届校招信息汇总表", "DQUNxdHRXcndkeHFK",
        [
            ("pxm0u9", "必看!!使用说明", "Z200", "instructions"),
            ("986nx3", "27秋招", "AA2166", "job_table"),
        ],
    ),
    (
        "td_spring26", "2026届春招汇总表", "DQUZ5RUdFd2hveXJm",
        [
            ("ftwtwz", "必看!!使用说明", "AB163", "instructions"),
            ("eno0p4", "2026春招表", "Z3849", "job_table"),
            ("BB08J2", "2026秋招表", "A2", "job_table"),
            ("uou3fn", "求职科普", "Z200", "instructions"),
            ("697ld1", "2026企业内推", "Z232", "company_lead_table"),
        ],
    ),
    (
        "td4", "2027秋招提前批+正式批", "DRm1QbFBUeFFiakF1",
        [
            ("0ors3x", "27届秋招", "AB979", "job_table"),
            ("ev4trx", "内推码合集", "Z200", "company_lead_table"),
        ],
    ),
    (
        "td27_delivery", "2027校招投递表", "DSk5mSGV0Z1BEcklw",
        [
            ("kh2o4d", "2027校招正式版", "Z201", "job_table"),
            ("BB08J2", "2027校招体验版", "AA706", "job_table"),
            ("5zaxmq", "2027实习正式版", "Z199", "job_table"),
            ("6dipzo", "免费笔面试资料", "Z200", "resource_page"),
        ],
    ),
    (
        "td_niuma_delivery", "牛马学姐2027校招投递表正式版", "DSm5KSWxoYUNvcnJu",
        [
            ("o7lb4u", "筛选岗位方法", "Z200", "instructions"),
            ("BB08J2", "总表", "AB1274", "job_table"),
            ("jbc2ep", "国央企（周更）", "AB575", "job_table"),
            ("8izlxh", "外企（周更）", "AB248", "job_table"),
            ("rg50mb", "往届生（周更）", "AB673", "job_table"),
            ("ffm7do", "笔面试资料", "Z200", "resource_page"),
        ],
    ),
]


WPS_SUMMARY_SHEETS = [
    ("总表", "job_table"),
    ("26-28届实习汇总", "job_table"),
    ("央国企求职陪跑", "instructions"),
    ("央国企名录收集", "company_lead_table"),
    ("四川省各省属及央国企招聘信息及要求", "job_table"),
    ("25届春招（暂停更新）", "job_table"),
    ("Sheet15", "other"),
]


FEISHU_DOCUMENTS = [
    (
        "fs24", "24-26届校招", "shrcnSysjxPBwHaDwqnGK5btTad",
        [
            ("shrcnSysjxPBwHaDwqnGK5btTad", "24-26届校招", "job_table", 5188),
        ],
    ),
    (
        "xiaolin", "2027届校招/实习-小林", "M7p6bYxFWa3GcXscQ1HcHaAWnod",
        [
            ("tbl9yRzedJi2IHX3", "26-27届校招信息汇总表（手机端点这里切换附表）", "job_table", 80),
            ("tblAgJehfClJn4ou", "26届校招表（手机端点这里切换附表）", "job_table", 11530),
            ("ldxZOyskGdWthby1", "必读文档", "instructions", None),
            ("ldxCQc1fEQzn7ZmV", "面经分享（每日更新）", "resource_page", None),
            ("tblFnpsGtmLIOSaK", "选岗思路", "instructions", 95),
            ("blkFfHS8S97fYwk5", "统计栏", "statistics", None),
        ],
    ),
    (
        "fs27_early", "27届秋招（提前批）招聘信息汇总表", "NrtAw5tHMiUnmikVYh5cf6t2nOh",
        [
            ("tblyOvvoidZbt6UU", "数据表", "job_table", 2370),
            ("blkdahMHUagtxtUl", "仪表盘", "statistics", None),
        ],
    ),
]


RETRY_DIAGNOSTICS = {
    "tencent_docs": [
        {"attempt": 1, "path": "official_export", "result": "disabled_by_upstream_permission"},
        {"attempt": 2, "path": "page_resource_inventory", "result": "no_structured_response_body_bundle"},
        {"attempt": 3, "path": "page_internal_data_object", "result": "rendered_grid_available_but_structured_object_not_exposed"},
    ],
    "feishu": [
        {"attempt": 1, "path": "official_export", "result": "not_exposed_in_view_only_ui"},
        {"attempt": 2, "path": "select_all_copy", "result": "clipboard_empty"},
        {"attempt": 3, "path": "inline_bootstrap_object", "result": "configuration_present_but_record_payload_absent"},
    ],
    "wps": [
        {"attempt": 1, "path": "download_event", "result": "timeout_no_download"},
        {"attempt": 2, "path": "export_as", "result": "upstream_prohibits_save_and_download"},
        {"attempt": 3, "path": "range_copy", "result": "clipboard_empty"},
    ],
}


def write_json(path: Path, value: object) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()
    path.write_bytes(encoded)
    return hashlib.sha256(encoded).hexdigest()


def last_row(cell: str) -> int | None:
    match = re.search(r"(\d+)$", cell)
    return int(match.group(1)) if match else None


def synthetic_id(document_id: str, name: str) -> str:
    digest = hashlib.sha256(f"{document_id}\0{name}".encode()).hexdigest()[:16]
    return f"synthetic-name-v1-{digest}"


def failed_sheet(
    provider: str,
    source_id: str,
    document_name: str,
    document_id: str,
    sheet_id: str,
    sheet_name: str,
    classification: str,
    declared_rows: int | None,
    *,
    last_cell: str = "",
) -> dict:
    data_bearing = classification in {"job_table", "company_lead_table"}
    terminal_status = "fresh_capture_failed" if data_bearing else "scanned_non_job"
    retries = RETRY_DIAGNOSTICS[provider] if data_bearing else []
    safe_name = re.sub(r"[^A-Za-z0-9_-]+", "_", sheet_id).strip("_")
    raw_rel = f"reports/overnight/raw/{'tencent' if provider == 'tencent_docs' else provider}/{source_id}__{safe_name}__capture-attempt.json"
    receipt_rel = f"reports/overnight/receipts/{'tencent' if provider == 'tencent_docs' else provider}/{source_id}__{safe_name}.json"
    attempt = {
        "schema_version": "jobradar.capture-attempt/v1",
        "provider": provider,
        "source_id": source_id,
        "top_level_document_name": document_name,
        "top_level_document_id": document_id,
        "sheet_name": sheet_name,
        "sheet_stable_id": sheet_id,
        "classification": classification,
        "permission_state": "authorized_page_readable",
        "observed_last_cell": last_cell or None,
        "page_declared_rows": declared_rows,
        "captured_at": CAPTURED_AT,
        "retries": retries,
        "terminal_status": terminal_status,
        "credential_data_persisted": False,
        "lkg_used_as_fresh": False,
    }
    attempt_hash = write_json(ROOT / raw_rel, attempt)
    receipt = {
        "schema_version": "jobradar.capture-receipt/v1",
        "source": {
            "source_id": source_id,
            "provider": provider,
            "top_level_document_name": document_name,
            "top_level_document_id": document_id,
        },
        "sheet": {"name": sheet_name, "stable_id": sheet_id},
        "classification": classification,
        "permission_state": "authorized_page_readable",
        "capture": {
            "captured_at": CAPTURED_AT,
            "raw_attempt_snapshot": raw_rel,
            "attempt_snapshot_sha256": attempt_hash,
            "payload_sha256": None,
        },
        "rows": {
            "page_declared_rows": declared_rows,
            "actual_physical_rows": 0,
            "successfully_parsed_rows": 0,
        },
        "retries": retries,
        "status": terminal_status,
        "lkg_retained_separately": data_bearing,
        "lkg_used_as_fresh": False,
    }
    receipt_hash = write_json(ROOT / receipt_rel, receipt)
    return {
        "name": sheet_name,
        "stable_id": sheet_id,
        "source_type": provider,
        "classification": classification,
        "permission_state": "authorized_page_readable",
        "page_declared_rows": declared_rows,
        "observed_last_cell": last_cell or None,
        "actual_physical_rows": 0,
        "successfully_parsed_rows": 0,
        "payload_sha256": None,
        "captured_at": CAPTURED_AT,
        "schema_version": SCHEMA_VERSION,
        "status": terminal_status,
        "receipt": receipt_rel,
        "receipt_sha256": receipt_hash,
    }


def derived_wps_view(source_id: str, document_name: str, document_id: str) -> dict:
    sheet_id = synthetic_id(document_id, "甘特图")
    receipt_rel = f"reports/overnight/receipts/wps/{source_id}__{sheet_id}.json"
    receipt = {
        "schema_version": "jobradar.capture-receipt/v1",
        "source": {
            "source_id": source_id,
            "provider": "wps",
            "top_level_document_name": document_name,
            "top_level_document_id": document_id,
        },
        "sheet": {"name": "甘特图", "stable_id": sheet_id},
        "classification": "derived_view",
        "permission_state": "authorized_page_readable",
        "capture": {"captured_at": CAPTURED_AT, "payload_sha256": None},
        "rows": {"actual_physical_rows": 0, "successfully_parsed_rows": 0},
        "status": "scanned_non_job_derived_view",
    }
    receipt_hash = write_json(ROOT / receipt_rel, receipt)
    return {
        "name": "甘特图",
        "stable_id": sheet_id,
        "stable_id_scope": "document_name_hash",
        "source_type": "wps_derived_view",
        "classification": "derived_view",
        "permission_state": "authorized_page_readable",
        "page_declared_rows": None,
        "actual_physical_rows": 0,
        "successfully_parsed_rows": 0,
        "payload_sha256": None,
        "captured_at": CAPTURED_AT,
        "schema_version": SCHEMA_VERSION,
        "status": "scanned_non_job_derived_view",
        "receipt": receipt_rel,
        "receipt_sha256": receipt_hash,
    }


def load_success_fragment(name: str) -> dict:
    path = OUT / "manifest" / name
    data = json.loads(path.read_text(encoding="utf-8"))
    return data["documents"][0]


def main() -> None:
    documents = []

    for source_id, document_name, document_id, sheets in TENCENT_DOCUMENTS:
        manifest_sheets = []
        for sheet_id, sheet_name, last_cell, classification in sheets:
            manifest_sheets.append(failed_sheet(
                "tencent_docs", source_id, document_name, document_id,
                sheet_id, sheet_name, classification, last_row(last_cell),
                last_cell=last_cell,
            ))
        documents.append({
            "provider": "tencent_docs",
            "source_id": source_id,
            "name": document_name,
            "stable_id": document_id,
            "permission_state": "authorized_page_readable_export_disabled",
            "sheets": manifest_sheets,
        })

    summary_sheets = []
    for name, classification in WPS_SUMMARY_SHEETS:
        sheet_id = synthetic_id("cgwTrw5tEYiR", name)
        summary_sheets.append(failed_sheet(
            "wps", "wps_summary", "求职信息汇总表", "cgwTrw5tEYiR",
            sheet_id, name, classification, None,
        ))
    documents.append({
        "provider": "wps",
        "source_id": "wps_summary",
        "name": "求职信息汇总表",
        "stable_id": "cgwTrw5tEYiR",
        "permission_state": "authorized_page_readable_export_prohibited",
        "sheets": summary_sheets,
    })

    for fragment_name in (
        "wps_foreign_june__ck8dh6XKHmg9.json",
        "wps_foreign_july__csASwdBT78i0.json",
    ):
        document = load_success_fragment(fragment_name)
        document["provider"] = "wps"
        document["sheets"].append(derived_wps_view(
            document["source_id"], document["name"], document["stable_id"]
        ))
        documents.append(document)

    for source_id, document_name, document_id, sheets in FEISHU_DOCUMENTS:
        manifest_sheets = []
        for sheet_id, sheet_name, classification, declared_rows in sheets:
            manifest_sheets.append(failed_sheet(
                "feishu", source_id, document_name, document_id,
                sheet_id, sheet_name, classification, declared_rows,
            ))
        documents.append({
            "provider": "feishu",
            "source_id": source_id,
            "name": document_name,
            "stable_id": document_id,
            "permission_state": "authorized_page_readable_export_not_exposed",
            "sheets": manifest_sheets,
        })

    sheets = [sheet for document in documents for sheet in document["sheets"]]
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "discovery": {
            "method": "authenticated_chrome_dynamic_ui",
            "top_level_documents": len(documents),
            "sheet_table_view_items": len(sheets),
            "baseline_was_not_used_as_limit": True,
            "credentials_persisted": False,
        },
        "summary": {
            "fresh_complete": sum(sheet["status"].startswith("complete") for sheet in sheets),
            "scanned_non_job": sum(sheet["status"].startswith("scanned_non_job") for sheet in sheets),
            "fresh_failed": sum(sheet["status"] == "fresh_capture_failed" for sheet in sheets),
            "job_type_items": sum(sheet["classification"] == "job_table" for sheet in sheets),
        },
        "documents": documents,
    }
    manifest_path = OUT / "manifest" / "full_dynamic_manifest_20260730.json"
    manifest_hash = write_json(manifest_path, manifest)

    checkpoint = {
        "schema_version": "jobradar.full-refresh-checkpoint/v1",
        "stage": "dynamic_discovery_and_capture_attempts",
        "generated_at": manifest["generated_at"],
        "manifest": str(manifest_path.relative_to(ROOT)),
        "manifest_sha256": manifest_hash,
        "documents": len(documents),
        "sheet_table_view_items": len(sheets),
        "fresh_complete": manifest["summary"]["fresh_complete"],
        "fresh_failed": manifest["summary"]["fresh_failed"],
        "next_stage": "resume_failed_fresh_captures_before_database_build",
        "database_created": False,
        "database_connected": False,
    }
    write_json(OUT / "checkpoints" / "dynamic_discovery_capture_20260730.json", checkpoint)
    print(json.dumps(checkpoint, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
