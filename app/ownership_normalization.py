"""Strict proposed-only ownership normalization primitives.

This module reads the GPT-confirmed workbook and resolves in-memory evidence.
It has no database, migration, or SQL-writing API.
"""

from __future__ import annotations

import hashlib
import re
import zipfile
from collections import Counter, defaultdict
from pathlib import Path
import xml.etree.ElementTree as ET


CANONICAL_ENTERPRISE_NATURES = frozenset({
    "央企",
    "地方国企",
    "其他国有企业",
    "民营企业",
    "外商独资",
    "中外合资",
    "其他外资企业",
    "事业单位",
    "政府或公共机构",
    "集体企业",
    "其他",
    "待确认",
})

MAPPING_ACTIONS = frozenset({
    "SAFE_BATCH_MAP",
    "CONDITIONAL_BATCH_MAP",
    "COMPANY_LEVEL_REVIEW",
    "DO_NOT_USE",
})

EXPECTED_ACTION_COUNTS = {
    "SAFE_BATCH_MAP": 6,
    "CONDITIONAL_BATCH_MAP": 15,
    "COMPANY_LEVEL_REVIEW": 13,
    "DO_NOT_USE": 7,
}

REQUIRED_SHEETS = (
    "企业性质语义核实",
    "说明",
    "GPT处理口径",
)

REQUIRED_MAPPING_FIELDS = (
    "raw_ownership_type",
    "normalized_text",
    "company_count",
    "public_job_count",
    "source_record_count",
    "gpt_confirmed_enterprise_nature",
    "gpt_review_note",
    "gpt_mapping_action",
    "gpt_confidence",
    "batch_write_allowed",
    "canonical_rule_basis",
)

FINAL_STATUSES = frozenset({
    "MANUAL_CONFIRMED",
    "SAFE_BATCH_PROPOSED",
    "CONDITIONAL_PROPOSED_NO_CONFLICT",
    "NEEDS_COMPANY_LEVEL_REVIEW",
    "INVALID_SOURCE_VALUE_ONLY",
    "NO_EVIDENCE",
    "BLOCKED_CONFLICT",
})

RECRUITING_ORG_RE = re.compile(
    r"(?:研究院|业务中心|运营中心|营销中心|分公司|分行|总行|频道|学院|事业部|"
    r"业务集团|招聘项目|供应链中心|运营部|经营部)$"
)

SOUTH_FINANCE_SCOPE = {
    "CMV-20260803-052": ("南方财经", "南方财经"),
    "CMV-20260803-079": ("21世纪数字传媒", "21世纪数字传媒"),
    "CMV-20260803-120": ("21世纪经济报道", "21世纪经济报道"),
}
SOUTH_FINANCE_ENTITY_ID = "co_745d3105ebb9315c93"


class OwnershipInputValidationError(ValueError):
    """Raised when the confirmed workbook cannot enter proposed resolution."""

    def __init__(self, validation: dict):
        self.validation = validation
        messages = [item["message"] for item in validation.get("blockers", [])]
        super().__init__("; ".join(messages) or "ownership input validation failed")


def text(value) -> str:
    return str(value if value is not None else "").strip()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _column_index(cell_ref: str) -> int:
    match = re.match(r"[A-Z]+", text(cell_ref).upper())
    value = 0
    for char in match.group(0) if match else "A":
        value = value * 26 + ord(char) - 64
    return value - 1


def read_xlsx_sheets(path: Path) -> dict[str, list[list[str]]]:
    """Read cell values from every worksheet without evaluating or editing it."""
    with zipfile.ZipFile(path) as archive:
        main_ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        rel_ns = {"p": "http://schemas.openxmlformats.org/package/2006/relationships"}
        office_rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
        shared = []
        if "xl/sharedStrings.xml" in archive.namelist():
            root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
            for item in root.findall("m:si", main_ns):
                shared.append("".join(
                    node.text or "" for node in item.iter() if node.tag.endswith("}t")
                ))

        workbook = ET.fromstring(archive.read("xl/workbook.xml"))
        relationships = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        targets = {
            rel.attrib.get("Id"): rel.attrib.get("Target", "")
            for rel in relationships.findall("p:Relationship", rel_ns)
        }
        sheets = {}
        for sheet in workbook.findall("m:sheets/m:sheet", main_ns):
            name = sheet.attrib.get("name", "")
            relationship_id = sheet.attrib.get(f"{{{office_rel}}}id")
            target = targets.get(relationship_id, "").lstrip("/")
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
                matrix.append([
                    values.get(index, "") for index in range(max(values, default=-1) + 1)
                ])
            sheets[name] = matrix
        return sheets


