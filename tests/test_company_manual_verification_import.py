"""Regression coverage for the manual company verification dry-run chain."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import sqlite3
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import company_manual_verification as manual


def row(review_id="R-1", note="", **overrides):
    payload = {
        "review_id": review_id,
        "current_error_name": "民营企业",
        "employer_entity_id": "polluted-1",
        "source_id": "fs27_early",
        "source_row_numbers": '["12"]',
        "raw_record_ids": '["raw-12"]',
        "job_titles": '["岗位甲"]',
        "verification_url": f"https://example.test/{review_id}",
        "user_verification_note": note,
    }
    payload.update(overrides)
    return payload


class FakeResolver(manual.CatalogResolver):
    def resolve_lineage(self, source_id, source_rows, raw_ids):
        return [
            {
                "raw_record_id": raw_id,
                "source_id": source_id,
                "row_number": source_rows[index] if index < len(source_rows) else "",
                "canonical_job_id": f"job-{index + 1}",
                "root_job_id": f"root-{index + 1}",
            }
            for index, raw_id in enumerate(raw_ids)
        ]


class CompanyManualVerificationTests(unittest.TestCase):
    def setUp(self):
        self.resolver = FakeResolver([
            {
                "employer_id": "existing-xx",
                "canonical_name": "上海XX科技有限公司",
                "aliases": ["XX科技"],
            }
        ])

    def structured(self, note, **overrides):
        return manual.structure_row(row(note=note, **overrides), resolver=self.resolver)

    def test_single_company_note(self):
        result = self.structured("正文显示公司为“上海XX科技有限公司”。文章只涉及这一家公司。")
        self.assertEqual(result["review_status"], "STRUCTURED_SINGLE_COMPANY")
        self.assertEqual(result["confirmed_company_name"], "上海XX科技有限公司")
        self.assertEqual(len(result["company_candidates"]), 1)
        self.assertEqual(result["job_assignment_candidates"][0]["confirmed_company_name"], "上海XX科技有限公司")

    def test_brand_and_legal_entity_remain_separate(self):
        result = self.structured(
            "正文显示公司为“上海XX科技有限公司”，品牌名“XX”，民营企业；依据是正文第一段。"
        )
        self.assertEqual(result["legal_entity_name"], "上海XX科技有限公司")
        self.assertEqual(result["brand_name"], "XX")
        self.assertNotEqual(result["brand_name"], result["legal_entity_name"])

    def test_explicit_enterprise_nature(self):
        result = self.structured("页面明确显示公司为“上海XX科技有限公司”，企业性质为民营企业。")
        self.assertEqual(result["enterprise_nature"], "民营企业")
        self.assertEqual(result["evidence_type"], "PAGE_TEXT")

    def test_specific_enterprise_nature_does_not_trigger_substring_conflict(self):
        result = self.structured("正文显示公司为“上海XX科技有限公司”，企业性质为中外合资企业。")
        self.assertEqual(result["enterprise_nature"], "中外合资企业")
        self.assertNotIn("CONFLICTING_ENTERPRISE_NATURE", result["conflict_flags"])

    def test_filled_workbook_note_format_is_structured_without_promoting_legal_name(self):
        result = self.structured(
            "公司名：南方基金；企业性质：民营企业；页面涉及几家公司：1；确认依据：页面文章标题。"
        )
        self.assertEqual(result["confirmed_company_name"], "南方基金")
        self.assertEqual(result["reported_company_name"], "南方基金")
        self.assertEqual(result["legal_entity_name"], "")
        self.assertEqual(result["enterprise_nature"], "民营企业")
        self.assertEqual(result["evidence_location"], "PAGE_TITLE")
        self.assertIn("LEGAL_ENTITY_NAME_NOT_CONFIRMED", result["conflict_flags"])
        self.assertFalse(result["write_eligible"])

    def test_research_institute_is_not_proposed_as_independent_employer(self):
        result = self.structured(
            "公司名：中国移动上海产业研究院；企业性质：其他国有企业；确认依据：页面标题。"
        )
        candidate = result["company_candidates"][0]
        self.assertEqual(candidate["organization_kind"], "RESEARCH_ORGANIZATION_CANDIDATE")
        self.assertEqual(candidate["job_display_name"], "中国移动上海产业研究院")
        self.assertEqual(candidate["suggested_employer_entity_id"], "")
        self.assertEqual(candidate["entity_resolution_action"], "MANUAL_REVIEW_REQUIRED")
        self.assertIn(
            "RESEARCH_ORGANIZATION_LEGAL_STATUS_CONFIRMATION_REQUIRED",
            candidate["conflict_flags"],
        )

    def test_blank_confirmation_basis_is_not_reported_as_page_evidence(self):
        result = self.structured(
            "公司名：海康威视；企业性质：民营企业；页面涉及几家公司：；确认依据：。"
        )
        candidate = result["company_candidates"][0]
        self.assertEqual(candidate["confirmation_basis"], "")
        self.assertEqual(candidate["evidence_type"], "USER_VERIFICATION_NOTE")
        self.assertEqual(candidate["evidence_location"], "USER_NOTE")
        self.assertEqual(candidate["confidence"], 0.68)

    def test_center_gets_only_a_low_confidence_parent_candidate(self):
        results = manual.structure_rows([
            row("R-PARENT", "公司名：中国移动；企业性质：央企；确认依据：页面标题。"),
            row(
                "R-UNIT",
                "公司名：中国移动智慧家庭运营中心；企业性质：央企；确认依据：页面标题。",
                raw_record_ids='["raw-unit"]',
            ),
        ], resolver=self.resolver)
        unit = results[1]
        candidate = unit["company_candidates"][0]
        self.assertEqual(candidate["organization_kind"], "RECRUITING_UNIT")
        self.assertEqual(candidate["suggested_parent_company_name"], "中国移动")
        self.assertEqual(candidate["parent_mapping_evidence_type"], "CROSS_REVIEW_NAME_PREFIX_CANDIDATE")
        self.assertEqual(candidate["parent_mapping_confidence"], 0.45)
        self.assertTrue(unit["organization_hierarchy_needs_confirmation"])
        self.assertFalse(unit["write_eligible"])

    def test_explicit_legal_subsidiary_remains_a_legal_entity_candidate(self):
        result = self.structured(
            "法律主体为“上海XX科技有限公司”；母公司：XX集团；企业性质：民营企业。"
        )
        candidate = result["company_candidates"][0]
        self.assertEqual(candidate["organization_kind"], "SUBSIDIARY_CANDIDATE")
        self.assertEqual(candidate["legal_entity_name"], "上海XX科技有限公司")
        self.assertEqual(candidate["suggested_parent_company_name"], "XX集团")
        self.assertEqual(candidate["entity_resolution_action"], "REUSE_EXISTING_ENTITY")

    def test_parenthetical_group_is_a_review_candidate_not_an_entity_assertion(self):
        results = manual.structure_rows([
            row("R-ORG", "公司名：国网电科院（南瑞集团）；企业性质：央企；确认依据：页面标题。"),
        ], resolver=self.resolver)
        candidate = results[0]["company_candidates"][0]
        self.assertEqual(candidate["organization_kind"], "RECRUITING_UNIT")
        self.assertEqual(candidate["recruiting_unit_name"], "国网电科院")
        self.assertEqual(candidate["suggested_parent_company_name"], "南瑞集团")
        self.assertEqual(candidate["parent_mapping_confidence"], 0.55)
        self.assertFalse(results[0]["write_eligible"])

    def test_multiple_companies_are_distinct_candidates(self):
        result = self.structured(
            "这个页面包含A公司和B公司。岗位甲属于A公司，岗位乙属于B公司。",
            raw_record_ids='["raw-a","raw-b"]',
            source_row_numbers='["12","13"]',
            job_titles='["岗位甲","岗位乙"]',
        )
        names = [candidate["confirmed_company_name"] for candidate in result["company_candidates"]]
        self.assertEqual(names, ["A公司", "B公司"])
        self.assertNotIn("A公司、B公司", names)
        self.assertTrue(result["multiple_companies_on_page"])

    def test_different_jobs_map_to_different_companies(self):
        result = self.structured(
            "这个页面包含A公司和B公司。岗位甲属于A公司，岗位乙属于B公司，不能继续放在同一个公司实体下。",
            raw_record_ids='["raw-a","raw-b"]',
            source_row_numbers='["12","13"]',
            job_titles='["岗位甲","岗位乙"]',
        )
        mappings = {
            assignment["job_title"]: assignment["confirmed_company_name"]
            for assignment in result["job_assignment_candidates"]
        }
        self.assertEqual(mappings, {"岗位甲": "A公司", "岗位乙": "B公司"})
        self.assertEqual(result["suggested_entity_action"], "SPLIT_POLLUTED_ENTITY")

    def test_invalid_link(self):
        result = self.structured("链接失效，无法打开。")
        self.assertEqual(result["review_status"], "LINK_INVALID")
        self.assertEqual(result["suggested_entity_action"], "NO_ACTION_LINK_INVALID")
        self.assertFalse(result["write_eligible"])

    def test_invalid_link_with_unable_phrase_is_not_a_conflict(self):
        result = self.structured("链接失效，无法确认。")
        self.assertEqual(result["review_status"], "LINK_INVALID")
        self.assertEqual(result["suggested_entity_action"], "NO_ACTION_LINK_INVALID")
        self.assertEqual(result["conflict_flags"], [])

    def test_unable_to_confirm(self):
        result = self.structured("页面需要登录，目前无法确认。")
        self.assertEqual(result["review_status"], "UNABLE_TO_CONFIRM")
        self.assertEqual(result["suggested_entity_action"], "KEEP_NAME_PENDING")
        self.assertTrue(result["needs_manual_review"])

    def test_cross_review_source_assignment_conflict(self):
        rows = [
            row("R-A", "正文显示公司为“A公司”。", raw_record_ids='["same-raw"]'),
            row("R-B", "正文显示公司为“B公司”。", raw_record_ids='["same-raw"]'),
        ]
        results = manual.structure_rows(rows, resolver=self.resolver)
        for result in results:
            self.assertIn("CROSS_REVIEW_SOURCE_ASSIGNMENT_CONFLICT", result["conflict_flags"])
            self.assertEqual(result["suggested_entity_action"], "MANUAL_REVIEW_REQUIRED")

    def test_brand_only_is_low_confidence_manual_review(self):
        result = self.structured("页面只明确写了品牌名“XX”。")
        self.assertEqual(result["brand_name"], "XX")
        self.assertEqual(result["legal_entity_name"], "")
        self.assertIn("BRAND_WITHOUT_LEGAL_ENTITY", result["conflict_flags"])
        self.assertFalse(result["write_eligible"])

    def test_brand_ending_in_company_is_not_promoted_to_legal_entity(self):
        result = self.structured("页面只明确写了品牌名“A公司”。")
        self.assertEqual(result["brand_name"], "A公司")
        self.assertEqual(result["legal_entity_name"], "")
        self.assertIn("BRAND_WITHOUT_LEGAL_ENTITY", result["conflict_flags"])

    def test_multiple_companies_can_have_separate_explicit_natures(self):
        result = self.structured(
            "这个页面包含A公司和B公司。A公司为民营企业，B公司为国有企业。岗位甲属于A公司，岗位乙属于B公司。",
            raw_record_ids='["raw-a","raw-b"]',
            source_row_numbers='["12","13"]',
            job_titles='["岗位甲","岗位乙"]',
        )
        natures = {
            candidate["confirmed_company_name"]: candidate["enterprise_nature"]
            for candidate in result["company_candidates"]
        }
        self.assertEqual(natures, {"A公司": "民营企业", "B公司": "国有企业"})
        self.assertNotIn("CONFLICTING_ENTERPRISE_NATURE", result["conflict_flags"])

    def test_exact_existing_entity_is_reused(self):
        result = self.structured("正文显示公司为“上海XX科技有限公司”，依据是正文第一段。")
        self.assertEqual(result["suggested_employer_entity_id"], "existing-xx")
        self.assertEqual(result["suggested_entity_action"], "REUSE_EXISTING_ENTITY")

    def test_same_company_confirmed_by_multiple_links(self):
        rows = [
            row("R-A", "正文显示公司为“上海XX科技有限公司”。"),
            row("R-B", "标题显示公司为“上海XX科技有限公司”。", raw_record_ids='["raw-13"]'),
        ]
        results = manual.structure_rows(rows, resolver=self.resolver)
        self.assertFalse(any(result["conflict_flags"] for result in results))
        self.assertTrue(all(result["suggested_employer_entity_id"] == "existing-xx" for result in results))

    def test_low_confidence_has_no_executable_sql(self):
        result = self.structured("页面只明确写了品牌名“NewBrand”。")
        report = manual.build_report([result], Path("input.csv"), "catalog")
        with tempfile.TemporaryDirectory() as directory:
            sql_path = Path(directory) / "dry.sql"
            manual.write_dry_run_sql(report, sql_path)
            sql = sql_path.read_text(encoding="utf-8").upper()
        self.assertFalse(result["write_eligible"])
        self.assertNotRegex(sql, r"\b(INSERT|UPDATE|DELETE|ALTER|CREATE)\b\s+(?:INTO|TABLE|FROM)?")
        self.assertIn("BLOCKED", sql)

    def test_unresolved_lineage_blocks_write(self):
        result = manual.structure_row(
            row(note="正文显示公司为“上海XX科技有限公司”。"),
            resolver=manual.NullResolver(),
        )
        self.assertIn("LINEAGE_NOT_RESOLVED", result["conflict_flags"])
        self.assertEqual(result["suggested_entity_action"], "MANUAL_REVIEW_REQUIRED")
        self.assertFalse(result["write_eligible"])

    def test_fusion_id_is_not_promoted_to_canonical_job_id(self):
        resolver = manual.CatalogResolver([], lineage=[{
            "raw_record_id": "raw-12",
            "source_id": "fs27_early",
            "row_number": "12",
            "fusion_canonical_job_id": "fusion-12",
            "canonical_job_id": "",
            "root_job_id": "",
        }])
        result = manual.structure_row(
            row(note="正文显示公司为“A公司”。"), resolver=resolver
        )
        assignment = result["job_assignment_candidates"][0]
        self.assertEqual(assignment["fusion_canonical_job_id"], "fusion-12")
        self.assertEqual(assignment["canonical_job_id"], "")
        self.assertEqual(assignment["root_job_id"], "")
        self.assertIn("LINEAGE_NOT_RESOLVED", result["conflict_flags"])

    def test_raw_note_is_preserved_byte_for_character(self):
        note = "  正文显示公司为“上海XX科技有限公司”。\n第二行原样保留；token 只是普通单词。  "
        result = self.structured(note)
        self.assertEqual(result["user_note_raw"], note)

    def test_csv_formula_prefix_is_neutralized_without_changing_json_raw_note(self):
        note = '=HYPERLINK("https://malicious.invalid","click")'
        result = self.structured(note)
        report = manual.build_report([result], Path("input.csv"), "none")
        with tempfile.TemporaryDirectory() as directory:
            csv_path = Path(directory) / "report.csv"
            json_path = Path(directory) / "report.json"
            manual.write_csv(report, csv_path)
            manual.write_json(report, json_path)
            with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
                csv_note = next(csv.DictReader(handle))["user_note_raw"]
            json_note = json.loads(json_path.read_text(encoding="utf-8"))["results"][0]["user_note_raw"]
        self.assertEqual(csv_note, "'" + note)
        self.assertEqual(json_note, note)

    def test_multivalue_relationships_are_not_joined_into_name(self):
        result = self.structured(
            "这个页面包含A公司和B公司。岗位甲属于A公司，岗位乙属于B公司。",
            raw_record_ids='["raw-a","raw-b"]',
            source_row_numbers='["12","13"]',
            job_titles='["岗位甲","岗位乙"]',
        )
        for candidate in result["company_candidates"]:
            self.assertNotRegex(candidate["confirmed_company_name"], r"[,，、|]")
        self.assertEqual(len(result["company_candidates"]), 2)
        self.assertEqual(len(result["job_assignment_candidates"]), 2)
        self.assertTrue(all("canonical_job_ids" not in item for item in result["job_assignment_candidates"]))
        self.assertTrue(all("root_job_ids" not in item for item in result["job_assignment_candidates"]))

    def test_dry_run_does_not_modify_database(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "fixture.sqlite3"
            connection = sqlite3.connect(database)
            connection.execute("CREATE TABLE sentinel(value TEXT)")
            connection.execute("INSERT INTO sentinel VALUES ('unchanged')")
            connection.commit()
            connection.close()
            before = hashlib.sha256(database.read_bytes()).hexdigest()
            result = self.structured("正文显示公司为“上海XX科技有限公司”。")
            report = manual.build_report([result], Path("input.csv"), "none")
            manual.write_outputs(report, root / "reports")
            after = hashlib.sha256(database.read_bytes()).hexdigest()
            self.assertEqual(before, after)
            self.assertEqual(report["summary"]["database_modified_count"], 0)

    def test_sensitive_query_is_redacted_and_not_logged(self):
        token_key = "access_" + "token"
        session_key = "session" + "id"
        token_value = "fixture-" + "value"
        session_value = "private-" + "fixture"
        payload = row(
            note="链接失效，无法打开。",
            verification_url=(
                f"https://example.test/check?id=3&{token_key}={token_value}"
                f"&{session_key}={session_value}"
            ),
        )
        result = manual.structure_row(payload, resolver=self.resolver)
        self.assertEqual(result["verification_url"], "https://example.test/check?id=3")
        report = manual.build_report([result], Path("secret-input.csv"), "none")
        stream = io.StringIO()
        with redirect_stdout(stream):
            print(json.dumps({"summary": report["summary"]}))
        log = stream.getvalue()
        self.assertNotIn(token_value, log)
        self.assertNotIn(session_value, log)
        self.assertNotIn("Authorization", log)
        self.assertNotIn("Cookie", log)

    def test_csv_input_and_required_columns(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "input.csv"
            with path.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=manual.REQUIRED_COLUMNS)
                writer.writeheader()
                writer.writerow(row(note="链接失效，无法打开。"))
            loaded = manual.read_input(path)
        self.assertEqual(len(loaded), 1)
        self.assertEqual(loaded[0]["review_id"], "R-1")

    def test_legacy_six_column_workbook_context_is_exactly_enriched(self):
        legacy = {
            "review_id": "LEGACY-1",
            "current_error_name": "民营企业",
            "source_row_numbers": "fs27_early#12",
            "job_titles": "岗位甲",
            "verification_url": "https://example.test/legacy",
            "user_verification_note": "正文显示公司为“上海XX科技有限公司”。",
            "employer_entity_id": "",
            "source_id": "",
            "raw_record_ids": "",
        }
        resolver = manual.CatalogResolver(
            [
                {"employer_id": "polluted-1", "canonical_name": "民营企业"},
                {"employer_id": "existing-xx", "canonical_name": "上海XX科技有限公司"},
            ],
            lineage=[{
                "raw_record_id": "raw-12",
                "source_id": "fs27_early",
                "row_number": "12",
                "canonical_job_id": "job-12",
                "root_job_id": "root-12",
            }],
        )
        result = manual.structure_row(legacy, resolver=resolver)
        self.assertEqual(result["current_employer_entity_id"], "polluted-1")
        assignment = result["job_assignment_candidates"][0]
        self.assertEqual(assignment["source_id"], "fs27_early")
        self.assertEqual(assignment["raw_record_id"], "raw-12")
        self.assertEqual(assignment["canonical_job_id"], "job-12")
        self.assertEqual(result["suggested_employer_entity_id"], "existing-xx")
        self.assertFalse(result["needs_manual_review"])

    def test_legacy_row_preserves_multiple_current_polluted_entities(self):
        legacy = row(
            note="这个页面包含A公司和B公司。岗位甲属于A公司。",
            employer_entity_id="",
            current_error_name="民营企业\n外资企业",
            source_id="",
            source_row_numbers="fs27_early#12",
        )
        resolver = manual.CatalogResolver([
            {"employer_id": "polluted-private", "canonical_name": "民营企业"},
            {"employer_id": "polluted-foreign", "canonical_name": "外资企业"},
        ], lineage=[{
            "raw_record_id": "raw-12", "source_id": "fs27_early", "row_number": "12",
            "canonical_job_id": "job-12", "root_job_id": "root-12",
        }])
        result = manual.structure_row(legacy, resolver=resolver)
        self.assertEqual(
            result["current_employer_entity_ids"],
            ["polluted-private", "polluted-foreign"],
        )
        self.assertEqual(result["current_employer_entity_id"], "")
        self.assertIn("MULTIPLE_CURRENT_EMPLOYER_ENTITIES", result["conflict_flags"])
        self.assertTrue(result["needs_manual_review"])

    def test_missing_legacy_core_column_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "input.csv"
            fields = [column for column in manual.LEGACY_COMPAT_COLUMNS if column != "review_id"]
            with path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                writer.writerow({field: "value" for field in fields})
            with self.assertRaisesRegex(ValueError, "review_id"):
                manual.read_input(path)

    def test_xlsx_input(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "input.xlsx"
            self._write_minimal_xlsx(path, [list(manual.REQUIRED_COLUMNS), list(row(note="无法确认。 ").values())])
            loaded = manual.read_input(path)
        self.assertEqual(len(loaded), 1)
        self.assertEqual(loaded[0]["user_verification_note"], "无法确认。 ")

    @staticmethod
    def _write_minimal_xlsx(path, rows):
        def cell(ref, value):
            escaped = (
                str(value).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                .replace('"', "&quot;")
            )
            return f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{escaped}</t></is></c>'

        xml_rows = []
        for row_index, values in enumerate(rows, 1):
            cells = []
            for col_index, value in enumerate(values):
                number = col_index + 1
                letters = ""
                while number:
                    number, remainder = divmod(number - 1, 26)
                    letters = chr(65 + remainder) + letters
                cells.append(cell(f"{letters}{row_index}", value))
            xml_rows.append(f'<row r="{row_index}">{"".join(cells)}</row>')
        worksheet = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f'<sheetData>{"".join(xml_rows)}</sheetData></worksheet>'
        )
        workbook = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="人工核实" sheetId="1" r:id="rId1"/></sheets></workbook>'
        )
        workbook_rels = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
            'Target="worksheets/sheet1.xml"/></Relationships>'
        )
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("xl/workbook.xml", workbook)
            archive.writestr("xl/_rels/workbook.xml.rels", workbook_rels)
            archive.writestr("xl/worksheets/sheet1.xml", worksheet)


if __name__ == "__main__":
    unittest.main()
