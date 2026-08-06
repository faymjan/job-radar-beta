"""Read-only second-stage dry-run for confirmed company organization mappings.

The module consumes the manually confirmed workbook and the frozen first-stage
reports. It emits proposed changes only and has no database or migration API.
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import html
import json
import re
import zipfile
from collections import defaultdict
from pathlib import Path
import xml.etree.ElementTree as ET


SCHEMA_VERSION = "jobradar.company-confirmed-mapping-dry-run/v1"
REVIEW_ID_RE = re.compile(r"CMV-\d{8}-\d{3}")
MAPPING_COLUMNS = {
    "原始名称": "original_name",
    "推荐规范主体": "canonical_company_name",
    "集团/法律主体": "group_or_legal_entity",
    "招聘组织（岗位展示主体）": "recruiting_organization",
    "组织类型": "organization_type",
    "企业性质": "enterprise_nature",
    "置信度": "confidence",
    "处理建议": "review_status",
    "法律主体/关系说明": "relationship_note",
    "核实来源URL": "confirmation_source_url",
    "Codex落库口径": "implementation_guidance",
    "核实备注": "confirmation_note",
    "review_id": "review_ids_raw",
}

# The confirmed-mapping contract uses these 12 user-facing categories. This is
# intentionally separate from older, coarser job-level enterprise nature enums.
CONFIRMED_ENTERPRISE_NATURES = frozenset({
    "央企",
    "地方国企",
    "其他国有企业",
    "国有企业",
    "民营企业",
    "外商独资",
    "中外合资企业",
    "其他外资企业",
    "合资企业",
    "股份制企业",
    "事业单位",
    "其他",
})

SPECIAL_MAPPING_EXPECTATIONS = {
    "中铁上海院": {
        "canonical_company_name": "中国铁建",
        "forbidden_values": ["中国中铁"],
    },
    "海康威视研究院": {
        "canonical_company_name": "海康威视",
        "recruiting_organization_contains": "海康威视研究院",
    },
    "海康威视国内营销中心": {
        "canonical_company_name": "海康威视",
        "recruiting_organization_contains": "海康威视国内营销中心",
    },
    "海康威视国际业务中心": {
        "canonical_company_name": "海康威视",
        "recruiting_organization_contains": "海康威视国际业务中心",
    },
    "中国移动上海产业研究院": {
        "canonical_company_name": "中国移动",
        "recruiting_organization_contains": "中移（上海）信息通信科技有限公司",
    },
    "国网电科院": {
        "canonical_company_name": "国家电网",
        "recruiting_organization_contains": "南瑞集团有限公司",
    },
    "中国空间技术研究院供应链中心": {
        "canonical_company_name": "中国航天科技集团",
        "recruiting_organization_contains": "中国空间技术研究院供应链中心",
    },
    "科华集团": {
        "canonical_company_name": "科华数据",
        "job_display_subject": "科华集团",
    },
    "阿里巴巴淘天集团": {
        "canonical_company_name": "阿里巴巴集团",
        "recruiting_organization_contains": "淘天集团",
    },
    "湖南娱乐频道": {
        "canonical_company_name": "湖南广播电视台",
        "job_display_subject": "湖南娱乐频道",
    },
    "乾元国家实验室": {
        "canonical_company_name": "乾元国家实验室",
        "enterprise_nature": "事业单位",
        "forbidden_parent": True,
    },
    "海信集团": {
        "canonical_company_name": "海信集团",
        "enterprise_nature": "其他",
    },
    "交通银行四川省分行": {
        "canonical_company_name": "交通银行",
        "enterprise_nature": "其他国有企业",
    },
    "邮储银行宁波分行": {
        "canonical_company_name": "邮储银行",
        "enterprise_nature": "其他国有企业",
    },
}


class ConfirmedMappingValidationError(ValueError):
    """Raised before any proposed-change report is emitted."""

    def __init__(self, blockers: list[dict]):
        self.blockers = blockers
        super().__init__("confirmed mapping validation failed: " + "; ".join(
            item.get("message", item.get("code", "unknown blocker")) for item in blockers
        ))


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def text(value) -> str:
    return str(value if value is not None else "").strip()


def unique(values) -> list[str]:
    result = []
    seen = set()
    for value in values:
        item = text(value)
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    return result


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def split_review_ids(value) -> list[str]:
    raw = text(value)
    if not raw:
        return []
    tokens = [item for item in re.split(r"[、,，;；|\s]+", raw) if item]
    invalid = [item for item in tokens if not REVIEW_ID_RE.fullmatch(item)]
    if invalid:
        raise ValueError("invalid review_id token(s): " + ", ".join(invalid))
    return unique(tokens)


def _column_index(cell_ref: str) -> int:
    match = re.match(r"[A-Z]+", text(cell_ref).upper())
    value = 0
    for char in match.group(0) if match else "A":
        value = value * 26 + ord(char) - 64
    return value - 1


def read_xlsx_sheets(path: Path) -> dict[str, list[list[str]]]:
    """Read worksheet cell values without evaluating formulas or editing files."""
    with zipfile.ZipFile(path) as archive:
        main_ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        rel_ns = {"p": "http://schemas.openxmlformats.org/package/2006/relationships"}
        office_rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
        shared = []
        if "xl/sharedStrings.xml" in archive.namelist():
            root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
            for item in root.findall("m:si", main_ns):
                shared.append("".join(node.text or "" for node in item.iter() if node.tag.endswith("}t")))

        workbook = ET.fromstring(archive.read("xl/workbook.xml"))
        rels = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        targets = {
            rel.attrib.get("Id"): rel.attrib.get("Target", "")
            for rel in rels.findall("p:Relationship", rel_ns)
        }
        sheets = {}
        for sheet in workbook.findall("m:sheets/m:sheet", main_ns):
            sheet_name = sheet.attrib.get("name", "")
            rel_id = sheet.attrib.get(f"{{{office_rel}}}id")
            target = targets.get(rel_id, "").lstrip("/")
            if target and not target.startswith("xl/"):
                target = "xl/" + target
            if target not in archive.namelist():
                continue
            root = ET.fromstring(archive.read(target))
            matrix = []
            for row in root.findall(".//m:sheetData/m:row", main_ns):
                values = {}
                for cell in row.findall("m:c", main_ns):
                    column = _column_index(cell.attrib.get("r", ""))
                    cell_type = cell.attrib.get("t")
                    inline = cell.find("m:is", main_ns)
                    node = cell.find("m:v", main_ns)
                    value = ""
                    if inline is not None:
                        value = "".join(
                            child.text or "" for child in inline.iter()
                            if child.tag.endswith("}t")
                        )
                    elif node is not None:
                        value = node.text or ""
                        if cell_type == "s":
                            try:
                                value = shared[int(value)]
                            except (ValueError, IndexError):
                                pass
                        elif cell_type == "b":
                            value = "TRUE" if value == "1" else "FALSE"
                    values[column] = value
                max_column = max(values, default=-1)
                matrix.append([values.get(index, "") for index in range(max_column + 1)])
            sheets[sheet_name] = matrix
        return sheets


def _rows_from_matrix(matrix: list[list[str]]) -> list[dict]:
    if not matrix:
        return []
    headers = [MAPPING_COLUMNS.get(text(item), text(item)) for item in matrix[0]]
    missing = [column for column in MAPPING_COLUMNS.values() if column not in headers]
    if missing:
        raise ValueError("mapping sheet missing columns: " + ", ".join(missing))
    rows = []
    for values in matrix[1:]:
        row = {headers[index]: values[index] if index < len(values) else "" for index in range(len(headers))}
        if any(text(value) for value in row.values()):
            rows.append(row)
    return rows


def read_confirmed_workbook(path: Path) -> tuple[list[dict], list[list[str]], dict]:
    sheets = read_xlsx_sheets(path)
    if "人工确认" not in sheets or "处理口径" not in sheets:
        raise ValueError("workbook must contain 人工确认 and 处理口径 sheets")
    rows = _rows_from_matrix(sheets["人工确认"])
    metadata = {
        "sheet_names": list(sheets),
        "mapping_sheet_row_count_including_header": len(sheets["人工确认"]),
        "policy_sheet_row_count": len(sheets["处理口径"]),
    }
    return rows, sheets["处理口径"], metadata


def _policy_metrics(policy_rows: list[list[str]]) -> dict[str, str]:
    metrics = {}
    for row in policy_rows:
        if len(row) >= 5 and text(row[3]) and text(row[4]):
            metrics[text(row[3])] = text(row[4])
    return metrics


def _parse_confidence(value) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if 0 <= result <= 1 else None


def _job_display_subject(row: dict) -> str:
    guidance = text(row.get("implementation_guidance"))
    patterns = (
        r"岗位库(?:仍)?显示[“\"]([^”\"]+)[”\"]",
        r"岗位库保留[“\"]([^”\"]+)[”\"]",
        r"岗位库按来源显示[“\"]([^”\"]+)[”\"]",
    )
    for pattern in patterns:
        match = re.search(pattern, guidance)
        if match:
            return text(match.group(1))
    return text(row.get("recruiting_organization")) or text(row.get("original_name"))


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _exact_entity_catalog(prior_dry_run: dict) -> dict[str, list[dict]]:
    catalog = defaultdict(dict)
    for result in prior_dry_run.get("results", []):
        for candidate in result.get("company_candidates", []):
            for match in candidate.get("existing_entity_matches", []):
                canonical_name = text(match.get("canonical_name"))
                employer_id = text(match.get("employer_id"))
                if canonical_name and employer_id:
                    catalog[canonical_name][employer_id] = {
                        "employer_id": employer_id,
                        "canonical_name": canonical_name,
                        "match_basis": "PREVIOUS_DRY_RUN_EXACT_CANONICAL_NAME",
                    }
    return {name: list(matches.values()) for name, matches in catalog.items()}


def _detect_cycles(edges: list[tuple[str, str]]) -> list[list[str]]:
    graph = defaultdict(set)
    for parent, child in edges:
        if parent and child and parent != child:
            graph[parent].add(child)
    visiting = set()
    visited = set()
    stack = []
    cycles = []

    def visit(node):
        if node in visiting:
            start = stack.index(node)
            cycles.append(stack[start:] + [node])
            return
        if node in visited:
            return
        visiting.add(node)
        stack.append(node)
        for child in sorted(graph.get(node, ())):
            visit(child)
        stack.pop()
        visiting.remove(node)
        visited.add(node)

    for node in sorted(graph):
        visit(node)
    return cycles


def _block(blockers: list[dict], code: str, message: str, **details) -> None:
    blockers.append({"code": code, "message": message, **details})


def _validate_special_mappings(rows_by_name: dict[str, dict], blockers: list[dict]) -> None:
    for original_name, expected in SPECIAL_MAPPING_EXPECTATIONS.items():
        row = rows_by_name.get(original_name)
        if not row:
            _block(blockers, "SPECIAL_MAPPING_MISSING", f"special mapping missing: {original_name}")
            continue
        for field in ("canonical_company_name", "enterprise_nature", "job_display_subject"):
            if field in expected and text(row.get(field)) != expected[field]:
                _block(
                    blockers,
                    "SPECIAL_MAPPING_MISMATCH",
                    f"{original_name} {field} must be {expected[field]}",
                    actual=row.get(field, ""),
                )
        required = expected.get("recruiting_organization_contains")
        if required and required not in text(row.get("recruiting_organization")):
            _block(
                blockers,
                "SPECIAL_RECRUITING_ORG_MISMATCH",
                f"{original_name} recruiting organization must retain {required}",
            )
        target_blob = "\n".join(text(row.get(field)) for field in (
            "canonical_company_name", "group_or_legal_entity",
            "recruiting_organization", "job_display_subject",
        ))
        for forbidden in expected.get("forbidden_values", []):
            if forbidden in target_blob:
                _block(
                    blockers,
                    "SPECIAL_FORBIDDEN_MAPPING",
                    f"{original_name} must not map to {forbidden}",
                )
        if expected.get("forbidden_parent") and text(row.get("group_or_legal_entity")) != original_name:
            _block(
                blockers,
                "SPECIAL_PARENT_NOT_ALLOWED",
                f"{original_name} must remain independent without an enterprise-group parent",
            )


def build_confirmed_mapping_dry_run(
    mapping_rows: list[dict],
    policy_rows: list[list[str]],
    prior_dry_run: dict,
    prior_hierarchy: dict,
    provenance: dict,
) -> dict:
    blockers = []
    warnings = []
    duplicates = []
    unmatched = []
    conflicts = []

    if len(mapping_rows) != 42:
        _block(blockers, "ROW_COUNT_MISMATCH", "confirmed mapping must contain exactly 42 rows", actual=len(mapping_rows))
    if prior_hierarchy.get("summary", {}).get("confirmation_question_count") != 42:
        _block(blockers, "PRIOR_QUESTION_COUNT_MISMATCH", "prior hierarchy report must contain 42 questions")
    if prior_dry_run.get("databaseModifiedCount") != 0 or prior_hierarchy.get("databaseModifiedCount") != 0:
        _block(blockers, "PRIOR_REPORT_NOT_READ_ONLY", "prior lineage reports do not declare zero database modifications")

    policy_metrics = _policy_metrics(policy_rows)
    expected_policy = {"组织候选": "42", "CONFIRMED": "42", "空企业性质": "0", "空推荐规范主体": "0", "数据库写入": "0"}
    for key, expected in expected_policy.items():
        if policy_metrics.get(key) != expected:
            _block(blockers, "POLICY_GATE_MISMATCH", f"处理口径 metric {key} must be {expected}", actual=policy_metrics.get(key, ""))

    questions = prior_hierarchy.get("questions", [])
    question_by_name = {}
    for question in questions:
        name = text(question.get("job_display_name"))
        if name in question_by_name:
            _block(blockers, "PRIOR_DUPLICATE_ORIGINAL_NAME", f"prior report contains duplicate organization name: {name}")
        question_by_name[name] = question

    hierarchy_records = prior_hierarchy.get("records", [])
    records_by_review_and_name = defaultdict(list)
    for record in hierarchy_records:
        records_by_review_and_name[(text(record.get("review_id")), text(record.get("job_display_name")))].append(record)

    dry_by_review = {}
    for result in prior_dry_run.get("results", []):
        review_id = text(result.get("review_id"))
        if review_id in dry_by_review:
            _block(blockers, "PRIOR_DUPLICATE_REVIEW_ID", f"prior dry-run contains duplicate review_id: {review_id}")
        dry_by_review[review_id] = result

    pollution_scope = sorted(unique(
        employer_id
        for result in prior_dry_run.get("results", [])
        for employer_id in result.get("current_employer_entity_ids", [])
    ))
    if len(pollution_scope) != 23:
        _block(blockers, "POLLUTION_SCOPE_MISMATCH", "prior dry-run pollution scope must contain 23 employer entities", actual=len(pollution_scope))

    entity_catalog = _exact_entity_catalog(prior_dry_run)
    seen_original_names = defaultdict(list)
    review_signatures = {}
    nature_by_company = defaultdict(set)
    confirmed_rows = []
    job_records = []
    relation_edges = []

    for row_number, source_row in enumerate(mapping_rows, 2):
        row = {key: text(value) for key, value in source_row.items()}
        row["input_row_number"] = row_number
        row["job_display_subject"] = _job_display_subject(row)
        row["confidence"] = _parse_confidence(source_row.get("confidence"))
        seen_original_names[row["original_name"]].append(row_number)

        try:
            review_ids = split_review_ids(row.get("review_ids_raw"))
        except ValueError as exc:
            review_ids = []
            _block(blockers, "INVALID_REVIEW_ID", str(exc), row_number=row_number)
        row["review_ids"] = review_ids

        if not row["original_name"]:
            _block(blockers, "ORIGINAL_NAME_MISSING", "original name is required", row_number=row_number)
        if not row["canonical_company_name"]:
            _block(blockers, "CANONICAL_COMPANY_MISSING", "recommended canonical company is required", row_number=row_number)
        if not row["enterprise_nature"]:
            _block(blockers, "ENTERPRISE_NATURE_MISSING", "enterprise nature is required", row_number=row_number)
        elif row["enterprise_nature"] not in CONFIRMED_ENTERPRISE_NATURES:
            _block(
                blockers,
                "INVALID_ENTERPRISE_NATURE",
                f"enterprise nature is outside the confirmed 12-category enum: {row['enterprise_nature']}",
                row_number=row_number,
            )
        if not review_ids:
            _block(blockers, "REVIEW_ID_MISSING", "at least one review_id is required", row_number=row_number)
        if row["review_status"] != "CONFIRMED":
            _block(blockers, "NOT_CONFIRMED", "all mapping rows must be CONFIRMED", row_number=row_number, actual=row["review_status"])
        if row["confidence"] is None:
            _block(blockers, "INVALID_CONFIDENCE", "confidence must be a number between 0 and 1", row_number=row_number)

        question = question_by_name.get(row["original_name"])
        if not question:
            unmatched.append({"row_number": row_number, "original_name": row["original_name"], "reason": "ORIGINAL_NAME_NOT_IN_PRIOR_REPORT"})
            _block(blockers, "ORIGINAL_NAME_MISMATCH", f"original name not found exactly in prior hierarchy report: {row['original_name']}")
            expected_review_ids = []
            row["question_id"] = ""
        else:
            expected_review_ids = unique(question.get("review_ids", []))
            row["question_id"] = text(question.get("question_id"))
            if set(review_ids) != set(expected_review_ids):
                _block(
                    blockers,
                    "REVIEW_ID_SET_MISMATCH",
                    f"review_id set does not exactly match prior question for {row['original_name']}",
                    expected=expected_review_ids,
                    actual=review_ids,
                )

        row_assignments = []
        current_employer_ids = []
        verification_urls = []
        raw_notes = []
        for review_id in review_ids:
            signature = (
                row["canonical_company_name"], row["group_or_legal_entity"],
                row["recruiting_organization"], row["enterprise_nature"],
            )
            if review_id in review_signatures:
                duplicate = {
                    "review_id": review_id,
                    "first_mapping": review_signatures[review_id],
                    "duplicate_mapping": signature,
                    "conflicting": review_signatures[review_id] != signature,
                }
                duplicates.append(duplicate)
                if duplicate["conflicting"]:
                    _block(blockers, "CONFLICTING_DUPLICATE_REVIEW_ID", f"review_id maps to mutually incompatible subjects: {review_id}")
            else:
                review_signatures[review_id] = signature

            dry_result = dry_by_review.get(review_id)
            if not dry_result:
                unmatched.append({"row_number": row_number, "review_id": review_id, "reason": "REVIEW_ID_NOT_IN_PRIOR_DRY_RUN"})
                _block(blockers, "REVIEW_ID_LINEAGE_MISSING", f"review_id is absent from prior dry-run: {review_id}")
                continue
            employer_ids = unique(dry_result.get("current_employer_entity_ids", []))
            if not employer_ids or not set(employer_ids).issubset(pollution_scope):
                _block(
                    blockers,
                    "OUTSIDE_POLLUTED_ENTITY_SCOPE",
                    f"review_id references an employer outside the frozen 23-entity pollution scope: {review_id}",
                    employer_ids=employer_ids,
                )
            current_employer_ids.extend(employer_ids)
            verification_urls.append(dry_result.get("verification_url", ""))
            raw_notes.append(dry_result.get("user_note_raw", ""))

            matching_records = records_by_review_and_name.get((review_id, row["original_name"]), [])
            if len(matching_records) != 1:
                _block(
                    blockers,
                    "CANDIDATE_LINEAGE_MISSING",
                    f"expected exactly one hierarchy record for {review_id} and {row['original_name']}",
                    actual=len(matching_records),
                )
                continue
            candidate_id = text(matching_records[0].get("candidate_id"))
            assignments = [
                item for item in dry_result.get("job_assignment_candidates", [])
                if text(item.get("candidate_id")) == candidate_id
            ]
            if not assignments:
                _block(blockers, "JOB_LINEAGE_MISSING", f"no job assignment lineage for {review_id} / {candidate_id}")
                continue
            for assignment in assignments:
                required_lineage = {
                    "source_record_id": text(assignment.get("source_record_id") or assignment.get("raw_record_id")),
                    "canonical_job_id": text(assignment.get("canonical_job_id")),
                    "root_job_id": text(assignment.get("root_job_id")),
                }
                fusion_canonical_job_id = text(assignment.get("fusion_canonical_job_id"))
                missing_lineage = [key for key, value in required_lineage.items() if not value]
                if missing_lineage:
                    _block(
                        blockers,
                        "JOB_LINEAGE_INCOMPLETE",
                        f"job lineage is incomplete for {review_id}",
                        missing_fields=missing_lineage,
                        candidate_id=candidate_id,
                    )
                job_record = {
                    "question_id": row["question_id"],
                    "review_id": review_id,
                    "candidate_id": candidate_id,
                    "original_name": row["original_name"],
                    "source_id": text(assignment.get("source_id")),
                    "source_row_number": text(assignment.get("source_row_number")),
                    "source_record_id": required_lineage["source_record_id"],
                    "raw_record_id": text(assignment.get("raw_record_id")),
                    "fusion_canonical_job_id": fusion_canonical_job_id,
                    "fusion_lineage_status": (
                        "RESOLVED" if fusion_canonical_job_id
                        else "NOT_RECORDED_IN_PRIOR_DRY_RUN"
                    ),
                    "canonical_job_id": required_lineage["canonical_job_id"],
                    "root_job_id": required_lineage["root_job_id"],
                    "job_title": text(assignment.get("job_title")),
                    "current_employer_entity_ids": employer_ids,
                    "canonical_company_name": row["canonical_company_name"],
                    "group_or_legal_entity": row["group_or_legal_entity"],
                    "recruiting_organization": row["recruiting_organization"],
                    "job_display_subject": row["job_display_subject"],
                    "enterprise_nature": row["enterprise_nature"],
                    "verification_url": text(dry_result.get("verification_url")),
                    "user_note_raw": dry_result.get("user_note_raw", ""),
                    "mapping_input_sha256": provenance["confirmed_mapping_input"]["sha256"],
                    "original_manual_input_sha256": provenance["original_manual_input"]["sha256"],
                    "proposed_only": True,
                    "database_write_executed": False,
                }
                job_records.append(job_record)
                row_assignments.append(job_record)

        row["current_employer_entity_ids"] = sorted(unique(current_employer_ids))
        row["verification_urls"] = unique(verification_urls)
        row["user_notes_raw"] = raw_notes
        row["affected_job_count"] = len(unique(
            item["canonical_job_id"] or item["job_title"] for item in row_assignments
        ))
        row["affected_source_record_count"] = len(unique(item["source_record_id"] for item in row_assignments))
        row["lineage_match_status"] = "MATCHED" if question and set(review_ids) == set(expected_review_ids) and row_assignments else "BLOCKED"
        nature_by_company[row["canonical_company_name"]].add(row["enterprise_nature"])

        exact_matches = entity_catalog.get(row["canonical_company_name"], [])
        row["candidate_existing_entities"] = exact_matches
        row["candidate_existing_entity_ids"] = sorted(item["employer_id"] for item in exact_matches)
        row["proposed_new_entity"] = len(exact_matches) == 0
        row["proposed_reuse_existing_entity"] = len(exact_matches) == 1
        row["entity_match_basis"] = (
            "PREVIOUS_DRY_RUN_EXACT_CANONICAL_NAME" if exact_matches else "NO_EXACT_CANONICAL_NAME_MATCH_IN_PRIOR_DRY_RUN"
        )
        if len(exact_matches) > 1:
            conflicts.append({
                "code": "MULTIPLE_EXACT_EXISTING_ENTITIES",
                "original_name": row["original_name"],
                "canonical_company_name": row["canonical_company_name"],
                "candidate_entity_ids": row["candidate_existing_entity_ids"],
            })
            _block(blockers, "MULTIPLE_EXACT_EXISTING_ENTITIES", f"multiple exact existing entities for {row['canonical_company_name']}")

        if row["recruiting_organization"] and row["recruiting_organization"] != row["canonical_company_name"]:
            relation_edges.append((row["canonical_company_name"], row["recruiting_organization"]))
        if row["group_or_legal_entity"] and row["group_or_legal_entity"] not in {
            row["canonical_company_name"], row["recruiting_organization"],
        }:
            relation_edges.append((row["group_or_legal_entity"], row["canonical_company_name"]))

        unresolved_legal = bool(re.search(
            r"具体.{0,12}(?:签约法人|法律主体|雇佣法人)|无法由.{0,12}(?:确认|推断)|按来源.{0,12}(?:另存|保留|解析)",
            "\n".join((row["relationship_note"], row["implementation_guidance"], row["confirmation_note"])),
        ))
        row["legal_signing_entity_status"] = "SOURCE_EVIDENCE_REQUIRED" if unresolved_legal else "CONFIRMED_OR_NOT_APPLICABLE"
        if unresolved_legal:
            warnings.append({
                "code": "SIGNING_LEGAL_ENTITY_REMAINS_SOURCE_SPECIFIC",
                "original_name": row["original_name"],
                "message": "具体签约法人继续依赖岗位来源证据，不由集团映射覆盖。",
            })
        confirmed_rows.append(row)

    for original_name, row_numbers in seen_original_names.items():
        if len(row_numbers) > 1:
            duplicates.append({"original_name": original_name, "row_numbers": row_numbers, "conflicting": True})
            _block(blockers, "DUPLICATE_ORIGINAL_NAME", f"duplicate original name: {original_name}")

    missing_question_names = sorted(set(question_by_name) - set(seen_original_names))
    extra_names = sorted(set(seen_original_names) - set(question_by_name))
    if missing_question_names or extra_names:
        _block(
            blockers,
            "QUESTION_COVERAGE_MISMATCH",
            "confirmed mapping names do not exactly cover the prior 42 organization questions",
            missing=missing_question_names,
            extra=extra_names,
        )

    for company_name, natures in nature_by_company.items():
        if len(natures) > 1:
            conflict = {
                "code": "INCOMPATIBLE_ENTERPRISE_NATURE",
                "canonical_company_name": company_name,
                "enterprise_natures": sorted(natures),
            }
            conflicts.append(conflict)
            _block(blockers, "INCOMPATIBLE_ENTERPRISE_NATURE", f"canonical company has incompatible enterprise natures: {company_name}")

    source_targets = defaultdict(set)
    for item in job_records:
        source_targets[item["source_record_id"]].add(item["canonical_company_name"])
    for source_record_id, targets in source_targets.items():
        if len(targets) > 1:
            conflict = {"code": "JOB_ASSIGNMENT_CONFLICT", "source_record_id": source_record_id, "targets": sorted(targets)}
            conflicts.append(conflict)
            _block(blockers, "JOB_ASSIGNMENT_CONFLICT", f"source record maps to multiple canonical companies: {source_record_id}")

    for cycle in _detect_cycles(relation_edges):
        conflict = {"code": "RELATION_CYCLE", "path": cycle}
        conflicts.append(conflict)
        _block(blockers, "RELATION_CYCLE", "confirmed organization relationships form a cycle", path=cycle)

    rows_by_name = {row["original_name"]: row for row in confirmed_rows}
    _validate_special_mappings(rows_by_name, blockers)

    if blockers:
        raise ConfirmedMappingValidationError(blockers)

    # Remove exact duplicate lineage rows without joining or comma-concatenating subjects.
    deduplicated_jobs = []
    seen_job_keys = set()
    for item in job_records:
        key = (
            item["review_id"], item["candidate_id"], item["source_record_id"],
            item["canonical_job_id"], item["canonical_company_name"], item["recruiting_organization"],
        )
        if key not in seen_job_keys:
            seen_job_keys.add(key)
            deduplicated_jobs.append(item)

    summary = {
        "input_row_count": len(confirmed_rows),
        "confirmed_count": sum(row["review_status"] == "CONFIRMED" for row in confirmed_rows),
        "canonical_company_complete_count": sum(bool(row["canonical_company_name"]) for row in confirmed_rows),
        "enterprise_nature_complete_count": sum(bool(row["enterprise_nature"]) for row in confirmed_rows),
        "review_id_complete_count": sum(bool(row["review_ids"]) for row in confirmed_rows),
        "lineage_matched_row_count": sum(row["lineage_match_status"] == "MATCHED" for row in confirmed_rows),
        "matched_unique_review_id_count": len(review_signatures),
        "prior_polluted_employer_entity_count": len(pollution_scope),
        "job_remapping_record_count": len(deduplicated_jobs),
        "source_record_count": len(unique(item["source_record_id"] for item in deduplicated_jobs)),
        "canonical_job_count": len(unique(item["canonical_job_id"] for item in deduplicated_jobs)),
        "unmatched_record_count": len(unmatched),
        "duplicate_record_count": len(duplicates),
        "conflict_record_count": len(conflicts),
        "warning_count": len(warnings),
        "database_modified_count": 0,
    }
    return {
        "schemaVersion": SCHEMA_VERSION,
        "generatedAt": utc_now(),
        "mode": "SECOND_STAGE_DRY_RUN_PROPOSED_ONLY",
        "readOnly": True,
        "databaseModified": False,
        "databaseModifiedCount": 0,
        "migrationExecuted": False,
        "entityMutationExecuted": False,
        "provenance": provenance,
        "allowedEnterpriseNatures": sorted(CONFIRMED_ENTERPRISE_NATURES),
        "policyMetrics": policy_metrics,
        "summary": summary,
        "validation": {"passed": True, "blockers": [], "warnings": warnings},
        "unmatchedRecords": unmatched,
        "duplicateRecords": duplicates,
        "conflictRecords": conflicts,
        "pollutedEmployerEntityScope": pollution_scope,
        "confirmedMappings": confirmed_rows,
        "jobRemappings": deduplicated_jobs,
    }


def _json_cell(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _csv_safe(value):
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def _write_json(payload: dict, path: Path) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _write_csv_rows(path: Path, fields: list[str], rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for source in rows:
            row = {}
            for field in fields:
                value = source.get(field, "")
                if isinstance(value, (list, dict)):
                    value = _json_cell(value)
                row[field] = _csv_safe(value)
            writer.writerow(row)


def _html_page(title: str, lead: str, stats: list[tuple[str, object]], headers: list[tuple[str, str]], rows: list[dict]) -> str:
    stat_html = "".join(
        f"<div class='stat'><b>{html.escape(str(value))}</b><span>{html.escape(label)}</span></div>"
        for label, value in stats
    )
    header_html = "".join(f"<th>{html.escape(label)}</th>" for _, label in headers)
    body_rows = []
    for row in rows:
        cells = []
        for field, _ in headers:
            value = row.get(field, "")
            if isinstance(value, (list, dict)):
                value = _json_cell(value)
            cells.append(f"<td>{html.escape(str(value)).replace(chr(10), '<br>')}</td>")
        body_rows.append("<tr>" + "".join(cells) + "</tr>")
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(title)}</title>
<style>:root{{--ink:#17201d;--muted:#65716b;--line:#d8dfdb;--paper:#fff;--wash:#f3f6f4;--accent:#176a4a}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--wash);color:var(--ink);font:14px/1.5 system-ui,sans-serif}}
main{{max-width:1600px;margin:auto;padding:24px}}h1{{font-size:26px;margin:0 0 4px}}p{{color:var(--muted)}}
.stats{{display:flex;flex-wrap:wrap;border:1px solid var(--line);background:var(--paper);margin:18px 0}}.stat{{padding:12px 18px;border-right:1px solid var(--line)}}.stat b,.stat span{{display:block}}
.table{{overflow:auto;border:1px solid var(--line)}}table{{border-collapse:collapse;min-width:100%;background:var(--paper);font-size:12px}}th,td{{padding:8px;border:1px solid var(--line);text-align:left;vertical-align:top}}th{{background:#edf2ef;position:sticky;top:0}}td{{max-width:360px;overflow-wrap:anywhere}}</style></head>
<body><main><h1>{html.escape(title)}</h1><p>{html.escape(lead)}</p><div class="stats">{stat_html}</div>
<div class="table"><table><thead><tr>{header_html}</tr></thead><tbody>{''.join(body_rows)}</tbody></table></div></main></body></html>\n"""


