"""Read-only tests for GPT-confirmed ownership normalization."""

from __future__ import annotations

import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import ownership_normalization as ownership


def mapping(raw_value, action, nature):
    return {
        "raw_ownership_type": raw_value,
        "gpt_mapping_action": action,
        "gpt_confirmed_enterprise_nature": nature,
    }


class OwnershipWorkbookTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        value = os.environ.get("OWNERSHIP_REVIEW_WORKBOOK", "")
        cls.workbook = Path(value).expanduser().resolve() if value else None

    def require_workbook(self):
        if not self.workbook:
            self.skipTest("OWNERSHIP_REVIEW_WORKBOOK is not set")
        return self.workbook

    def test_real_workbook_reads_all_41_rows_and_expected_actions(self):
        validation, rows, sheets = ownership.validate_confirmed_workbook(
            self.require_workbook()
        )
        self.assertEqual(len(rows), 41)
        self.assertEqual(validation["nonempty_raw_value_count"], 40)
        self.assertEqual(validation["empty_raw_value_bucket_count"], 1)
        self.assertEqual(
            validation["mapping_action_counts"], ownership.EXPECTED_ACTION_COUNTS
        )
        self.assertEqual(tuple(name for name in ownership.REQUIRED_SHEETS if name in sheets), ownership.REQUIRED_SHEETS)
        self.assertEqual(validation["invalid_canonical_enum_count"], 0)
        self.assertEqual(validation["empty_confirmed_nature_count"], 0)

    def test_current_enum_is_exactly_twelve_and_excludes_old_values(self):
        self.assertEqual(len(ownership.CANONICAL_ENTERPRISE_NATURES), 12)
        for old_value in ("国有企业", "中外合资企业", "合资企业", "股份制企业"):
            self.assertNotIn(old_value, ownership.CANONICAL_ENTERPRISE_NATURES)