def _numeric(value, field: str, row_number: int, blockers: list[dict]) -> int:
    raw = text(value)
    try:
        number = float(raw)
    except ValueError:
        blockers.append({
            "code": "INVALID_NUMERIC_FIELD",
            "message": f"row {row_number} has invalid {field}: {raw}",
            "row_number": row_number,
            "field": field,
            "value": raw,
        })
        return 0
    if number < 0 or not number.is_integer():
        blockers.append({
            "code": "INVALID_NUMERIC_FIELD",
            "message": f"row {row_number} has non-integer {field}: {raw}",
            "row_number": row_number,
            "field": field,
            "value": raw,
        })
        return 0
    return int(number)


def validate_confirmed_workbook(path: Path) -> tuple[dict, list[dict], dict[str, list[list[str]]]]:
    """Validate the exact 41-row GPT mapping contract and return normalized rows."""
    path = path.expanduser().resolve()
    blockers = []
    if not path.is_file():
        validation = {
            "file_path": str(path),
            "sha256": "",
            "blockers": [{
                "code": "INPUT_NOT_FOUND",
                "message": f"input workbook not found: {path}",
            }],
            "proposed_write_allowed": False,
        }
        raise OwnershipInputValidationError(validation)

    sheets = read_xlsx_sheets(path)
    missing_sheets = [name for name in REQUIRED_SHEETS if name not in sheets]
    if missing_sheets:
        blockers.append({
            "code": "MISSING_REQUIRED_SHEET",
            "message": "missing required sheet(s): " + ", ".join(missing_sheets),
            "missing": missing_sheets,
        })

    matrix = sheets.get("企业性质语义核实", [])
    headers = [text(item) for item in matrix[0]] if matrix else []
    missing_fields = [field for field in REQUIRED_MAPPING_FIELDS if field not in headers]
    if missing_fields:
        blockers.append({
            "code": "MISSING_REQUIRED_FIELD",
            "message": "mapping sheet missing field(s): " + ", ".join(missing_fields),
            "missing": missing_fields,
        })

    rows = []
    if headers:
        for row_number, values in enumerate(matrix[1:], 2):
            row = {
                field: values[index] if index < len(values) else ""
                for index, field in enumerate(headers)
            }
            if not any(text(value) for value in row.values()):
                continue
            row["workbook_row_number"] = row_number
            for field in ("company_count", "public_job_count", "source_record_count"):
                row[field] = _numeric(row.get(field), field, row_number, blockers)
            action = text(row.get("gpt_mapping_action"))
            nature = text(row.get("gpt_confirmed_enterprise_nature"))
            confidence_raw = text(row.get("gpt_confidence"))
            try:
                confidence = float(confidence_raw)
            except ValueError:
                confidence = -1
            row["gpt_confidence"] = confidence
            row["raw_ownership_type"] = text(row.get("raw_ownership_type"))
            row["normalized_text"] = text(row.get("normalized_text"))
            row["gpt_confirmed_enterprise_nature"] = nature
            row["gpt_mapping_action"] = action
            row["batch_write_allowed"] = text(row.get("batch_write_allowed"))
            rows.append(row)

            if not action:
                blockers.append({
                    "code": "EMPTY_MAPPING_ACTION",
                    "message": f"row {row_number} has an empty mapping action",
                    "row_number": row_number,
                })
            elif action not in MAPPING_ACTIONS:
                blockers.append({
                    "code": "UNKNOWN_MAPPING_ACTION",
                    "message": f"row {row_number} has unknown action: {action}",
                    "row_number": row_number,
                    "value": action,
                })
            if nature not in CANONICAL_ENTERPRISE_NATURES:
                blockers.append({
                    "code": "INVALID_CANONICAL_ENUM",
                    "message": f"row {row_number} has invalid canonical nature: {nature}",
                    "row_number": row_number,
                    "value": nature,
                })
            if not 0 <= confidence <= 1:
                blockers.append({
                    "code": "INVALID_CONFIDENCE",
                    "message": f"row {row_number} has invalid confidence: {confidence_raw}",
                    "row_number": row_number,
                    "value": confidence_raw,
                })
            expected_batch = {
                "SAFE_BATCH_MAP": "是",
                "CONDITIONAL_BATCH_MAP": "有条件",
                "COMPANY_LEVEL_REVIEW": "否",
                "DO_NOT_USE": "否",
            }.get(action)
            if expected_batch and row["batch_write_allowed"] != expected_batch:
                blockers.append({
                    "code": "INVALID_BATCH_WRITE_FLAG",
                    "message": (
                        f"row {row_number} action {action} requires "
                        f"batch_write_allowed={expected_batch}"
                    ),
                    "row_number": row_number,
                    "actual": row["batch_write_allowed"],
                })
            if action in {"COMPANY_LEVEL_REVIEW", "DO_NOT_USE"} and nature != "待确认":
                blockers.append({
                    "code": "REVIEW_ACTION_HAS_EXPLICIT_WRITE",
                    "message": f"row {row_number} action {action} must map to 待确认",
                    "row_number": row_number,
                    "value": nature,
                })

    nonempty_count = sum(bool(row["raw_ownership_type"]) for row in rows)
    empty_count = sum(not row["raw_ownership_type"] for row in rows)
    action_counts = dict(sorted(Counter(
        row["gpt_mapping_action"] for row in rows
    ).items()))
    nature_counts = {
        nature: sum(row["gpt_confirmed_enterprise_nature"] == nature for row in rows)
        for nature in sorted(CANONICAL_ENTERPRISE_NATURES)
    }
    duplicate_results = defaultdict(set)
    for row in rows:
        duplicate_results[row["raw_ownership_type"]].add((
            row["gpt_mapping_action"], row["gpt_confirmed_enterprise_nature"]
        ))
    conflicting_raw_values = sorted(
        raw for raw, results in duplicate_results.items() if len(results) > 1
    )
    if conflicting_raw_values:
        blockers.append({
            "code": "CONFLICTING_RAW_VALUE_RESULTS",
            "message": "same raw value has conflicting GPT results",
            "raw_values": conflicting_raw_values,
        })
    if len(rows) != 41 or nonempty_count != 40 or empty_count != 1:
        blockers.append({
            "code": "EXPECTED_ROW_COUNTS_MISMATCH",
            "message": (
                "expected 41 rows (40 non-empty + 1 empty), found "
                f"{len(rows)} ({nonempty_count} non-empty + {empty_count} empty)"
            ),
            "expected": {"rows": 41, "nonempty": 40, "empty": 1},
            "actual": {
                "rows": len(rows), "nonempty": nonempty_count, "empty": empty_count,
            },
        })
    if action_counts != EXPECTED_ACTION_COUNTS:
        blockers.append({
            "code": "EXPECTED_ACTION_COUNTS_MISMATCH",
            "message": "GPT mapping action counts differ from the required 6/15/13/7",
            "expected": EXPECTED_ACTION_COUNTS,
            "actual": action_counts,
        })

    validation = {
        "schema_version": "jobradar.ownership-input-validation/v1",
        "file_path": str(path),
        "sha256": sha256_file(path),
        "sheet_names": list(sheets),
        "required_sheet_names": list(REQUIRED_SHEETS),
        "sheet_row_counts_including_header": {
            name: len(sheets.get(name, [])) for name in REQUIRED_SHEETS
        },
        "mapping_data_row_count": len(rows),
        "field_names": headers,
        "required_mapping_fields": list(REQUIRED_MAPPING_FIELDS),
        "nonempty_raw_value_count": nonempty_count,
        "empty_raw_value_bucket_count": empty_count,
        "mapping_action_counts": action_counts,
        "canonical_nature_counts": nature_counts,
        "empty_confirmed_nature_count": sum(
            not row["gpt_confirmed_enterprise_nature"] for row in rows
        ),
        "invalid_canonical_enum_count": sum(
            row["gpt_confirmed_enterprise_nature"] not in CANONICAL_ENTERPRISE_NATURES
            for row in rows
        ),
        "invalid_canonical_enum_values": sorted({
            row["gpt_confirmed_enterprise_nature"] for row in rows
            if row["gpt_confirmed_enterprise_nature"] not in CANONICAL_ENTERPRISE_NATURES
        }),
        "old_instruction_vocabulary_ignored": [
            "国有企业", "中外合资企业", "合资企业", "股份制企业",
        ],
        "blockers": blockers,
        "proposed_write_allowed": not blockers,
        "database_modified_count": 0,
    }
    if blockers:
        raise OwnershipInputValidationError(validation)
    return validation, rows, sheets