def _entity_records(report: dict) -> list[dict]:
    records = []
    for row in report["confirmedMappings"]:
        risk_status = (
            "PROPOSED_REUSE_EXISTING" if row["proposed_reuse_existing_entity"]
            else "PROPOSED_NEW_ENTITY_CANDIDATE"
        )
        records.append({
            "question_id": row["question_id"],
            "review_ids": row["review_ids"],
            "original_name": row["original_name"],
            "polluted_employer_entity_ids": row["current_employer_entity_ids"],
            "canonical_company_name": row["canonical_company_name"],
            "group_or_legal_entity": row["group_or_legal_entity"],
            "recruiting_organization": row["recruiting_organization"],
            "job_display_subject": row["job_display_subject"],
            "organization_type": row["organization_type"],
            "enterprise_nature": row["enterprise_nature"],
            "proposed_new_entity": row["proposed_new_entity"],
            "proposed_reuse_existing_entity": row["proposed_reuse_existing_entity"],
            "candidate_existing_entity_ids": row["candidate_existing_entity_ids"],
            "entity_match_basis": row["entity_match_basis"],
            "affected_job_count": row["affected_job_count"],
            "affected_source_record_count": row["affected_source_record_count"],
            "legal_signing_entity_status": row["legal_signing_entity_status"],
            "risk_status": risk_status,
            "relationship_note": row["relationship_note"],
            "implementation_guidance": row["implementation_guidance"],
            "proposed_only": True,
            "database_write_executed": False,
        })
    return records


