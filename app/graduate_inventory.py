# -*- coding: utf-8 -*-
"""Generate the phase-one employer/source/graduate baseline reports."""
import csv
import json
import os

import config
import graduate_data
import store


def _write_csv(path, fieldnames, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def generate(output_dir=None):
    output_dir = output_dir or os.path.join(config.PROJECT_DIR, "reports")
    graduate_data.seed_employers()
    graduate_data.seed_source_mappings()
    c = store.conn()
    employer_rows = [dict(row) for row in c.execute(
        """SELECT e.*,a.identity_status,a.official_source_status,a.detected_ats_type,
                  a.best_evidence_url,a.recruitment_record_count,a.current_open_job_count,
                  COALESCE(x.fresh_jobs,0) fresh_jobs,
                  COALESCE(x.previous_jobs,0) previous_jobs,
                  COALESCE(x.both_jobs,0) both_jobs,
                  COALESCE(x.uncertain_jobs,0) uncertain_jobs
             FROM employer_entities e
             LEFT JOIN company_source_assets a ON a.company_id=e.employer_id
             LEFT JOIN (
               SELECT company_key(j.company) employer_id,
                 SUM(CASE WHEN g.audience_type='FRESH_GRADUATE_ONLY' THEN 1 ELSE 0 END) fresh_jobs,
                 SUM(CASE WHEN g.audience_type='PREVIOUS_GRADUATE_ONLY' THEN 1 ELSE 0 END) previous_jobs,
                 SUM(CASE WHEN g.audience_type IN ('FRESH_AND_PREVIOUS','GRADUATE_YEAR_RANGE',
                     'GRADUATE_UNRESTRICTED') THEN 1 ELSE 0 END) both_jobs,
                 SUM(CASE WHEN g.audience_type='UNCERTAIN' OR g.audience_type IS NULL THEN 1 ELSE 0 END) uncertain_jobs
               FROM jobs j LEFT JOIN job_graduate_eligibility g ON g.job_id=j.job_id
               WHERE COALESCE(j.deadline_status,'UNKNOWN') NOT IN ('EXPIRED','OFFICIAL_CLOSED','CLOSED')
               GROUP BY company_key(j.company)
             ) x ON x.employer_id=e.employer_id
            ORDER BY e.canonical_name"""
    ).fetchall()]
    employer_fields = [
        "employer_id", "canonical_name", "english_name", "official_domain", "entity_type",
        "ownership_type", "parent_employer_id", "employer_status", "monitoring_tier",
        "identity_status", "official_source_status", "detected_ats_type", "best_evidence_url",
        "recruitment_record_count", "current_open_job_count", "fresh_jobs", "previous_jobs",
        "both_jobs", "uncertain_jobs", "mapping_status",
    ]
    _write_csv(os.path.join(output_dir, "employer_inventory.csv"), employer_fields, [
        {key: row.get(key) for key in employer_fields} for row in employer_rows
    ])

    source_rows = [dict(row) for row in c.execute(
        """SELECT e.employer_id,e.canonical_name,m.source_id,m.audience_scope,
                  m.relationship_type,m.is_primary,m.confidence,
                  r.ats_type,r.careers_url,r.health_status,r.review_status,
                  r.last_success_at,r.last_job_count
             FROM employer_entities e
             LEFT JOIN employer_source_mappings m ON m.employer_id=e.employer_id
             LEFT JOIN company_source_registry r ON r.source_id=m.source_id
            ORDER BY e.canonical_name,m.source_id"""
    ).fetchall()]
    source_fields = [
        "employer_id", "canonical_name", "source_id", "audience_scope",
        "relationship_type", "is_primary", "confidence", "ats_type", "careers_url",
        "health_status", "review_status", "last_success_at", "last_job_count",
    ]
    _write_csv(os.path.join(output_dir, "employer_source_inventory.csv"), source_fields, [
        {key: row.get(key) for key in source_fields} for row in source_rows
    ])

    coverage_rows = [dict(row) for row in c.execute(
        """SELECT e.entity_type,g.audience_type,COUNT(*) job_count,
                  COUNT(DISTINCT e.employer_id) employer_count,
                  SUM(CASE WHEN r.source_id IS NOT NULL THEN 1 ELSE 0 END) official_linked_jobs
             FROM jobs j
             LEFT JOIN job_graduate_eligibility g ON g.job_id=j.job_id
             LEFT JOIN employer_entities e ON e.employer_id=company_key(j.company)
             LEFT JOIN employer_source_mappings m ON m.employer_id=e.employer_id
             LEFT JOIN company_source_registry r ON r.source_id=m.source_id
            WHERE COALESCE(j.deadline_status,'UNKNOWN') NOT IN ('EXPIRED','OFFICIAL_CLOSED','CLOSED')
            GROUP BY COALESCE(e.entity_type,'OTHER'),COALESCE(g.audience_type,'UNCERTAIN')
            ORDER BY entity_type,audience_type"""
    ).fetchall()]
    coverage_fields = [
        "entity_type", "audience_type", "job_count", "employer_count",
        "official_linked_jobs",
    ]
    _write_csv(os.path.join(output_dir, "fresh_previous_coverage.csv"), coverage_fields, coverage_rows)

    candidates = [dict(row) for row in c.execute(
        """SELECT e.employer_id,e.canonical_name,e.entity_type,a.detected_ats_type,
                  a.best_evidence_url,a.current_open_job_count,
                  COALESCE(x.fresh_jobs,0) fresh_jobs,
                  COALESCE(x.previous_jobs,0) previous_jobs,
                  COALESCE(x.both_jobs,0) both_jobs,
                  CASE WHEN a.official_source_status IN ('verified','ats_candidate') THEN
                    'SOURCE_DISCOVERY' ELSE 'LEGACY_ONLY' END recommended_state
             FROM employer_entities e
             JOIN company_source_assets a ON a.company_id=e.employer_id
             LEFT JOIN (
               SELECT company_key(j.company) employer_id,
                 SUM(CASE WHEN g.fresh_graduate_eligible=1 THEN 1 ELSE 0 END) fresh_jobs,
                 SUM(CASE WHEN g.previous_graduate_eligible=1 THEN 1 ELSE 0 END) previous_jobs,
                 SUM(CASE WHEN g.fresh_graduate_eligible=1 AND g.previous_graduate_eligible=1 THEN 1 ELSE 0 END) both_jobs
               FROM jobs j LEFT JOIN job_graduate_eligibility g ON g.job_id=j.job_id
               GROUP BY company_key(j.company)
             ) x ON x.employer_id=e.employer_id
            ORDER BY CASE WHEN a.official_source_status='verified' THEN 0
                          WHEN a.official_source_status='ats_candidate' THEN 1 ELSE 2 END,
                     (COALESCE(x.fresh_jobs,0)+COALESCE(x.previous_jobs,0)) DESC,
                     a.current_open_job_count DESC,e.canonical_name
            LIMIT 100"""
    ).fetchall()]
    candidate_fields = [
        "employer_id", "canonical_name", "entity_type", "detected_ats_type",
        "best_evidence_url", "current_open_job_count", "fresh_jobs", "previous_jobs",
        "both_jobs", "recommended_state",
    ]
    _write_csv(os.path.join(output_dir, "source_transition_candidates.csv"),
               candidate_fields, candidates)

    audience_counts = {
        row["audience_type"]: int(row["n"])
        for row in c.execute(
            """SELECT audience_type,COUNT(*) n FROM job_graduate_eligibility g
                 JOIN jobs j ON j.job_id=g.job_id
                WHERE COALESCE(j.deadline_status,'UNKNOWN') NOT IN
                      ('EXPIRED','OFFICIAL_CLOSED','CLOSED')
                GROUP BY audience_type"""
        ).fetchall()
    }
    entity_counts = {
        row["entity_type"]: int(row["n"])
        for row in c.execute(
            "SELECT entity_type,COUNT(*) n FROM employer_entities GROUP BY entity_type"
        ).fetchall()
    }
    source_counts = {
        row["source_id"]: {"jobs": int(row["jobs"]), "employers": int(row["employers"])}
        for row in c.execute(
            """SELECT source_id,COUNT(*) jobs,COUNT(DISTINCT company) employers
                 FROM job_source_records GROUP BY source_id ORDER BY jobs DESC"""
        ).fetchall()
    }
    ats = [dict(row) for row in c.execute(
        """SELECT detected_ats_type,COUNT(*) employers,
                  SUM(current_open_job_count) jobs
             FROM company_source_assets
            GROUP BY detected_ats_type ORDER BY jobs DESC,employers DESC"""
    ).fetchall()]
    total_jobs = int(c.execute("SELECT COUNT(*) FROM jobs").fetchone()[0])
    active_jobs = int(c.execute(
        """SELECT COUNT(*) FROM jobs WHERE COALESCE(deadline_status,'UNKNOWN')
           NOT IN ('EXPIRED','OFFICIAL_CLOSED','CLOSED')"""
    ).fetchone()[0])
    c.close()
    top3 = [row["detected_ats_type"] for row in ats
            if row["detected_ats_type"] not in ("unknown", "generic_site")][:3]
    baseline_path = os.path.join(output_dir, "graduate_opportunity_baseline.md")
    with open(baseline_path, "w", encoding="utf-8") as handle:
        handle.write("# 应届生与往届生就业机会基线\n\n")
        handle.write("生成口径：分类写入旁路证据表，不改变线上岗位展示或关闭状态。\n\n")
        handle.write(f"- 原始岗位：{total_jobs:,}\n- 有效岗位：{active_jobs:,}\n")
        handle.write(f"- 用人单位实体：{len(employer_rows):,}\n")
        for key, value in sorted(audience_counts.items()):
            handle.write(f"- {key}：{value:,}\n")
        handle.write("\n## 用人单位类型\n\n")
        for key, value in sorted(entity_counts.items()):
            handle.write(f"- {key}：{value:,}\n")
        handle.write("\n## 十个文档来源现状\n\n")
        for source in config.SOURCES:
            values = source_counts.get(source["id"], {"jobs": 0, "employers": 0})
            handle.write(
                f"- {source['id']}：来源记录 {values['jobs']:,}，用人单位 {values['employers']:,}\n")
        handle.write("\n## ATS/官网识别\n\n")
        for row in ats:
            handle.write(
                f"- {row['detected_ats_type']}：{int(row['employers']):,} 家，"
                f"现有活跃岗位线索 {int(row['jobs'] or 0):,}\n")
        handle.write("\n## 下一批通用适配器建议\n\n")
        handle.write("、".join(top3 or ["Greenhouse", "Lever", "Ashby"]) + "\n")
    return {
        "employers": len(employer_rows), "sources": len(source_rows),
        "candidates": len(candidates), "topAdapters": top3,
        "audienceCounts": audience_counts,
    }
