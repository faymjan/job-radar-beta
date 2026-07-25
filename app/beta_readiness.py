# -*- coding: utf-8 -*-
"""Audits and reports used to close the public beta readiness gate.

This module is read-only with respect to production job entities. It writes
CSV/Markdown reports only and can be re-run after every client synchronization.
"""
from __future__ import annotations

import csv
import json
import os
from collections import Counter, defaultdict

import config
import store
import hybrid_jobs


REASONS = (
    "DUPLICATE_CONFIRMED", "POSSIBLE_DUPLICATE", "COMPANY_MAPPING_MISSING",
    "JOB_SPLIT_MISSING", "FIELD_INCOMPLETE", "ELIGIBILITY_UNKNOWN",
    "SOURCE_STATUS_UNKNOWN", "URL_MISSING", "CONFIRMED_CLOSED",
    "PARSER_ERROR", "IMPORT_ERROR", "OTHER",
)


def _write_csv(path, fieldnames, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    return path


def _source_name(source_id):
    for item in config.SOURCES:
        if item.get("id") == source_id:
            return item.get("name") or source_id
    return source_id


def _sets(c):
    direct = {
        row["job_id"] for row in c.execute(
            """SELECT j.job_id FROM jobs j
               WHERE NOT EXISTS (
                 SELECT 1 FROM job_openings o
                  WHERE o.parent_job_id=j.job_id
                    AND o.review_status IN ('structured','verified')
                    AND TRIM(COALESCE(o.position,''))<>''
               )
               AND (is_single_position(j.position)=1
                    OR j.data_quality='verified_public_platform_single_job'
                    OR is_explicit_multi_position_scope(j.position)=1)"""
        ).fetchall()
    }
    parents_with_children = {
        row["parent_job_id"] for row in c.execute(
            """SELECT DISTINCT parent_job_id FROM job_openings
               WHERE review_status IN ('structured','verified')
                 AND TRIM(COALESCE(position,''))<>''"""
        ).fetchall()
    }
    canonical = defaultdict(list)
    for row in c.execute(
        """SELECT fc.production_job_id,fc.canonical_job_id,
                  COALESCE(fsr.match_type,'NO_MATCH') AS match_type
             FROM fusion_canonical_jobs fc
             LEFT JOIN fusion_source_job_record fsr
               ON fsr.canonical_job_id=fc.canonical_job_id"""
    ).fetchall():
        if row["production_job_id"] and row["match_type"] in hybrid_jobs.CONFIRMED_MATCHES:
            canonical[row["production_job_id"]].append(row["canonical_job_id"])
    possible = {
        row["raw_record_id"] for row in c.execute(
            "SELECT raw_record_id FROM fusion_source_job_record WHERE match_type='POSSIBLE_MATCH'"
        ).fetchall()
    }
    return direct, parents_with_children, canonical, possible


def _eligibility_status(c, job_id):
    try:
        row = c.execute(
            """SELECT audience_type FROM job_graduate_eligibility
               WHERE job_id=?""", (job_id,)
        ).fetchone()
    except Exception:
        return ""
    return str(row["audience_type"] or "") if row else ""


def _reason(row, visible, canonical_ids, possible, eligibility):
    if visible:
        return ""
    status = str(row["deadline_status"] or "UNKNOWN")
    if status in ("EXPIRED", "OFFICIAL_CLOSED"):
        return "CONFIRMED_CLOSED"
    if row["raw_record_id"] in possible:
        return "POSSIBLE_DUPLICATE"
    if not str(row["company"] or "").strip():
        return "COMPANY_MAPPING_MISSING"
    if not str(row["position"] or "").strip():
        return "JOB_SPLIT_MISSING"
    if not str(row["apply_url"] or "").strip():
        return "URL_MISSING"
    if eligibility in ("UNCERTAIN", "UNKNOWN"):
        return "ELIGIBILITY_UNKNOWN"
    if not canonical_ids:
        return "JOB_SPLIT_MISSING"
    return "OTHER"


def audit_sources(report_dir=None):
    root = report_dir or os.path.join(config.PROJECT_DIR, "reports")
    os.makedirs(root, exist_ok=True)
    c = store.conn()
    direct, child_parents, canonical, possible = _sets(c)
    raw_lookup = {}
    for raw_row in c.execute(
        """SELECT rr.raw_record_id,rr.source_id,rr.raw_payload
             FROM raw_job_source_record rr"""
    ).fetchall():
        try:
            payload = json.loads(raw_row["raw_payload"] or "{}")
        except Exception:
            payload = {}
        job_id = str(payload.get("job_id") or "")
        if job_id:
            raw_lookup[(raw_row["source_id"], job_id)] = raw_row["raw_record_id"]
    rows = c.execute(
        """SELECT r.source_id,r.job_id,r.company,r.position,r.location,r.apply_url,
                  r.import_batch_id,r.source_filename,r.source_row_number,r.imported_at,
                  r.provenance_quality,j.company AS job_company,j.position AS job_position,
                  j.location AS job_location,j.deadline_status,j.requirements,
                  j.sources,j.data_quality
             FROM job_source_records r JOIN jobs j ON j.job_id=r.job_id
            ORDER BY r.source_id,r.source_row_number,r.job_id"""
    ).fetchall()
    report_rows = []
    missing = []
    recovered = []
    pending = []
    status_counts = Counter()
    for db_row in rows:
        row = dict(db_row)
        raw_id = raw_lookup.get((row["source_id"], row["job_id"]), "")
        row["raw_record_id"] = raw_id
        canonical_ids = sorted(set(canonical.get(row["job_id"], [])))
        visible = row["job_id"] in direct or row["job_id"] in child_parents
        eligibility = _eligibility_status(c, row["job_id"])
        reason = _reason(row, visible, canonical_ids, possible, eligibility)
        if canonical_ids:
            visibility = "VISIBLE_CANONICAL" if visible else "CANONICAL_AUDIT_ONLY"
        elif visible:
            visibility = "VISIBLE_LEGACY"
        else:
            visibility = "NOT_VISIBLE_AUDIT_ONLY"
        source_record = {
            "source_id": row["source_id"],
            "source_name": _source_name(row["source_id"]),
            "batch_id": row["import_batch_id"] or "",
            "row_number": row["source_row_number"] or "",
            "raw_company_name": row["company"] or row["job_company"] or "",
            "raw_job_title": row["position"] or row["job_position"] or "",
            "raw_location": row["location"] or row["job_location"] or "",
            "raw_url": row["apply_url"] or "",
            "current_mapping_status": "CANONICAL_CONFIRMED" if canonical_ids else "LEGACY",
            "current_job_id": row["job_id"],
            "canonical_job_id": ";".join(canonical_ids),
            "visibility_status": visibility,
            "not_visible_reason": reason,
            "recommended_action": (
                "继续展示并保留来源证据" if visible
                else ("补充岗位拆分或公开入口" if reason == "JOB_SPLIT_MISSING"
                      else "进入补全/人工审核队列")
            ),
        }
        report_rows.append(source_record)
        status_counts[visibility] += 1
        if not visible:
            missing.append(source_record)
        else:
            recovered.append(source_record)
        fields_missing = [
            key for key, value in (
                ("company", row["company"] or row["job_company"]),
                ("position", row["position"] or row["job_position"]),
                ("location", row["location"] or row["job_location"]),
                ("requirements", row["requirements"]),
                ("apply_url", row["apply_url"]),
            ) if not str(value or "").strip()
        ]
        if fields_missing or eligibility in ("UNCERTAIN", "UNKNOWN", ""):
            pending.append({
                **source_record,
                "missing_fields": ",".join(fields_missing),
                "eligibility_status": eligibility or "UNKNOWN",
            })
    c.close()

    visibility_path = _write_csv(
        os.path.join(root, "job_visibility_reconciliation.csv"),
        ["source_id", "source_name", "batch_id", "row_number", "raw_company_name",
         "raw_job_title", "raw_location", "raw_url", "current_mapping_status",
         "current_job_id", "canonical_job_id", "visibility_status",
         "not_visible_reason", "recommended_action"],
        report_rows,
    )
    missing_path = _write_csv(
        os.path.join(root, "missing_visible_jobs.csv"),
        list(report_rows[0].keys()) if report_rows else [
            "source_id", "source_name", "batch_id", "row_number",
            "raw_company_name", "raw_job_title", "raw_location", "raw_url",
            "current_mapping_status", "current_job_id", "canonical_job_id",
            "visibility_status", "not_visible_reason", "recommended_action"],
        missing,
    )
    recovered_path = _write_csv(
        os.path.join(root, "recovered_jobs.csv"),
        list(report_rows[0].keys()) if report_rows else [],
        recovered,
    )
    pending_path = _write_csv(
        os.path.join(root, "jobs_pending_enrichment.csv"),
        (list(pending[0].keys()) if pending else list(report_rows[0].keys()) + [
            "missing_fields", "eligibility_status"]) if report_rows else [],
        pending,
    )
    source_count = len(report_rows)
    represented = sum(
        1 for row in report_rows
        if row["current_job_id"] or row["canonical_job_id"]
    )
    catalog = store.get_job_catalog_stats()
    result = {
        "sourceRecords": source_count,
        "representedSourceRecords": represented,
        "activeSourceCoverageRate": round(represented / max(1, source_count) * 100, 2),
        "statusCounts": dict(status_counts),
        "missing": len(missing),
        "pendingEnrichment": len(pending),
        "catalog": catalog,
        "paths": {
            "visibility": visibility_path, "missing": missing_path,
            "recovered": recovered_path, "pending": pending_path,
        },
    }
    comparison = hybrid_jobs.comparison({}, page_size=200)
    hybrid_path = _write_csv(
        os.path.join(root, "hybrid_read_comparison.csv"),
        ["metric", "value"],
        [{"metric": key, "value": json.dumps(value, ensure_ascii=False)
          if isinstance(value, (list, dict)) else value
         } for key, value in comparison.items()],
    )
    result["hybridComparison"] = comparison
    result["paths"]["hybrid"] = hybrid_path
    _write_reconciliation_doc(root, result)
    return result


def _write_reconciliation_doc(root, result):
    catalog = result["catalog"]
    lines = [
        "# 数据数量与可见性口径核对",
        "",
        "本报告由 `python app/job_radar.py beta-audit` 只读生成；不会改写生产岗位或来源。",
        "",
        "| 数据层 | 数量 | 口径 |",
        "|---|---:|---|",
        f"| `jobs` 生产岗位实体 | {catalog['recruitmentRecords']} | 现有岗位主键实体，不等同于前端独立岗位 |",
        f"| `job_openings` 拆分岗位 | {catalog['splitJobs']} | 已结构化/核验的子岗位记录 |",
        f"| `job_source_records` 来源记录 | {catalog['sourceRecords']} | 10 个表格的来源证据，可多条指向同一岗位 |",
        f"| 当前机会查询可见行 | {catalog['visibleRows']} | 直接单岗位 + 拆分岗位 + 明确岗位范围 |",
        f"| 当前有效机会查询行 | {catalog['activeVisibleRows']} | 排除已确认关闭/过期的机会行 |",
        f"| 旁路 `fusion_canonical_jobs` | {result.get('canonicalJobs', '见融合报告')} | 不改变生产主键的资产层 |",
        "",
        "此前页面曾显示 16,841；该数字不再由当前 `search_job_opportunities` 查询产生，属于旧页面/旧筛选口径快照。当前统一查询口径为报告中的 visibleRows，差异应以本报告生成时间和 SQL 结果为准。",
        "",
        "## 来源覆盖",
        "",
        f"- 有效来源记录：{result['sourceRecords']}",
        f"- 已关联生产岗位或 canonical 资产：{result['representedSourceRecords']}",
        f"- `active_source_coverage_rate`：{result['activeSourceCoverageRate']}%",
        f"- 未展示来源记录：{result['missing']}（均在 `missing_visible_jobs.csv` 中列出原因）",
        "",
        "来源记录不会因为重复、字段缺失、资格未知或官方来源失败而删除。确认重复只减少前端重复展示，可能重复继续分别保留。",
    ]
    with open(os.path.join(root, "DATA_COUNT_RECONCILIATION.md"), "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")


def generate(report_dir=None):
    return audit_sources(report_dir)
