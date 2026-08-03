"""Focused DB-free checks for secure Fresh normalization adapters."""

import importlib.util
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "scripts/phase1/normalize_fresh_snapshots.py"
SPEC = importlib.util.spec_from_file_location("fresh_normalization", MODULE_PATH)
NORMALIZE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(NORMALIZE)


def test_wps_fixed_columns_are_conservative():
    envelope, physical_rows = NORMALIZE.fixed_wps_task_envelope({
        "sheet_name": "任务表",
        "physical_rows": 2,
        "records": [{
            "source_record_key": "doc:sheet:r2",
            "original_row": 2,
            "cells": [
                {"column": 1, "value": "示例公司"},
                {"column": 5, "value": "数据分析师"},
                {"column": 6, "value": "北京/硕士/详情见官网"},
            ],
        }],
    }, "ck8dh6XKHmg9", "task-sheet")
    assert physical_rows == 2
    record = envelope["sheets"][0]["records"][0]
    assert record["record_id"] == "doc:sheet:r2"
    assert record["row_number"] == 2
    assert record["fields"] == {
        "公司名称": {"value": "示例公司"},
        "岗位": {"value": "数据分析师"},
        "原始补充信息": {"value": "北京/硕士/详情见官网"},
    }
    assert not ({"地点", "学历", "招聘状态", "网申地址"} & record["fields"].keys())


def test_feishu_links_and_raw_row_lineage_are_preserved():
    record = {
        "source_record_key": "doc:table:record-7",
        "original_row": 7,
        "fields": {
            "企业名称": {"value": "示例公司"},
            "岗位": {"value": "平台工程师"},
            "网申地址": {"value": "立即投递"},
        },
        "links": [{
            "link_text": "立即投递",
            "link_url": "https://careers.example.test/jobs/7",
            "link_kind": "ats",
            "original_row": 7,
            "original_column": 3,
        }],
    }
    fields = NORMALIZE.feishu_record_fields(record)
    assert fields["网申地址"]["link"] == "https://careers.example.test/jobs/7"
    lineage = NORMALIZE.snapshot_lineage({
        "business_tables": [{"records": [record]}],
    }, "doc", "table")
    assert lineage["record_keys_by_row"]["7"] == "doc:table:record-7"
    assert lineage["links_by_record"]["doc:table:record-7"][0]["link_kind"] == "ats"
    job = NORMALIZE.classify_job({
        "job_id": "job-7",
        "company": "示例公司",
        "position": "平台工程师",
        "_source_row_coordinate": 7,
    }, "doc", "table", {
        "snapshot_path": "reports/overnight/sample.json",
        "payload_hash": "a" * 64,
        "captured_at": "2026-07-31T00:00:00Z",
    }, 1, lineage)
    evidence = job["source_evidence"]
    assert evidence["source_record_key"] == "doc:table:record-7"
    assert evidence["original_row"] == 7
    assert evidence["lineage_complete"] is True
    assert evidence["links"][0]["link_url"] == "https://careers.example.test/jobs/7"


def test_feishu_field_name_overrides_wrong_company_semantic():
    fields = NORMALIZE.feishu_record_fields({
        "fields": {
            "company": {"field_name": "单位性质", "value": "央企（中央企业）"},
            "company_2": {"field_name": "用人单位名称", "value": "中央单位服务中心"},
            "position": {"field_name": "招聘岗位", "value": "数据工程师"},
        },
    })
    assert fields["company_nature"]["value"] == "央企（中央企业）"
    assert fields["company"]["value"] == "中央单位服务中心"
    jobs = NORMALIZE.collectors.parse_feishu_records(
        {"records": [{"record_id": "record-8", "fields": fields}]}, "fs27_early")
    assert len(jobs) == 1
    assert jobs[0]["company"] == "中央单位服务中心"
    assert jobs[0]["company_nature"] == "央企（中央企业）"
    assert "company_name_status" not in jobs[0]