def looks_like_recruiting_organization(name: str) -> bool:
    return bool(RECRUITING_ORG_RE.search(text(name)))


def south_finance_scope_is_exact(in_scope: list[dict], out_of_batch: list[dict]) -> bool:
    """Verify the confirmed three-row South Finance scope without name expansion."""
    if len(in_scope) != 3 or len(out_of_batch) != 7:
        return False
    by_review = {text(row.get("review_id")): row for row in in_scope}
    if set(by_review) != set(SOUTH_FINANCE_SCOPE):
        return False
    for review_id, (original_name, recruiting_org) in SOUTH_FINANCE_SCOPE.items():
        row = by_review[review_id]
        if (
            text(row.get("original_name")) != original_name
            or text(row.get("proposed_canonical_company_name")) != "南方财经"
            or text(row.get("proposed_entity_id")) != SOUTH_FINANCE_ENTITY_ID
            or text(row.get("recruiting_organization")) != recruiting_org
            or text(row.get("job_display_subject")) != recruiting_org
        ):
            return False
    return all(
        text(row.get("scope_status")) == "OUT_OF_CONFIRMED_LINEAGE_NO_WRITE"
        and text(row.get("proposed_action")) == "BLOCKED_FROM_BATCH_UPDATE"
        for row in out_of_batch
    )