def _conflict_report(report: dict) -> str:
    warnings = report["validation"]["warnings"]
    uncertain = [item["original_name"] for item in warnings if item["code"] == "SIGNING_LEGAL_ENTITY_REMAINS_SOURCE_SPECIFIC"]
    return f"""# Confirmed mapping conflict and blocker report

状态：`PASSED_FOR_SECOND_STAGE_DRY_RUN`

模式：`PROPOSED_ONLY`

数据库修改量：`0`

## 同名不同主体

无。

## 一个主体对应多个不兼容企业性质

无。

## 现有公司库疑似重复主体

无精确名称多实体冲突。候选复用仅使用上一阶段报告中的精确 canonical name；未使用模糊匹配。

## review_id lineage 缺失

无。{report['summary']['matched_unique_review_id_count']} 个唯一 review_id 均已追溯到上一阶段 dry-run。

## 多公司页面冲突

无。

## 岗位归属冲突

无。每条 source record 仅对应一个推荐规范主体。

## 无法确定具体签约法人的记录

{chr(10).join('- ' + name + '：具体签约法人继续由来源证据决定，不由集团映射覆盖。' for name in uncertain) if uncertain else '无。'}

## 需要用户再次确认的问题

无阻塞项。上述来源级签约法人提示不改变本次 42 条已确认语义映射，但正式写入前必须保留来源证据并逐岗位执行门禁。
"""


