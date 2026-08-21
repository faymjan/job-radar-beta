#!/usr/bin/env python3
"""Focused regression checks for the company public quality fail-closed guard."""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))

import public_contracts  # noqa: E402
import company_public_quality  # noqa: E402
import store  # noqa: E402


INTERNAL_VALUES = (
    "company_key", "employer_entity_id", "canonical_employer_id",
    "source_record_id", "opening_id", "opt_123", "org_123", "co_123",
    "opt_xxx", "source_123", "opening_123",
)


def main():
    now = "2026-08-21T00:00:00+00:00"
    pending_governance = company_public_quality.assess_entity({
        "employer_id": "co_pending_governance", "canonical_name": "合法公开公司",
        "employer_status": "ACTIVE", "public_quality_evidence": "{}",
        "industry": "", "enterprise_nature": "",
        "enterprise_nature_status": "PENDING_REVIEW",
    }, supported_names=("合法公开公司",))
    assert pending_governance["public_display_ready"] is True
    assert pending_governance["status"] == "LOCATION_PENDING"
    assert pending_governance["location_ready"] is False

    for unsafe_name in ("optABC123", "12345678-1234-1234-1234-123456789abc"):
        unsafe = company_public_quality.assess_entity({
            "employer_id": "co_unsafe", "canonical_name": unsafe_name,
            "employer_status": "ACTIVE", "public_quality_evidence": "{}",
        }, supported_names=(unsafe_name,))
        assert unsafe["public_display_ready"] is False, unsafe

    ambiguous = company_public_quality.assess_entity({
        "employer_id": "co_ambiguous", "canonical_name": "主体待核验公司",
        "employer_status": "ACTIVE", "public_quality_evidence": "{}",
    }, supported_names=("主体待核验公司",), normalized_conflict=True)
    assert ambiguous["public_display_ready"] is False

    unresolved = company_public_quality.assess_entity({
        "employer_id": "co_unresolved", "canonical_name": "未解析主体公司",
        "employer_status": "ACTIVE", "mapping_status": "UNRESOLVED",
        "public_quality_evidence": "{}",
    }, supported_names=("未解析主体公司",))
    assert unresolved["public_display_ready"] is False

    for value in INTERNAL_VALUES:
        assert public_contracts.is_internal_identifier_like(value), value
        result = public_contracts.validate_public_subject_name(value, {}, "company")
        assert not result["is_public_safe"], (value, result)
        _, reasons, ready = company_public_quality.natural_display_name(
            value, supported_names=(value,))
        assert not ready and "NAME_INTERNAL_ID" in reasons, (value, reasons)

    for value in ("OPPO", "3M", "IBM", "Recruitment", "AppLovin", "CompanyX",
                  "Optiver", "Optiver Shanghai CareerKickstarter", "OPT奥普特"):
        assert not public_contracts.is_internal_identifier_like(value), value
        assert public_contracts.validate_public_subject_name(
            value, {}, "company")["is_public_safe"], value

    predicates = " AND ".join(store._public_company_predicates("e", jobs_alias="jobs"))
    for fragment in (
        "company_key", "employer_entity_id", "source_record_id", "opening_id",
        "'opt_'", "'org_'", "'source_'", "'opening_'", "SUBSTR(",
    ):
        assert fragment in predicates, fragment

    print("company public quality P0: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