def resolve_entity_evidence(
    entity: dict,
    mapping_by_raw: dict[str, dict],
    historical_evidence: list[dict],
    manual_evidence: list[dict] | None = None,
    inherited_manual_evidence: list[dict] | None = None,
    polluted_scope: list[dict] | None = None,
) -> dict:
    """Resolve one existing entity without mutating any input or persistence layer."""
    manual_evidence = manual_evidence or []
    inherited_manual_evidence = inherited_manual_evidence or []
    polluted_scope = polluted_scope or []
    raw_value = text(entity.get("ownership_type"))
    primary_mapping = mapping_by_raw.get(raw_value)
    mapped_evidence = []
    unknown_values = []
    for evidence in historical_evidence:
        raw = text(evidence.get("raw_value"))
        mapping = mapping_by_raw.get(raw)
        if mapping is None:
            if raw:
                unknown_values.append(raw)
            continue
        mapped_evidence.append({
            **evidence,
            "mapping_action": mapping["gpt_mapping_action"],
            "mapped_nature": mapping["gpt_confirmed_enterprise_nature"],
        })

    manual_values = sorted({
        text(item.get("enterprise_nature")) for item in manual_evidence
        if text(item.get("enterprise_nature"))
    })
    inherited_values = sorted({
        text(item.get("enterprise_nature")) for item in inherited_manual_evidence
        if text(item.get("enterprise_nature"))
    })
    historical_explicit = sorted({
        item["mapped_nature"] for item in mapped_evidence
        if item["mapping_action"] in {"SAFE_BATCH_MAP", "CONDITIONAL_BATCH_MAP"}
    })
    review_raw_values = sorted({
        text(item.get("raw_value")) for item in mapped_evidence
        if item["mapping_action"] == "COMPANY_LEVEL_REVIEW"
    })
    invalid_raw_values = sorted({
        text(item.get("raw_value")) for item in mapped_evidence
        if item["mapping_action"] == "DO_NOT_USE"
    })
    reason_codes = []
    conflicts = []

    base = {
        "resolution_status": "NO_EVIDENCE",
        "final_proposed_enterprise_nature": "待确认",
        "decision_source": "NO_USABLE_EVIDENCE",
        "decision_priority": 9,
        "conflict_status": "NONE",
        "write_allowed": False,
        "reason_codes": reason_codes,
        "conflicts": conflicts,
        "primary_mapping_action": (
            primary_mapping.get("gpt_mapping_action") if primary_mapping else ""
        ),
        "primary_mapped_nature": (
            primary_mapping.get("gpt_confirmed_enterprise_nature") if primary_mapping else ""
        ),
        "historical_mapped_natures": historical_explicit,
        "review_raw_values": review_raw_values,
        "invalid_raw_values": invalid_raw_values,
        "unknown_raw_values": sorted(set(unknown_values)),
    }

    if polluted_scope:
        reason_codes.append("POLLUTED_ENTITY_LINEAGE_REQUIRES_SPLIT")
        values = sorted({
            text(item.get("enterprise_nature")) for item in polluted_scope
            if text(item.get("enterprise_nature"))
        })
        conflicts.append({
            "type": "POLLUTED_MULTI_SUBJECT_ENTITY",
            "high_priority_value": "|".join(values),
            "low_priority_value": raw_value,
            "adopted_value": "待确认",
            "reason": "23-entity polluted lineage cannot receive a subject-wide nature",
        })
        return base | {
            "resolution_status": "BLOCKED_CONFLICT",
            "decision_source": "POLLUTED_ENTITY_LINEAGE",
            "decision_priority": 1,
            "conflict_status": "BLOCKED_POLLUTED_ENTITY",
        }

    if len(manual_values) > 1:
        reason_codes.append("CONFLICTING_MANUAL_CONFIRMED_VALUES")
        conflicts.append({
            "type": "MANUAL_CONFIRMATION_CONFLICT",
            "high_priority_value": "|".join(manual_values),
            "low_priority_value": raw_value,
            "adopted_value": "待确认",
            "reason": "one canonical subject has mutually exclusive manual values",
        })
        return base | {
            "resolution_status": "BLOCKED_CONFLICT",
            "decision_source": "CONFLICTING_MANUAL_CONFIRMATIONS",
            "decision_priority": 1,
            "conflict_status": "BLOCKED_MANUAL_CONFLICT",
        }

    if len(manual_values) == 1:
        chosen = manual_values[0]
        for historical in historical_explicit:
            if historical != chosen:
                conflicts.append({
                    "type": "MANUAL_OVERRIDES_HISTORICAL",
                    "high_priority_value": chosen,
                    "low_priority_value": historical,
                    "adopted_value": chosen,
                    "reason": "manual canonical-subject confirmation has higher priority",
                })
        if review_raw_values:
            conflicts.append({
                "type": "MANUAL_OVERRIDES_AMBIGUOUS_RAW_VALUE",
                "high_priority_value": chosen,
                "low_priority_value": "|".join(review_raw_values),
                "adopted_value": chosen,
                "reason": "ambiguous historical value cannot override manual evidence",
            })
        if conflicts:
            reason_codes.append("HIGH_PRIORITY_MANUAL_OVERRIDE_RECORDED")
        return base | {
            "resolution_status": "MANUAL_CONFIRMED",
            "final_proposed_enterprise_nature": chosen,
            "decision_source": "MANUAL_CONFIRMED_42_SUBJECT_TABLE",
            "decision_priority": 2,
            "conflict_status": "HIGH_PRIORITY_OVERRIDE" if conflicts else "NONE",
            "write_allowed": True,
        }

    if len(inherited_values) > 1:
        reason_codes.append("CONFLICTING_INHERITED_MANUAL_VALUES")
        return base | {
            "resolution_status": "BLOCKED_CONFLICT",
            "decision_source": "CONFLICTING_RECRUITING_ORG_INHERITANCE",
            "decision_priority": 2,
            "conflict_status": "BLOCKED_MANUAL_CONFLICT",
        }

    if len(inherited_values) == 1:
        reason_codes.append("RECRUITING_ORG_INHERITS_CANONICAL_SUBJECT")
        return base | {
            "resolution_status": "MANUAL_CONFIRMED",
            "final_proposed_enterprise_nature": inherited_values[0],
            "decision_source": "MANUAL_CONFIRMED_RECRUITING_ORG_INHERITANCE",
            "decision_priority": 2,
            "conflict_status": "BOUNDARY_RESOLVED_NO_DIRECT_WRITE",
            "write_allowed": False,
        }

    if primary_mapping is None:
        if raw_value:
            reason_codes.append("RAW_VALUE_NOT_IN_GPT_MAPPING")
            return base | {
                "resolution_status": "NEEDS_COMPANY_LEVEL_REVIEW",
                "decision_source": "UNMAPPED_PRIMARY_RAW_VALUE",
                "decision_priority": 7,
            }
        reason_codes.append("NO_OWNERSHIP_EVIDENCE")
        return base

    action = primary_mapping["gpt_mapping_action"]
    proposed = primary_mapping["gpt_confirmed_enterprise_nature"]
    if action == "DO_NOT_USE":
        conflicting_secondary = len(historical_explicit) > 1
        if conflicting_secondary:
            reason_codes.extend([
                "INVALID_OR_POLLUTED_PRIMARY_SOURCE_VALUE",
                "MUTUALLY_EXCLUSIVE_SECONDARY_HISTORICAL_VALUES",
            ])
            conflicts.append({
                "type": "SECONDARY_HISTORICAL_EVIDENCE_CONFLICT",
                "high_priority_value": "",
                "low_priority_value": "|".join(historical_explicit),
                "adopted_value": "待确认",
                "reason": "valid secondary values disagree after the primary value was discarded",
            })
            return base | {
                "resolution_status": "BLOCKED_CONFLICT",
                "decision_source": "CONFLICTING_SECONDARY_HISTORICAL_EVIDENCE",
                "decision_priority": 7,
                "conflict_status": "BLOCKED_HISTORICAL_CONFLICT",
            }
        if unknown_values or review_raw_values:
            reason_codes.append("INVALID_OR_POLLUTED_PRIMARY_SOURCE_VALUE")
            if unknown_values:
                reason_codes.append("UNREVIEWED_RELATED_VALUE")
            if review_raw_values:
                reason_codes.append("RELATED_VALUE_REQUIRES_COMPANY_REVIEW")
            return base | {
                "resolution_status": "NEEDS_COMPANY_LEVEL_REVIEW",
                "decision_source": "SECONDARY_EVIDENCE_REQUIRES_REVIEW",
                "decision_priority": 7,
            }
        if len(historical_explicit) == 1:
            reason_codes.extend([
                "INVALID_OR_POLLUTED_PRIMARY_SOURCE_VALUE",
                "VALID_SECONDARY_EVIDENCE_REQUIRES_COMPANY_CONFIRMATION",
            ])
            return base | {
                "resolution_status": "NEEDS_COMPANY_LEVEL_REVIEW",
                "decision_source": "SECONDARY_EVIDENCE_REQUIRES_COMPANY_CONFIRMATION",
                "decision_priority": 7,
            }
        reason_codes.append("INVALID_OR_POLLUTED_PRIMARY_SOURCE_VALUE")
        return base | {
            "resolution_status": "INVALID_SOURCE_VALUE_ONLY",
            "decision_source": "DO_NOT_USE",
            "decision_priority": 8,
        }
    if action == "COMPANY_LEVEL_REVIEW":
        reason_codes.append("PRIMARY_VALUE_REQUIRES_COMPANY_REVIEW")
        return base | {
            "resolution_status": "NEEDS_COMPANY_LEVEL_REVIEW",
            "decision_source": "COMPANY_LEVEL_REVIEW",
            "decision_priority": 7,
        }
    if unknown_values:
        reason_codes.append("UNREVIEWED_RELATED_VALUE")
    if review_raw_values:
        reason_codes.append("RELATED_VALUE_REQUIRES_COMPANY_REVIEW")
    conflicting_natures = [value for value in historical_explicit if value != proposed]
    if conflicting_natures:
        reason_codes.append("MUTUALLY_EXCLUSIVE_HISTORICAL_VALUES")
        conflicts.append({
            "type": "HISTORICAL_EVIDENCE_CONFLICT",
            "high_priority_value": "",
            "low_priority_value": "|".join(sorted({proposed, *conflicting_natures})),
            "adopted_value": "待确认",
            "reason": "same employer entity has mutually exclusive mapped evidence",
        })
        return base | {
            "resolution_status": "BLOCKED_CONFLICT",
            "decision_source": "CONFLICTING_HISTORICAL_EVIDENCE",
            "decision_priority": 7,
            "conflict_status": "BLOCKED_HISTORICAL_CONFLICT",
        }
    if unknown_values or review_raw_values:
        return base | {
            "resolution_status": "NEEDS_COMPANY_LEVEL_REVIEW",
            "decision_source": "RELATED_EVIDENCE_REQUIRES_REVIEW",
            "decision_priority": 7,
        }
    if text(entity.get("parent_employer_id")) or looks_like_recruiting_organization(
        entity.get("canonical_name", "")
    ):
        reason_codes.append("CANONICAL_COMPANY_SUBJECT_NOT_CONFIRMED")
        return base | {
            "resolution_status": "NEEDS_COMPANY_LEVEL_REVIEW",
            "decision_source": "RECRUITING_ORGANIZATION_BOUNDARY",
            "decision_priority": 7,
        }
    if action == "SAFE_BATCH_MAP":
        return base | {
            "resolution_status": "SAFE_BATCH_PROPOSED",
            "final_proposed_enterprise_nature": proposed,
            "decision_source": "SAFE_BATCH_MAP",
            "decision_priority": 5,
            "write_allowed": True,
        }
    return base | {
        "resolution_status": "CONDITIONAL_PROPOSED_NO_CONFLICT",
        "final_proposed_enterprise_nature": proposed,
        "decision_source": "CONDITIONAL_BATCH_MAP_NO_CONFLICT",
        "decision_priority": 6,
        "write_allowed": True,
    }