def _schema_gap_report(report: dict) -> str:
    return f"""# Confirmed mapping schema gap report

状态：只读差距说明；不包含 DDL 或 migration。数据库修改量：0。

## 当前 schema 无法无损表达的内容

- 推荐规范主体与岗位展示主体目前没有稳定的独立字段边界，无法同时支持公司聚合和招聘组织原名展示。
- 集团展示名、法律主体、招聘组织、研究院、中心、分行和业务集团缺少类型化节点及显式关系。
- `employer_entity` 不能表达“规范公司主体 -> 中间组织 -> 招聘组织”的多层路径，例如国家电网 -> 南瑞集团 -> 国网电科院。
- 企业性质缺少只绑定推荐规范主体、并由确认批次和证据约束的写入边界。
- 岗位到招聘组织的映射缺少独立于公司聚合主体的可审计关系。
- 当前表结构缺少确认表 SHA-256、原始人工核实文件 SHA-256、review_id、source/fusion/canonical/root lineage 的统一批次记录。
- 缺少 append-only 的映射历史，无法按本次 {report['summary']['input_row_count']} 条确认映射精确回滚。

## 本轮边界

本报告只描述缺口；未生成可执行 DDL，未应用 migration，未修改任何实体或岗位关系。
"""


def _rollback_preview(report: dict) -> str:
    return f"""# Confirmed mapping rollback scope preview

本次 dry-run 修改数据库行数：0，无需回滚。

## 未来正式写入前的备份范围

- `employer_entities`、employer alias/quality/evidence 相关表。
- `raw_job_source_record`、`source_record_current_identities`。
- `fusion_canonical_jobs`、`jobs`、`job_openings` 及岗位到 employer 的当前关联。
- `company_field_evidence`、`company_public_summaries` 及由公司映射重建的公开投影。
- 最终 migration 引入的确认批次、招聘组织、主体关系和映射历史表。

## 按核实批次回滚

1. 以确认表 SHA-256 `{report['provenance']['confirmed_mapping_input']['sha256']}` 作为批次不可变输入标识。
2. 在写入前保存每条 review_id、source record、fusion/canonical/root job 的原 employer 映射。
3. 回滚时只恢复该批次记录的原映射；新建主体仅在无历史引用时停用，不删除实体或证据。
4. 恢复 23 家污染实体与岗位的原关联后重建公司和岗位公开投影。

## Source evidence 完整性验证

- 写入前后逐项比对 source URL、raw source record、Frozen、用户原备注及其摘要哈希。
- 校验 source record -> fusion canonical -> canonical job -> root job 链条数量与标识不变。
- 任一证据缺失、计数变化或跨批次引用变化均触发事务回滚。
"""


