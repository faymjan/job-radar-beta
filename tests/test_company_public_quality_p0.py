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