def test_category_company_is_hidden_but_job_and_source_identity_are_kept():
    jobs = NORMALIZE.collectors.parse_feishu_records({"records": [{
        "record_id": "record-category",
        "sheet_id": "sheet-1",
        "row_number": 9,
        "fields": {
            "公司名称": "外商独资（上市公司）",
            "招聘岗位": "产品设计师",
            "工作地点": "上海",
        },
    }]}, "fs27_early")
    assert len(jobs) == 1
    job = jobs[0]
    assert job["company"] == ""
    assert job["company_nature"] == "外商独资（上市公司）"
    assert job["company_name_status"] == "NAME_PENDING"
    assert job["public_name_status"] == "INVALID_PUBLIC_NAME"
    assert job["public_name_reasons"] == ["INVALID_PUBLIC_NAME", "CATEGORY_LABEL_AS_NAME"]
    assert job["position"] == "产品设计师"
    assert job["source_job_key"] == "fs27_early:record-category"
    classified = NORMALIZE.classify_job(job, "doc", "sheet-1", {
        "snapshot_path": "reports/overnight/sample.json",
        "payload_hash": "b" * 64,
        "captured_at": "2026-07-31T00:00:00Z",
    }, 1, {
        "record_keys_by_row": {"9": "record-category"},
        "record_rows": {"record-category": 9},
        "links_by_record": {},
    })
    assert classified["source_evidence"]["source_record_key"] == "record-category"
    assert classified["source_evidence"]["lineage_complete"] is True


def test_missing_company_keeps_job_pending_without_public_placeholder():
    jobs = NORMALIZE.collectors.parse_feishu_records({"records": [{
        "record_id": "record-missing-name",
        "fields": {"招聘岗位": "研发工程师", "单位性质": "民企"},
    }]}, "fs27_early")
    assert len(jobs) == 1
    assert jobs[0]["company"] == ""
    assert jobs[0]["company_name_status"] == "NAME_PENDING"
    assert jobs[0]["public_name_status"] == "INVALID_PUBLIC_NAME"
    assert jobs[0]["public_name_reasons"] == [
        "INVALID_PUBLIC_NAME", "CATEGORY_LABEL_AS_NAME"]
    assert jobs[0]["company_nature"] == "民企"


def test_company_lead_envelope_keeps_identity_text_and_url_target():
    envelope = NORMALIZE.company_lead_envelope({"sheets": [{
        "rows": [
            ["企业名称", "网申地址"],
            [
                {"value": "示例公司", "link": "https://example.test"},
                {"value": "点击投递", "link": "https://careers.example.test/jobs"},
            ],
        ],
    }]})
    row = envelope["sheets"][0]["rows"][1]
    assert row[0] == "示例公司"
    assert row[1] == {
        "value": "点击投递",
        "link": "https://careers.example.test/jobs",
    }


def test_same_normalized_payload_has_stable_hash():
    payload = {
        "source_document_key": "doc",
        "source_sheet_key": "sheet",
        "records": [{"source_record_key": "doc:sheet:r2", "original_row": 2}],
        "credential_data_persisted": False,
    }
    with tempfile.TemporaryDirectory(prefix="jobradar-normalize-") as directory:
        first = NORMALIZE.write(Path(directory) / "first.json", payload)
        second = NORMALIZE.write(Path(directory) / "second.json", payload)
    assert first == second


if __name__ == "__main__":
    test_wps_fixed_columns_are_conservative()
    test_feishu_links_and_raw_row_lineage_are_preserved()
    test_feishu_field_name_overrides_wrong_company_semantic()
    test_category_company_is_hidden_but_job_and_source_identity_are_kept()
    test_missing_company_keeps_job_pending_without_public_placeholder()
    test_company_lead_envelope_keeps_identity_text_and_url_target()
    test_same_normalized_payload_has_stable_hash()
    print("[OK] secure Fresh normalization adapters")