def write_confirmed_mapping_outputs(report: dict, output_dir: Path) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "summary_json": output_dir / "confirmed-mapping-import-summary.json",
        "summary_csv": output_dir / "confirmed-mapping-import-summary.csv",
        "summary_html": output_dir / "confirmed-mapping-import-summary.html",
        "entities_json": output_dir / "proposed-company-entity-changes.json",
        "entities_csv": output_dir / "proposed-company-entity-changes.csv",
        "entities_html": output_dir / "proposed-company-entity-changes.html",
        "jobs_json": output_dir / "proposed-job-organization-remapping.json",
        "jobs_csv": output_dir / "proposed-job-organization-remapping.csv",
        "jobs_html": output_dir / "proposed-job-organization-remapping.html",
        "conflicts": output_dir / "conflict-and-blocker-report.md",
        "schema_gaps": output_dir / "schema-gap-report.md",
        "rollback": output_dir / "rollback-scope-preview.md",
    }
    _write_json(report, paths["summary_json"])

    summary_fields = [
        "input_row_number", "question_id", "original_name", "review_ids",
        "review_status", "canonical_company_name", "group_or_legal_entity",
        "recruiting_organization", "job_display_subject", "organization_type",
        "enterprise_nature", "confidence", "lineage_match_status",
        "affected_job_count", "affected_source_record_count", "current_employer_entity_ids",
    ]
    _write_csv_rows(paths["summary_csv"], summary_fields, report["confirmedMappings"])
    paths["summary_html"].write_text(_html_page(
        "JobRadar 已确认映射导入核验",
        f"输入 SHA-256：{report['provenance']['confirmed_mapping_input']['sha256']}；只读 dry-run；数据库修改 0。",
        [
            ("输入行", report["summary"]["input_row_count"]),
            ("CONFIRMED", report["summary"]["confirmed_count"]),
            ("lineage 匹配", report["summary"]["lineage_matched_row_count"]),
            ("冲突", report["summary"]["conflict_record_count"]),
            ("数据库修改", 0),
        ],
        [
            ("question_id", "问题"), ("original_name", "原始名称"),
            ("review_ids", "review_id"), ("canonical_company_name", "推荐规范主体"),
            ("recruiting_organization", "招聘组织"), ("enterprise_nature", "企业性质"),
            ("lineage_match_status", "lineage"),
        ],
        report["confirmedMappings"],
    ), encoding="utf-8")

    entities = _entity_records(report)
    entity_payload = {
        "schemaVersion": "jobradar.proposed-company-entity-changes/v1",
        "generatedAt": report["generatedAt"],
        "mode": "PROPOSED_ONLY",
        "databaseModifiedCount": 0,
        "provenance": report["provenance"],
        "summary": {
            "record_count": len(entities),
            "proposed_reuse_count": sum(item["proposed_reuse_existing_entity"] for item in entities),
            "proposed_new_candidate_count": sum(item["proposed_new_entity"] for item in entities),
            "executed_count": 0,
        },
        "records": entities,
    }
    _write_json(entity_payload, paths["entities_json"])
    entity_fields = [
        "question_id", "review_ids", "original_name", "polluted_employer_entity_ids",
        "canonical_company_name", "group_or_legal_entity", "recruiting_organization",
        "job_display_subject", "organization_type", "enterprise_nature",
        "proposed_new_entity", "proposed_reuse_existing_entity",
        "candidate_existing_entity_ids", "entity_match_basis", "affected_job_count",
        "affected_source_record_count", "legal_signing_entity_status", "risk_status",
        "relationship_note", "implementation_guidance", "proposed_only",
    ]
    _write_csv_rows(paths["entities_csv"], entity_fields, entities)
    paths["entities_html"].write_text(_html_page(
        "JobRadar proposed company entity changes",
        "所有记录均为 proposed-only；无实体创建、复用、拆分、合并或名称覆盖被执行。",
        [
            ("映射", len(entities)),
            ("精确复用候选", entity_payload["summary"]["proposed_reuse_count"]),
            ("新主体候选", entity_payload["summary"]["proposed_new_candidate_count"]),
            ("已执行", 0),
        ],
        [
            ("original_name", "原始名称"), ("polluted_employer_entity_ids", "原污染实体"),
            ("canonical_company_name", "推荐规范主体"), ("group_or_legal_entity", "集团/法律主体"),
            ("recruiting_organization", "招聘组织"), ("enterprise_nature", "企业性质"),
            ("candidate_existing_entity_ids", "候选 entity_id"), ("entity_match_basis", "匹配依据"),
            ("affected_job_count", "岗位数"), ("affected_source_record_count", "source 数"),
            ("risk_status", "风险状态"),
        ],
        entities,
    ), encoding="utf-8")

    job_payload = {
        "schemaVersion": "jobradar.proposed-job-organization-remapping/v1",
        "generatedAt": report["generatedAt"],
        "mode": "PROPOSED_ONLY",
        "databaseModifiedCount": 0,
        "provenance": report["provenance"],
        "summary": {
            "record_count": len(report["jobRemappings"]),
            "source_record_count": report["summary"]["source_record_count"],
            "canonical_job_count": report["summary"]["canonical_job_count"],
            "executed_count": 0,
        },
        "records": report["jobRemappings"],
    }
    _write_json(job_payload, paths["jobs_json"])
    job_fields = [
        "question_id", "review_id", "candidate_id", "original_name", "source_id",
        "source_row_number", "source_record_id", "raw_record_id", "fusion_canonical_job_id",
        "fusion_lineage_status",
        "canonical_job_id", "root_job_id", "job_title", "current_employer_entity_ids",
        "canonical_company_name", "group_or_legal_entity", "recruiting_organization",
        "job_display_subject", "enterprise_nature", "verification_url", "proposed_only",
    ]
    _write_csv_rows(paths["jobs_csv"], job_fields, report["jobRemappings"])
    paths["jobs_html"].write_text(_html_page(
        "JobRadar proposed job organization remapping",
        "逐条保留 source record -> fusion canonical -> canonical job -> root job -> 推荐规范主体 -> 招聘组织/岗位展示主体。",
        [("岗位映射", len(report["jobRemappings"])), ("source records", report["summary"]["source_record_count"]), ("已执行", 0)],
        [
            ("review_id", "review_id"), ("source_record_id", "source record"),
            ("fusion_canonical_job_id", "fusion canonical"), ("canonical_job_id", "canonical job"),
            ("root_job_id", "root job"), ("canonical_company_name", "推荐规范主体"),
            ("recruiting_organization", "招聘组织"), ("job_display_subject", "岗位展示主体"),
        ],
        report["jobRemappings"],
    ), encoding="utf-8")

    paths["conflicts"].write_text(_conflict_report(report), encoding="utf-8")
    paths["schema_gaps"].write_text(_schema_gap_report(report), encoding="utf-8")
    paths["rollback"].write_text(_rollback_preview(report), encoding="utf-8")
    return paths


