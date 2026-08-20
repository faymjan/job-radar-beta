#!/usr/bin/env python3
"""Public subject fields never expose source/provider identifiers."""

import os
import shutil
import sys
import tempfile


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")


def main():
    data_dir = tempfile.mkdtemp(prefix="jobradar-public-subject-")
    os.environ.update({
        "DATABASE_BACKEND": "sqlite",
        "DATABASE_URL": "",
        "JOBRADAR_DATA_DIR": data_dir,
        "SESSION_SECRET": "public-subject-session-secret",
        "SIGN_SECRET": "public-subject-sign-secret",
        "CSRF_SECRET": "public-subject-csrf-secret",
        "SYNC_SECRET": "public-subject-sync-secret",
        "SECURE_COOKIE": "0",
        "ENABLE_HYBRID_JOB_READ": "1",
    })
    sys.path.insert(0, APP)
    import public_contracts
    import server
    import store

    try:
        store.init_db()
        values = (
            "optDJ2ojo5", "optS3C1FDp optU8OXTQL", "co_1aa3fe2ab7514e388f",
            "org_8effbe1f73bde8e9ab9b", "job_internal_1234", "op_opening1234",
            "cj_canonical1234", "srcjob_record1234", "record_internal1234",
            "opt_123", "org_123", "co_123", "company_key", "employer_entity_id",
            "canonical_employer_id", "source_record_id", "opening_id", "hash",
            "550e8400-e29b-41d4-a716-446655440000",
            "$550e8400-e29b-41d4-a716-446655440000",
            "4c2f1793e8a94ed39efc4a0d", "recvkSwKdxNhDQ", "tblA1B2C3D4E5",
            "4399", "https://internal.example/wiki/record",
        )
        for value in values:
            result = public_contracts.validate_public_subject_name(
                value, {"canonical_employer_id": "co_real"}, "source")
            assert result["is_public_safe"] is False, (value, result)
            assert value == result["raw_value"]

        random_key = "x7Qp9Lm2Nz4"
        random_result = public_contracts.validate_public_subject_name(
            random_key, {"source_id": random_key}, "source")
        assert random_result["is_public_safe"] is False
        assert random_result["rejection_reason"] == "SUBJECT_PROVENANCE_IDENTIFIER"

        legal_values = (
            "OPPO", "3M", "IBM", "AMD", "SAP", "SHEIN", "58同城", "B站",
            "A.O.史密斯", "Recruitment", "AppLovin",
        )
        for value in legal_values:
            result = public_contracts.validate_public_subject_name(
                value, {}, "company")
            assert result["is_public_safe"] is True, (value, result)
            assert result["display_value"] == value

        mapped = public_contracts.validate_public_subject_name(
            "optDJ2ojo5", {}, "source", mapped_label="可靠来源名称")
        assert mapped["is_public_safe"] is True
        assert mapped["display_value"] == "可靠来源名称"

        raw = {
            "job_id": "job-opt-fixture",
            "company": "optDJ2ojo5",
            "position": "产品经理",
            "canonical_employer_id": "co_opt-fixture",
            "canonical_employer_name": "optDJ2ojo5",
            "job_display_subject": "optDJ2ojo5",
            "source_display_subject": "optDJ2ojo5",
            "recruiting_organization_name": "org_8effbe1f73bde8e9ab9b",
            "enterprise_nature": "民营企业",
            "enterprise_nature_status": "PENDING_REVIEW",
            "raw_source_name": "optDJ2ojo5",
        }
        public = server._job_public(raw)
        assert public["canonical_employer_name"] == "规范主体待确认"
        assert public["job_display_subject"] == "岗位展示主体待确认"
        assert public["source_display_subject"] == "来源主体待确认"
        assert public["recruiting_organization_name"] == "招聘组织待确认"
        assert public["enterprise_nature"] is None
        assert raw["raw_source_name"] == "optDJ2ojo5"

        company_raw = {
            "company_key": "co_1aa3fe2ab7514e388f",
            "canonical_employer_id": "co_1aa3fe2ab7514e388f",
            "company": "optDJ2ojo5",
            "company_name": "optDJ2ojo5",
            "canonical_employer_name": "optDJ2ojo5",
            "summary_text": "optDJ2ojo5 当前有 129 条公开招聘信息。",
            "public_job_count": 129,
            "enterprise_nature_status": "PENDING_REVIEW",
        }
        company_public = server._company_public(company_raw)
        assert company_public["company"] == "公司名称待确认"
        assert company_public["company_name"] == "公司名称待确认"
        assert company_public["canonical_employer_name"] == "规范主体待确认"
        assert company_public["job_display_subject"] == "岗位展示主体待确认"
        assert company_public["source_display_subject"] == "来源主体待确认"
        assert company_public["summary_text"] == "公司主体名称待核验，公开招聘信息仍可查看。"
        assert company_public["canonical_employer_id"].startswith("company-public-")
        assert company_raw["canonical_employer_id"] not in str(company_public)
        assert company_public["public_job_count"] == 129

        organization = public_contracts.sanitize_public_subject_option({
            "value": "org_8effbe1f73bde8e9ab9b",
            "label": "org_8effbe1f73bde8e9ab9b",
            "canonical_employer_id": "co_1aa3fe2ab7514e388f",
            "canonical_employer_name": "optDJ2ojo5",
        })
        assert organization["value"].startswith("organization-public-")
        assert organization["label"] == "招聘组织待确认"
        assert organization["canonical_employer_id"].startswith("company-public-")
        assert organization["canonical_employer_name"] == "规范主体待确认"

        first = public_contracts.publicize_record_identifiers(
            public_contracts.sanitize_public_subject_fields({
            "job_id": "job-first", "canonical_employer_id": "co-first",
            "company": "optDJ2ojo5", "canonical_employer_name": "optDJ2ojo5",
        }))
        second = public_contracts.publicize_record_identifiers(
            public_contracts.sanitize_public_subject_fields({
            "job_id": "job-second", "canonical_employer_id": "co-second",
            "company": "optS3C1FDp", "canonical_employer_name": "optS3C1FDp",
        }))
        assert first["canonical_employer_name"] == second["canonical_employer_name"]
        assert first["job_id"] != second["job_id"]
        assert first["canonical_employer_id"] != second["canonical_employer_id"]

        resanitized = public_contracts.sanitize_public_subject_fields({
            "job_id": "job-pending-fixture",
            "canonical_employer_id": "co-pending-fixture",
            "company": "公司名称待确认",
            "canonical_employer_name": "规范主体待确认",
            "job_display_subject": "来源主体待确认",
            "source_display_subject": "来源主体待确认",
        })
        assert resanitized["canonical_employer_name"] == "规范主体待确认"
        assert resanitized["job_display_subject"] == "岗位展示主体待确认"
        assert resanitized["source_display_subject"] == "来源主体待确认"
        assert public_contracts.validate_public_subject_name(
            "岗位展示主体待确认", {}, "job_display")["is_public_safe"]
        assert not public_contracts.validate_public_subject_name(
            "来源主体待确认", {}, "job_display")["is_public_safe"]

        safe = server._job_public({
            "job_id": "job-safe-fixture", "company": "可靠公司", "position": "产品经理",
            "canonical_employer_id": "co-safe", "canonical_employer_name": "可靠公司",
            "job_display_subject": "可靠公司招聘中心", "source_display_subject": "可靠来源",
            "recruiting_organization_name": "可靠公司招聘中心",
            "enterprise_nature": "民营企业", "enterprise_nature_status": "MANUAL_CONFIRMED",
        })
        assert safe["canonical_employer_name"] == "可靠公司"
        assert safe["job_display_subject"] == "可靠公司招聘中心"
        assert safe["source_display_subject"] == "可靠来源"
        assert safe["enterprise_nature"] == "民营企业"
        assert safe["job_id"].startswith("job-public-")
        assert safe["canonical_employer_id"].startswith("company-public-")
        assert store.resolve_public_reference("job", safe["job_id"]) == "job-safe-fixture"
        assert store.resolve_public_reference(
            "company", safe["canonical_employer_id"]) == "co-safe"
        metrics = public_contracts.public_references.public_reference_metrics()
        assert metrics["cache_hit"] >= 2
        assert metrics["resolve_duration_ms"] >= 0
        absent_organization = server._job_public({
            "job_id": "job-no-organization", "company": "可靠公司",
            "position": "产品经理", "canonical_employer_id": "co-safe",
            "canonical_employer_name": "可靠公司",
            "enterprise_nature_status": "PENDING_REVIEW",
        })
        assert absent_organization.get("recruiting_organization_name") is None
        print("public subject quality: PASS")
        return 0
    finally:
        shutil.rmtree(data_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