class OwnershipResolutionTests(unittest.TestCase):
    def setUp(self):
        self.mappings = {
            "民营企业": mapping("民营企业", "SAFE_BATCH_MAP", "民营企业"),
            "民企": mapping("民企", "SAFE_BATCH_MAP", "民营企业"),
            "事业单位": mapping("事业单位", "SAFE_BATCH_MAP", "事业单位"),
            "国企": mapping("国企", "CONDITIONAL_BATCH_MAP", "其他国有企业"),
            "银行": mapping("银行", "COMPANY_LEVEL_REVIEW", "待确认"),
            "股份制企业": mapping("股份制企业", "COMPANY_LEVEL_REVIEW", "待确认"),
            "1人": mapping("1人", "DO_NOT_USE", "待确认"),
            "": mapping("", "DO_NOT_USE", "待确认"),
        }

    def entity(self, raw_value="民营企业", name="测试公司"):
        return {
            "employer_id": "co_test",
            "canonical_name": name,
            "ownership_type": raw_value,
            "parent_employer_id": "",
        }

    def history(self, *values):
        return [
            {"raw_value": value, "source_field": "employer_entities.ownership_type"}
            for value in values
        ]

    def test_safe_batch_map_is_proposed_without_conflict(self):
        result = ownership.resolve_entity_evidence(
            self.entity(), self.mappings, self.history("民营企业", "民企")
        )
        self.assertEqual(result["resolution_status"], "SAFE_BATCH_PROPOSED")
        self.assertEqual(result["final_proposed_enterprise_nature"], "民营企业")
        self.assertTrue(result["write_allowed"])

    def test_conditional_mapping_blocks_mutually_exclusive_entity_evidence(self):
        result = ownership.resolve_entity_evidence(
            self.entity("国企"), self.mappings, self.history("国企", "民企")
        )
        self.assertEqual(result["resolution_status"], "BLOCKED_CONFLICT")
        self.assertEqual(result["final_proposed_enterprise_nature"], "待确认")
        self.assertFalse(result["write_allowed"])

    def test_company_level_review_never_batch_writes(self):
        result = ownership.resolve_entity_evidence(
            self.entity("银行"), self.mappings, self.history("银行")
        )
        self.assertEqual(result["resolution_status"], "NEEDS_COMPANY_LEVEL_REVIEW")
        self.assertFalse(result["write_allowed"])

    def test_do_not_use_never_becomes_ownership_evidence(self):
        result = ownership.resolve_entity_evidence(
            self.entity("1人"), self.mappings, self.history("1人")
        )
        self.assertEqual(result["resolution_status"], "INVALID_SOURCE_VALUE_ONLY")
        self.assertEqual(result["final_proposed_enterprise_nature"], "待确认")
        self.assertFalse(result["write_allowed"])

    def test_manual_confirmation_overrides_and_records_historical_conflict(self):
        result = ownership.resolve_entity_evidence(
            self.entity("民营企业", "海康威视"),
            self.mappings,
            self.history("民营企业"),
            manual_evidence=[{
                "enterprise_nature": "央企",
                "review_ids": ["CMV-20260803-165"],
            }],
        )
        self.assertEqual(result["resolution_status"], "MANUAL_CONFIRMED")
        self.assertEqual(result["final_proposed_enterprise_nature"], "央企")
        self.assertEqual(result["conflict_status"], "HIGH_PRIORITY_OVERRIDE")
        self.assertTrue(result["write_allowed"])

    def test_recruiting_organization_inherits_without_direct_write(self):
        result = ownership.resolve_entity_evidence(
            self.entity("", "交通银行四川省分行"),
            self.mappings,
            self.history(""),
            inherited_manual_evidence=[{
                "enterprise_nature": "其他国有企业",
                "canonical_company_name": "交通银行",
            }],
        )
        self.assertEqual(result["resolution_status"], "MANUAL_CONFIRMED")
        self.assertEqual(result["final_proposed_enterprise_nature"], "其他国有企业")
        self.assertFalse(result["write_allowed"])
        self.assertIn("RECRUITING_ORG_INHERITS_CANONICAL_SUBJECT", result["reason_codes"])

    def test_recruiting_org_name_requires_canonical_subject_review(self):
        result = ownership.resolve_entity_evidence(
            self.entity("事业单位", "示例研究院"),
            self.mappings,
            self.history("事业单位"),
        )
        self.assertEqual(result["resolution_status"], "NEEDS_COMPANY_LEVEL_REVIEW")
        self.assertFalse(result["write_allowed"])

    def test_empty_and_headcount_values_remain_pollution(self):
        empty = ownership.resolve_entity_evidence(
            self.entity(""), self.mappings, self.history("")
        )
        headcount = ownership.resolve_entity_evidence(
            self.entity("1人"), self.mappings, self.history("1人")
        )
        self.assertEqual(empty["resolution_status"], "INVALID_SOURCE_VALUE_ONLY")
        self.assertEqual(headcount["resolution_status"], "INVALID_SOURCE_VALUE_ONLY")

    def test_invalid_primary_with_secondary_mapping_requires_company_confirmation(self):
        result = ownership.resolve_entity_evidence(
            self.entity(""), self.mappings, self.history("", "国企")
        )
        self.assertEqual(result["resolution_status"], "NEEDS_COMPANY_LEVEL_REVIEW")
        self.assertEqual(result["final_proposed_enterprise_nature"], "待确认")
        self.assertFalse(result["write_allowed"])
        self.assertIn(
            "VALID_SECONDARY_EVIDENCE_REQUIRES_COMPANY_CONFIRMATION",
            result["reason_codes"],
        )

    def test_report_resolution_has_no_database_or_file_write_api(self):
        with tempfile.TemporaryDirectory() as directory:
            sentinel = Path(directory) / "database.sentinel"
            sentinel.write_bytes(b"unchanged")
            before = hashlib.sha256(sentinel.read_bytes()).hexdigest()
            ownership.resolve_entity_evidence(
                self.entity(), self.mappings, self.history("民营企业")
            )
            after = hashlib.sha256(sentinel.read_bytes()).hexdigest()
        self.assertEqual(before, after)
        self.assertFalse(hasattr(ownership, "connect"))
        self.assertFalse(hasattr(ownership, "apply_migration"))

    def test_south_finance_scope_does_not_expand_by_name(self):
        in_scope = [
            {
                "review_id": review_id,
                "original_name": original_name,
                "proposed_canonical_company_name": "南方财经",
                "proposed_entity_id": ownership.SOUTH_FINANCE_ENTITY_ID,
                "recruiting_organization": recruiting_org,
                "job_display_subject": recruiting_org,
            }
            for review_id, (original_name, recruiting_org)
            in ownership.SOUTH_FINANCE_SCOPE.items()
        ]
        out_of_batch = [{
            "name": f"21世纪批外记录{i}",
            "scope_status": "OUT_OF_CONFIRMED_LINEAGE_NO_WRITE",
            "proposed_action": "BLOCKED_FROM_BATCH_UPDATE",
        } for i in range(7)]
        self.assertTrue(ownership.south_finance_scope_is_exact(in_scope, out_of_batch))
        expanded = in_scope + [{
            "review_id": "CMV-20260803-999",
            "original_name": "21世纪批外记录",
            "proposed_canonical_company_name": "南方财经",
            "proposed_entity_id": ownership.SOUTH_FINANCE_ENTITY_ID,
            "recruiting_organization": "21世纪批外记录",
            "job_display_subject": "21世纪批外记录",
        }]
        self.assertFalse(ownership.south_finance_scope_is_exact(expanded, out_of_batch))


if __name__ == "__main__":
    unittest.main()