def run_confirmed_mapping_dry_run(
    input_path: Path,
    prior_dry_run_path: Path,
    prior_hierarchy_path: Path,
    original_manual_input_path: Path,
    output_dir: Path,
) -> tuple[dict, dict[str, Path]]:
    required_files = [input_path, prior_dry_run_path, prior_hierarchy_path, original_manual_input_path]
    missing = [str(path) for path in required_files if not path.is_file()]
    if missing:
        raise FileNotFoundError("required lineage file(s) missing: " + ", ".join(missing))

    mapping_rows, policy_rows, workbook_metadata = read_confirmed_workbook(input_path)
    provenance = {
        "confirmed_mapping_input": {
            "path": str(input_path.resolve()),
            "sha256": sha256_file(input_path),
            "size_bytes": input_path.stat().st_size,
            **workbook_metadata,
        },
        "prior_manual_verification_dry_run": {
            "path": str(prior_dry_run_path.resolve()),
            "sha256": sha256_file(prior_dry_run_path),
        },
        "prior_organization_hierarchy_review": {
            "path": str(prior_hierarchy_path.resolve()),
            "sha256": sha256_file(prior_hierarchy_path),
        },
        "original_manual_input": {
            "path": str(original_manual_input_path.resolve()),
            "sha256": sha256_file(original_manual_input_path),
            "size_bytes": original_manual_input_path.stat().st_size,
        },
    }
    report = build_confirmed_mapping_dry_run(
        mapping_rows,
        policy_rows,
        _load_json(prior_dry_run_path),
        _load_json(prior_hierarchy_path),
        provenance,
    )
    return report, write_confirmed_mapping_outputs(report, output_dir)
