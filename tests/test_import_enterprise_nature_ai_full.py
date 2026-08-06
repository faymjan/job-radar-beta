#!/usr/bin/env python3

import importlib.util
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "scripts" / "import_enterprise_nature_ai_full.py"
SPEC = importlib.util.spec_from_file_location("enterprise_nature_ai_full", MODULE_PATH)
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)


def row(employer_id, nature="民营企业", confidence="HIGH",
        method="外部检索确认", handling="直接采用"):
    return {
        "_row_number": 2,
        "canonical_employer_id": employer_id,
        "建议企业性质": nature,
        "置信度": confidence,
        "判定方式": method,
        "判定依据": "官方证据",
        "证据链接": "https://example.com/evidence",
        "规范主体建议": "示例公司",
        "母集团建议": "示例集团",
        "原队列": "PENDING_REVIEW",
        "处理建议": handling,
    }


def database(status="PENDING_REVIEW", nature=None):
    return {
        "canonical_name": "示例公司",
        "enterprise_nature": nature,
        "enterprise_nature_status": status,
        "enterprise_nature_source_type": None,
        "enterprise_nature_evidence_id": None,
        "enterprise_nature_review_batch_id": None,
        "enterprise_nature_conflict_reason": None,
    }


def test_status_mapping_is_conservative_and_never_manual():
    assert module.mapped_status(row("co_1")) == "SAFE_NORMALIZED"
    assert module.mapped_status(row(
        "co_1", method="全量分类模型")) == "CONDITIONAL_NORMALIZED"
    assert module.mapped_status(row(
        "co_1", confidence="MEDIUM")) == "CONDITIONAL_NORMALIZED"
    assert module.mapped_status(row(
        "co_1", method="原实体类型映射")) == "SAFE_NORMALIZED"


def test_manual_identification_is_skipped_and_stays_pending():
    manual = row("co_1", nature="", confidence="", method="无法识别", handling="人工识别")
    plan = module.plan_import([manual], {"co_1": database()})
    assert plan["planned_updates"] == 0
    assert len(plan["pending_manual"]) == 1


def test_manual_identification_still_requires_an_existing_pending_id():
    manual = row("co_1", nature="", confidence="", method="无法识别", handling="人工识别")
    missing = module.plan_import([manual], {})
    explicit = module.plan_import(
        [manual], {"co_1": database("SAFE_NORMALIZED", "民营企业")})
    assert missing["database_missing_ids"] == ["co_1"]
    assert explicit["invalid_current_state"] == ["co_1"]


def test_manual_confirmed_is_protected_and_conflict_is_blocking():
    same = module.plan_import(
        [row("co_1", nature="央企")], {"co_1": database("MANUAL_CONFIRMED", "央企")})
    conflict = module.plan_import(
        [row("co_1", nature="民营企业")],
        {"co_1": database("MANUAL_CONFIRMED", "央企")},
    )
    assert same["planned_updates"] == 0
    assert same["manual_confirmed_same"] == ["co_1"]
    assert not module.plan_blockers(same)
    assert conflict["manual_confirmed_conflicts"] == ["co_1"]
    assert module.plan_blockers(conflict) == ["manual_confirmed_conflicts: 1"]


def test_existing_explicit_same_is_noop_and_conflict_is_blocking():
    same = module.plan_import(
        [row("co_1")], {"co_1": database("SAFE_NORMALIZED", "民营企业")})
    conflict = module.plan_import(
        [row("co_1")], {"co_1": database("SAFE_NORMALIZED", "央企")})
    assert same["planned_updates"] == 0
    assert same["existing_explicit_same"] == ["co_1"]
    assert conflict["existing_explicit_conflicts"] == ["co_1"]


def test_plan_is_exact_id_only_and_fingerprint_is_stable():
    rows = [row("co_2", confidence="LOW"), row("co_1")]
    database_rows = {"co_1": database(), "co_2": database("INVALID_SOURCE_ONLY")}
    first = module.plan_import(rows, database_rows)
    second = module.plan_import(list(reversed(rows)), database_rows)
    assert [item["canonical_employer_id"] for item in first["planned"]] == ["co_1", "co_2"]
    assert first["plan_sha256"] == second["plan_sha256"]
    assert first["planned_updates"] == 2


def test_invalid_enum_duplicate_and_populated_manual_are_rejected():
    rows = [
        row("co_1", nature="非法枚举"),
        row("co_1", nature="央企", handling="人工识别", method="无法识别"),
    ]
    result = module.validate_input(rows)
    assert not result["ok"]
    assert result["duplicate_id_count"] == 1
    assert any("invalid/missing 建议企业性质" in error for error in result["errors"])
    assert any("人工识别 row must not contain 建议企业性质" in error for error in result["errors"])


if __name__ == "__main__":
    test_status_mapping_is_conservative_and_never_manual()
    test_manual_identification_is_skipped_and_stays_pending()
    test_manual_identification_still_requires_an_existing_pending_id()
    test_manual_confirmed_is_protected_and_conflict_is_blocking()
    test_existing_explicit_same_is_noop_and_conflict_is_blocking()
    test_plan_is_exact_id_only_and_fingerprint_is_stable()
    test_invalid_enum_duplicate_and_populated_manual_are_rejected()
    print("enterprise nature AI full import tests: ok")
