"""Read-only regression coverage for the confirmed mapping dry-run."""

from __future__ import annotations

import hashlib
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import company_confirmed_mapping as confirmed


class ConfirmedMappingTests(unittest.TestCase):
    def fixture(self):
        special_names = list(confirmed.SPECIAL_MAPPING_EXPECTATIONS)
        names = special_names + [f"测试组织{i:02d}" for i in range(1, 43 - len(special_names))]
        rows = []
        questions = []
        hierarchy_records = []
        dry_results = []
        review_number = 1

        for index, name in enumerate(names, 1):
            expected = confirmed.SPECIAL_MAPPING_EXPECTATIONS.get(name, {})
            canonical = expected.get("canonical_company_name", f"规范主体{index:02d}")
            nature = expected.get("enterprise_nature", "央企")
            recruiting = expected.get("recruiting_organization_contains", "")
            if name == "中铁上海院":
                recruiting = "中铁上海设计院集团有限公司"
            if name.startswith("测试组织"):
                recruiting = f"招聘组织{index:02d}"
            if name in {"测试组织01", "测试组织02"}:
                canonical = "共享规范主体"
                nature = "民营企业"
            group = name if expected.get("forbidden_parent") else canonical
            guidance = ""
            if expected.get("job_display_subject"):
                guidance = f"岗位库显示“{expected['job_display_subject']}”。"

            review_ids = [f"CMV-20260803-{review_number:03d}"]
            review_number += 1
            if index == 1:
                review_ids.append(f"CMV-20260803-{review_number:03d}")
                review_number += 1
            rows.append({
                "original_name": name,
                "canonical_company_name": canonical,
                "group_or_legal_entity": group,
                "recruiting_organization": recruiting,
                "organization_type": "测试确认类型",
                "enterprise_nature": nature,
                "confidence": "0.99",
                "review_status": "CONFIRMED",
                "relationship_note": "人工确认关系。",
                "confirmation_source_url": "https://example.test/confirmed",
                "implementation_guidance": guidance,
                "confirmation_note": "已确认。",
                "review_ids_raw": "、".join(review_ids),
            })
            questions.append({
                "question_id": f"ORG-{index:03d}",
                "job_display_name": name,
                "review_ids": review_ids,
            })

            for review_id in review_ids:
                candidate_id = f"candidate-{review_id}"
                polluted_id = f"polluted-{((review_number - 2) % 23) + 1:02d}"
                assignment = {
                    "source_id": "fixture-source",
                    "source_row_number": str(review_number),
                    "raw_record_id": f"raw-{review_id}",
                    "source_record_id": f"raw-{review_id}",
                    "fusion_canonical_job_id": "",
                    "canonical_job_id": f"job-{review_id}",
                    "root_job_id": f"root-{review_id}",
                    "candidate_id": candidate_id,
                    "job_title": f"岗位-{review_id}",
                }
                dry_results.append({
                    "review_id": review_id,
                    "current_employer_entity_ids": [polluted_id],
                    "verification_url": f"https://example.test/{review_id}",
                    "user_note_raw": f"原始备注 {review_id}",
                    "company_candidates": [],
                    "job_assignment_candidates": [assignment],
                })
                hierarchy_records.append({
                    "review_id": review_id,
                    "job_display_name": name,
                    "candidate_id": candidate_id,
                })

        # Ensure the frozen scope contains exactly 23 polluted entities.
        for index, result in enumerate(dry_results[:23], 1):
            result["current_employer_entity_ids"] = [f"polluted-{index:02d}"]

        policy_rows = [
            ["", "", "", "组织候选", "42"],
            ["", "", "", "CONFIRMED", "42"],
            ["", "", "", "空企业性质", "0"],
            ["", "", "", "空推荐规范主体", "0"],
            ["", "", "", "数据库写入", "0"],
        ]
        prior_dry = {
            "databaseModifiedCount": 0,
            "results": dry_results,
        }
        prior_hierarchy = {
            "databaseModifiedCount": 0,
            "summary": {"confirmation_question_count": 42},
            "questions": questions,
            "records": hierarchy_records,
        }
        provenance = {
            "confirmed_mapping_input": {"sha256": "confirmed-hash", "path": "/fixture/confirmed.xlsx"},
            "original_manual_input": {"sha256": "original-hash", "path": "/fixture/original.xlsx"},
            "prior_manual_verification_dry_run": {"sha256": "dry-hash"},
            "prior_organization_hierarchy_review": {"sha256": "hierarchy-hash"},
        }
        return rows, policy_rows, prior_dry, prior_hierarchy, provenance

    def build(self):
        return confirmed.build_confirmed_mapping_dry_run(*self.fixture())

    def test_42_rows_strict_lineage_and_multiple_review_ids(self):
        report = self.build()
        self.assertEqual(report["summary"]["input_row_count"], 42)
        self.assertEqual(report["summary"]["confirmed_count"], 42)
        self.assertEqual(report["summary"]["lineage_matched_row_count"], 42)
        self.assertEqual(report["summary"]["matched_unique_review_id_count"], 43)
        self.assertEqual(report["summary"]["job_remapping_record_count"], 43)
        self.assertEqual(report["databaseModifiedCount"], 0)
        self.assertFalse(report["migrationExecuted"])

    def test_review_id_must_exactly_match_prior_question(self):
        fixture = list(self.fixture())
        fixture[0] = deepcopy(fixture[0])
        fixture[0][0]["review_ids_raw"] = "CMV-20260803-999"
        with self.assertRaises(confirmed.ConfirmedMappingValidationError) as raised:
            confirmed.build_confirmed_mapping_dry_run(*fixture)
        codes = {item["code"] for item in raised.exception.blockers}
        self.assertIn("REVIEW_ID_SET_MISMATCH", codes)
        self.assertIn("REVIEW_ID_LINEAGE_MISSING", codes)

    def test_canonical_company_and_job_display_subject_remain_separate(self):
        report = self.build()
        mapping = {item["original_name"]: item for item in report["confirmedMappings"]}
        self.assertEqual(mapping["科华集团"]["canonical_company_name"], "科华数据")
        self.assertEqual(mapping["科华集团"]["job_display_subject"], "科华集团")
        self.assertEqual(mapping["湖南娱乐频道"]["canonical_company_name"], "湖南广播电视台")
        self.assertEqual(mapping["湖南娱乐频道"]["job_display_subject"], "湖南娱乐频道")

    def test_same_canonical_company_keeps_multiple_recruiting_organizations(self):
        report = self.build()
        shared = [
            item for item in report["confirmedMappings"]
            if item["canonical_company_name"] == "共享规范主体"
        ]
        self.assertEqual(len(shared), 2)
        self.assertEqual(len({item["recruiting_organization"] for item in shared}), 2)

    def test_enterprise_nature_uses_twelve_category_enum(self):
        self.assertEqual(len(confirmed.CONFIRMED_ENTERPRISE_NATURES), 12)
        fixture = list(self.fixture())
        fixture[0] = deepcopy(fixture[0])
        fixture[0][0]["enterprise_nature"] = "由名称推断的类别"
        with self.assertRaises(confirmed.ConfirmedMappingValidationError) as raised:
            confirmed.build_confirmed_mapping_dry_run(*fixture)
        self.assertIn("INVALID_ENTERPRISE_NATURE", {item["code"] for item in raised.exception.blockers})

    def test_report_generation_does_not_touch_database_or_emit_migration(self):
        report = self.build()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sentinel = root / "jobradar_local.sentinel"
            sentinel.write_bytes(b"database-state-unchanged")
            before = hashlib.sha256(sentinel.read_bytes()).hexdigest()
            paths = confirmed.write_confirmed_mapping_outputs(report, root / "reports")
            after = hashlib.sha256(sentinel.read_bytes()).hexdigest()
        self.assertEqual(before, after)
        self.assertEqual(len(paths), 12)
        self.assertFalse(any(path.suffix == ".sql" for path in paths.values()))
        self.assertTrue(all(path.name != "migration.sql" for path in paths.values()))


if __name__ == "__main__":
    unittest.main()
