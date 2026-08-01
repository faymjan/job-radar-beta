#!/usr/bin/env python3
"""Unit coverage for duplicate-key and location normalization policy."""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))


def main():
    import job_duplicate_audit as audit
    import public_contracts

    assert public_contracts.normalize_location_alias("北京市") == "北京"
    assert public_contracts.normalize_location_alias("全国各地") == "全国"
    assert public_contracts.normalize_regions("北京、北京 上海 杭州") == ["上海", "北京", "杭州"]
    assert public_contracts.sanitize_public_text("optbpPXqyG optzjDOEkv") == ""
    assert public_contracts.sanitize_public_text("上海、optbpPXqyG、北京") == "上海、北京"
    assert public_contracts.sanitize_public_text("optimization") == "optimization"
    assert public_contracts.normalize_regions(
        "上海 optbpPXqyG、北京 optzjDOEkv") == ["上海", "北京"]
    rows = [
        {"job_id": "a", "company_id": "co_1", "normalized_job_title": "算法工程师",
         "normalized_location": "北京", "normalized_recruitment_type": "atomic",
         "normalized_graduation_cohort": "2027", "apply_url_key": "https://x.test/1"},
        {"job_id": "b", "company_id": "co_1", "normalized_job_title": "算法工程师",
         "normalized_location": "北京", "normalized_recruitment_type": "atomic",
         "normalized_graduation_cohort": "2027", "apply_url_key": "https://x.test/1"},
        {"job_id": "c", "company_id": "co_2", "normalized_job_title": "算法工程师",
         "normalized_location": "北京", "normalized_recruitment_type": "atomic",
         "normalized_graduation_cohort": "2027", "apply_url_key": "https://x.test/1"},
    ]
    groups = audit._groups(rows, ("company_id", "normalized_job_title", "normalized_location",
                                  "normalized_recruitment_type", "normalized_graduation_cohort",
                                  "apply_url_key"))
    assert len(groups) == 1 and len(next(iter(groups.values()))) == 2
    print("job duplicate audit: PASS")


if __name__ == "__main__":
    raise SystemExit(main())
