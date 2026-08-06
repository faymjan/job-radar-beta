#!/usr/bin/env python3
"""Build the fs27_early company-name remediation review package.

The input audit is already a read-only full-catalog audit.  This script only
joins its flagged employer/job ids to preserved source lineage and writes the
requested review artifacts; it never mutates the database or fetches URLs.
"""

from __future__ import annotations

import argparse
import csv
import html
import json
import re
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import psycopg
from psycopg.rows import dict_row


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_AUDIT = ROOT / ".runtime/reports/company-name-pollution-full-audit-20260803.json"
DEFAULT_OUTPUT_DIR = ROOT / ".runtime/reports"
SOURCE_SNAPSHOT_GLOB = (
    ROOT / "reports/overnight/fallback/cdp_feishu_full_secure_v2_20260731"
)
CLASSIFICATION_RE = re.compile(
    r"(?:国有企业|国企|央企|央国企|民营企业|民企|私企|外资企业|外企|"
    r"外商独资企业|中外合资|合资企业|合资|股份制企业|事业单位|上市公司|"
    r"其他企业|外资)(?:$|[（(])"
)


def _text(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _json(value, fallback):
    if isinstance(value, type(fallback)):
        return value
    try:
        parsed = json.loads(value or "")
    except (TypeError, ValueError):
        return fallback
    return parsed if isinstance(parsed, type(fallback)) else fallback


def _safe_url(value):
    """Keep the navigable public path but never persist query/fragment data."""
    raw = _text(value)
    if not raw:
        return ""
    if not re.match(r"^https?://", raw, re.I):
        match = re.search(r"https?://[^\s<>'\"`]+", raw, re.I)
        raw = match.group(0) if match else ""
    if not raw:
        return ""
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return ""
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))


def _unique(values):
    result = []
    seen = set()
    for value in values:
        value = _text(value)
        if value and value not in seen:
            seen.add(value)
            result.append(value)
    return result


def _find_jsonld(value):
    """Extract only hiringOrganization names from stored enrichment evidence."""
    result = []
    if isinstance(value, dict):
        for key, child in value.items():
            if str(key).casefold() == "hiringorganization":
                nodes = child if isinstance(child, list) else [child]
                for node in nodes:
                    if isinstance(node, dict):
                        result.extend((_text(node.get("name")),))
                    else:
                        result.extend((_text(node),))
            else:
                result.extend(_find_jsonld(child))
    elif isinstance(value, list):
        for child in value:
            result.extend(_find_jsonld(child))
    return _unique(result)


def _snapshot_field_labels():
    """Read saved capture metadata to document the observed schema mapping."""
    labels = {}
    if not SOURCE_SNAPSHOT_GLOB.exists():
        return labels
    for path in SOURCE_SNAPSHOT_GLOB.glob("feishu__*.json"):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for table in payload.get("business_tables") or []:
            for field in table.get("fields") or []:
                name = _text(field.get("field_name"))
                if name:
                    labels[name] = {
                        "semantic": field.get("semantic"),
                        "original_column": field.get("original_column"),
                        "source_file": str(path.relative_to(ROOT)),
                    }
    return labels


def _query(connection, sql, params=()):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        return list(cursor.fetchall())


def _load_snapshot_rows():
    """Map provider record ids to safe field metadata from saved fs27 snapshots."""
    rows = {}
    if not SOURCE_SNAPSHOT_GLOB.exists():
        return rows
    for path in SOURCE_SNAPSHOT_GLOB.glob("feishu__*.json"):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for table in payload.get("business_tables") or []:
            for record in table.get("records") or []:
                key = _text(record.get("source_record_key") or record.get("record_id"))
                if not key:
                    continue
                fields = record.get("fields") or {}
                nature_labels = []
                company_labels = []
                for cell in fields.values():
                    if not isinstance(cell, dict):
                        continue
                    label = _text(cell.get("field_name"))
                    value = _text(cell.get("value"))
                    if "性质" in label or label in {"公司类型", "企业类型", "单位类型"}:
                        nature_labels.append({"label": label, "value": value})
                    if label in {"企业名称", "公司名称", "公司"}:
                        company_labels.append({"label": label, "value": value})
                rows[key] = {
                    "source_file": str(path.relative_to(ROOT)),
                    "sheet_name": _text(table.get("sheet_name")),
                    "original_row": record.get("original_row"),
                    "nature_fields": nature_labels,
                    "company_fields": company_labels,
                }
    return rows


def _args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit", default=str(DEFAULT_AUDIT))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument(
        "--database-url",
        default="postgresql://faymeg@127.0.0.1:55441/jobradar_local",
    )
    return parser.parse_args()


def _root_cause(field_labels):
    return {
        "classification": "FIELD_SEMANTIC_MAPPING_ERROR",
        "source": "fs27_early",
        "observed": [
            {
                "fieldName": "单位性质",
                "capturedSemantic": (field_labels.get("单位性质") or {}).get("semantic"),
                "expectedSemantic": "company_nature",
                "originalColumn": (field_labels.get("单位性质") or {}).get("original_column"),
            },
            {
                "fieldName": "企业名称",
                "capturedSemantic": (field_labels.get("企业名称") or {}).get("semantic"),
                "expectedSemantic": "company",
                "originalColumn": (field_labels.get("企业名称") or {}).get("original_column"),
            },
        ],
        "mechanism": [
            "fs27_early capture metadata labels 单位性质 as company while 企业名称 is a second company field",
            "normalize_fresh_snapshots.feishu_record_fields trusts the preassigned semantic key instead of field_name",
            "collectors._match_field lacks 单位性质 in the company_nature aliases, so 单位 falls through to company",
        ],
        "impact": "Rows with a missing/blank 企业名称 receive the ownership category as company; source evidence remains available but public identity is polluted.",
        "non_causes": [
            "not a company-id-specific rule",
            "not a domain-based name guess",
            "not a grouping-row fallback in the observed fs27_early snapshot",
        ],
        "planned_rule": "Treat explicit field_name as authoritative; map 单位性质 to company_nature before generic 单位/company matching, and keep category labels out of public identity.",
    }


def main():
    args = _args()
    audit_path = Path(args.audit)
    output_dir = Path(args.output_dir)
    audit = json.loads(audit_path.read_text(encoding="utf-8"))
    entities = [
        entity for entity in audit.get("entities", [])
        if int((entity.get("lineage") or {}).get("publicOpportunityCards") or 0) > 0
    ]
    if len(entities) != 23:
        raise SystemExit(f"expected 23 flagged public entities, found {len(entities)}")

    employer_ids = [entity["employerId"] for entity in entities]
    job_ids = sorted({
        str(job_id)
        for entity in entities
        for job_id in (entity.get("lineage") or {}).get("jobIds", [])
        if job_id
    })
    connection = psycopg.connect(args.database_url, row_factory=dict_row)
    snapshot_rows = _load_snapshot_rows()
    field_labels = _snapshot_field_labels()
    try:
        with connection.transaction():
            connection.execute("SET TRANSACTION READ ONLY")
            employer_rows = _query(
                connection,
                """SELECT employer_id,canonical_name,official_domain,ownership_type,
                          public_quality_status,public_quality_evidence
                     FROM employer_entities WHERE employer_id = ANY(%s)""",
                (employer_ids,),
            )
            job_rows = _query(
                connection,
                """SELECT job_id,company,company_nature,enterprise_nature,
                          enterprise_nature_evidence_type,enterprise_nature_evidence_url,
                          enterprise_nature_evidence_detail,apply_url,company_domain
                     FROM jobs WHERE job_id = ANY(%s)""",
                (job_ids,),
            )
            source_rows = _query(
                connection,
                """SELECT jsr.job_id,jsr.source_id,jsr.source_record_key,
                          jsr.company AS source_company,jsr.company_nature,
                          jsr.apply_url,jsr.notice_url,jsr.import_batch_id,
                          jsr.source_filename,jsr.source_row_number,
                          raw.raw_record_id,raw.source_file_name,raw.sheet_name,
                          raw.row_number,raw.raw_company_name,raw.raw_company_alias,
                          raw.raw_apply_url,raw.raw_url,raw.raw_payload
                     FROM job_source_records jsr
                     LEFT JOIN raw_job_source_record raw
                       ON raw.source_id=jsr.source_id
                      AND COALESCE(raw.batch_id,'')=COALESCE(jsr.import_batch_id,'')
                      AND raw.row_number=jsr.source_row_number
                    WHERE jsr.job_id = ANY(%s)
                    ORDER BY jsr.job_id,jsr.source_id,jsr.source_record_key""",
                (job_ids,),
            )
            enrichment_rows = _query(
                connection,
                """SELECT job_id,page_title,evidence,status,http_status
                     FROM job_enrichments WHERE job_id = ANY(%s)""",
                (job_ids,),
            )
            asset_rows = _query(
                connection,
                """SELECT company_id,company_name,detected_ats_type,tenant_key,
                          best_evidence_url,best_evidence_domain,evidence_sources
                     FROM company_source_assets WHERE company_id = ANY(%s)""",
                (employer_ids,),
            )
            registry_rows = _query(
                connection,
                """SELECT company_id,company_name,company_domain,careers_url,
                          ats_type,tenant_key,review_status
                     FROM company_source_registry WHERE company_id = ANY(%s)
                    ORDER BY company_id,source_priority DESC,source_id""",
                (employer_ids,),
            )
            evidence_rows = _query(
                connection,
                """SELECT company_id,company_name,evidence_url,evidence_domain,
                          detected_ats_type,tenant_key,discovery_source,confidence
                     FROM company_source_evidence WHERE company_id = ANY(%s)
                    ORDER BY company_id,evidence_url""",
                (employer_ids,),
            )
    finally:
        connection.close()

    employers = {row["employer_id"]: row for row in employer_rows}
    jobs = {row["job_id"]: row for row in job_rows}
    source_by_job = defaultdict(list)
    for row in source_rows:
        source_by_job[row["job_id"]].append(row)
    enrichment_by_job = defaultdict(list)
    for row in enrichment_rows:
        enrichment_by_job[row["job_id"]].append(row)
    assets = defaultdict(list)
    registries = defaultdict(list)
    evidences = defaultdict(list)
    for row in asset_rows:
        assets[row["company_id"]].append(row)
    for row in registry_rows:
        registries[row["company_id"]].append(row)
    for row in evidence_rows:
        evidences[row["company_id"]].append(row)

    output_entities = []
    csv_rows = []
    for entity in sorted(entities, key=lambda item: item["employerId"]):
        employer_id = entity["employerId"]
        employer = employers.get(employer_id, {})
        lineage = entity.get("lineage") or {}
        entity_jobs = [jobs[job_id] for job_id in lineage.get("jobIds", []) if job_id in jobs]
        entity_source_rows = [
            row for job_id in lineage.get("jobIds", []) for row in source_by_job.get(job_id, [])
        ]
        candidate_names = [
            _text(item.get("name")) for item in (entity.get("candidateNames") or [])
            if _text(item.get("name"))
        ]
        missing_lineage = any(
            not _text(row.get("raw_record_id")) or row.get("row_number") is None
            for row in entity_source_rows
        )
        if missing_lineage:
            action = "SOURCE_ROW_INVALID"
            suggested = ""
            confidence = 0.0
            evidence_source = ["job_source_records/raw_job_source_record lineage incomplete"]
        elif candidate_names:
            action = "MANUAL_REVIEW"
            suggested = " / ".join(_unique(candidate_names))
            confidence = 0.5
            evidence_source = ["job_source_records", "raw_job_source_record"]
        else:
            action = "NAME_PENDING"
            suggested = ""
            confidence = 0.0
            evidence_source = ["category-only source evidence; no explicit real name"]

        source_items = []
        for row in entity_source_rows:
            raw_payload = _json(row.get("raw_payload"), {})
            provider_record_id = _text(
                raw_payload.get("_provider_record_id") or row.get("source_record_key")
            )
            enrichments = enrichment_by_job.get(row["job_id"], [])
            page_titles = _unique(item.get("page_title") for item in enrichments)
            jsonld_names = _unique(
                name for item in enrichments
                for name in _find_jsonld(_json(item.get("evidence"), {}))
            )
            snapshot = snapshot_rows.get(provider_record_id, {})
            apply_urls = _unique((
                _safe_url(row.get("apply_url")),
                _safe_url(row.get("raw_apply_url")),
                _safe_url(row.get("notice_url")),
                _safe_url(row.get("raw_url")),
            ))
            source_items.append({
                "job_id": row["job_id"],
                "source_table": row.get("source_id") or "",
                "source_record_key": _text(row.get("source_record_key")),
                "raw_record_id": _text(row.get("raw_record_id")),
                "source_file": _text(row.get("source_filename") or row.get("source_file_name")),
                "sheet_name": _text(row.get("sheet_name") or snapshot.get("sheet_name")),
                "import_batch_id": _text(row.get("import_batch_id")),
                "source_row_number": row.get("source_row_number"),
                "raw_row_number": row.get("row_number") or snapshot.get("original_row"),
                "provider_record_id": provider_record_id,
                "current_source_company": _text(row.get("source_company")),
                "raw_company_name": _text(row.get("raw_company_name")),
                "apply_urls": apply_urls,
                "recruitment_page_titles": page_titles,
                "jsonld_hiring_organizations": jsonld_names,
                "ats_org_or_tenant": [],
                "source_field_labels": {
                    "company": snapshot.get("company_fields") or [],
                    "company_nature": snapshot.get("nature_fields") or [],
                },
                "lineage_complete": bool(row.get("raw_record_id") and row.get("row_number") is not None),
            })

        ats_values = _unique(
            [f"{row.get('detected_ats_type')}:{row.get('tenant_key')}" for row in assets[employer_id]
             if _text(row.get("tenant_key"))]
            + [f"{row.get('ats_type')}:{row.get('tenant_key')}" for row in registries[employer_id]
               if _text(row.get("tenant_key"))]
            + [f"{row.get('detected_ats_type')}:{row.get('tenant_key')}" for row in evidences[employer_id]
               if _text(row.get("tenant_key"))]
        )
        for item in source_items:
            item["ats_org_or_tenant"] = ats_values

        official_domains = _unique(
            [employer.get("official_domain")]
            + [row.get("company_domain") for row in registries[employer_id]]
        )
        evidence_domains = _unique(
            [row.get("best_evidence_domain") for row in assets[employer_id]]
            + [row.get("evidence_domain") for row in evidences[employer_id]]
        )
        trusted_names = _unique(
            [row.get("company_name") for row in registries[employer_id]
             if row.get("review_status") == "verified"]
            + [row.get("company_name") for row in evidences[employer_id]
               if float(row.get("confidence") or 0) >= 0.7]
        )
        company_nature = {
            "entity_ownership_type": _text(employer.get("ownership_type")),
            "job_company_nature_values": _unique(row.get("company_nature") for row in entity_jobs),
            "job_enterprise_nature_values": _unique(row.get("enterprise_nature") for row in entity_jobs),
            "source_company_nature_values": _unique(row.get("company_nature") for row in entity_source_rows),
            "observed_source_field_label": "单位性质",
        }
        item = {
            "employer_entity_id": employer_id,
            "current_error_name": _text(entity.get("canonicalName") or employer.get("canonical_name")),
            "company_nature": company_nature,
            "public_job_count": int(lineage.get("publicOpportunityCards") or 0),
            "canonical_job_count": int(lineage.get("canonicalJobs") or 0),
            "source_record_count": int(lineage.get("sourceRecords") or len(entity_source_rows)),
            "source_records": source_items,
            "ats_org_or_tenant": ats_values,
            "official_domains": official_domains,
            "evidence_domains": evidence_domains,
            "trusted_name_evidence": trusted_names,
            "suggested_real_name": suggested,
            "evidence_source": evidence_source,
            "confidence": confidence,
            "suggested_action": action,
            "audit_categories": entity.get("categories") or [],
            "audit_recovery_decision": entity.get("recoveryDecision") or "",
            "public_quality_status_before": _text(entity.get("publicQualityStatus") or employer.get("public_quality_status")),
        }
        output_entities.append(item)
        if source_items:
            for source in source_items:
                csv_rows.append({
                    "employer_entity_id": employer_id,
                    "current_error_name": item["current_error_name"],
                    "company_nature": json.dumps(company_nature, ensure_ascii=False, separators=(",", ":")),
                    "public_job_count": item["public_job_count"],
                    "canonical_job_count": item["canonical_job_count"],
                    "source_record_count": item["source_record_count"],
                    "source_table": source["source_table"],
                    "source_record_key": source["source_record_key"],
                    "raw_record_id": source["raw_record_id"],
                    "source_row_number": source["source_row_number"],
                    "raw_row_number": source["raw_row_number"],
                    "provider_record_id": source["provider_record_id"],
                    "apply_urls": " | ".join(source["apply_urls"]),
                    "recruitment_page_titles": " | ".join(source["recruitment_page_titles"]),
                    "jsonld_hiring_organizations": " | ".join(source["jsonld_hiring_organizations"]),
                    "ats_org_or_tenant": " | ".join(source["ats_org_or_tenant"]),
                    "official_domains": " | ".join(official_domains),
                    "evidence_domains": " | ".join(evidence_domains),
                    "trusted_name_evidence": " | ".join(trusted_names),
                    "suggested_real_name": suggested,
                    "evidence_source": " | ".join(evidence_source),
                    "confidence": confidence,
                    "suggested_action": action,
                })
        else:
            csv_rows.append({
                "employer_entity_id": employer_id,
                "current_error_name": item["current_error_name"],
                "company_nature": json.dumps(company_nature, ensure_ascii=False, separators=(",", ":")),
                "public_job_count": item["public_job_count"],
                "canonical_job_count": item["canonical_job_count"],
                "source_record_count": item["source_record_count"],
                "source_table": "",
                "source_record_key": "",
                "raw_record_id": "",
                "source_row_number": "",
                "raw_row_number": "",
                "provider_record_id": "",
                "apply_urls": "",
                "recruitment_page_titles": "",
                "jsonld_hiring_organizations": "",
                "ats_org_or_tenant": " | ".join(ats_values),
                "official_domains": " | ".join(official_domains),
                "evidence_domains": " | ".join(evidence_domains),
                "trusted_name_evidence": " | ".join(trusted_names),
                "suggested_real_name": suggested,
                "evidence_source": " | ".join(evidence_source),
                "confidence": confidence,
                "suggested_action": action,
            })

    summary = {
        "companies": len(output_entities),
        "public_jobs": sum(item["public_job_count"] for item in output_entities),
        "canonical_jobs": sum(item["canonical_job_count"] for item in output_entities),
        "source_records": sum(item["source_record_count"] for item in output_entities),
        "action_counts": {
            action: sum(item["suggested_action"] == action for item in output_entities)
            for action in ("AUTO_RECOVERABLE", "MANUAL_REVIEW", "NAME_PENDING", "SOURCE_ROW_INVALID")
        },
        "database_modified": False,
    }
    report = {
        "schemaVersion": "jobradar.company-name-remediation-review/v1",
        "generatedFrom": str(audit_path.relative_to(ROOT)),
        "readOnly": True,
        "database": "jobradar_local@127.0.0.1:55441",
        "summary": summary,
        "rootCause": _root_cause(field_labels),
        "companies": output_entities,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "company-name-remediation-review-20260803.json"
    csv_path = output_dir / "company-name-remediation-review-20260803.csv"
    html_path = output_dir / "company-name-remediation-review-20260803.html"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    fieldnames = list(csv_rows[0]) if csv_rows else []
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(csv_rows)
    rows_html = []
    for item in output_entities:
        source_html = "".join(
            "<tr>" + "".join(
                f"<td>{html.escape(str(source.get(key) or ''))}</td>"
                for key in ("source_table", "raw_row_number", "provider_record_id", "apply_urls", "recruitment_page_titles", "jsonld_hiring_organizations")
            ) + "</tr>"
            for source in item["source_records"]
        ) or "<tr><td colspan='6'>无可用来源行</td></tr>"
        rows_html.append(
            f"<section><h2>{html.escape(item['current_error_name'])} <small>({html.escape(item['employer_entity_id'])})</small></h2>"
            f"<p><b>动作:</b> {html.escape(item['suggested_action'])}　<b>置信度:</b> {item['confidence']:.2f}　"
            f"<b>公开岗位:</b> {item['public_job_count']}　<b>canonical:</b> {item['canonical_job_count']}　<b>source:</b> {item['source_record_count']}</p>"
            f"<p><b>建议名称:</b> {html.escape(item['suggested_real_name'] or '无，NAME_PENDING')}　"
            f"<b>官方域名:</b> {html.escape(' | '.join(item['official_domains']) or '未记录')}　"
            f"<b>可信名称证据:</b> {html.escape(' | '.join(item['trusted_name_evidence']) or '无')}</p>"
            f"<table><thead><tr><th>来源表</th><th>原始行</th><th>provider record</th><th>apply URL（已去参数）</th><th>页面标题</th><th>JSON-LD hiringOrganization</th></tr></thead><tbody>{source_html}</tbody></table></section>"
        )
    html_body = "<!doctype html><meta charset='utf-8'><title>Company name remediation review</title><style>body{font:14px system-ui;margin:32px;color:#202124}section{margin:28px 0;border-top:1px solid #ddd;padding-top:18px}table{border-collapse:collapse;width:100%;font-size:12px}th,td{border:1px solid #ddd;padding:6px;text-align:left;vertical-align:top}th{background:#f4f5f7}small{color:#666}code{white-space:pre-wrap}</style>" \
        + f"<h1>公司名称污染审阅包</h1><p>只读生成；23 家公开污染公司。动作统计: {html.escape(json.dumps(summary['action_counts'], ensure_ascii=False))}</p>" \
        + f"<h2>fs27_early 通用根因</h2><pre>{html.escape(json.dumps(report['rootCause'], ensure_ascii=False, indent=2))}</pre>" \
        + "".join(rows_html)
    html_path.write_text(html_body + "\n", encoding="utf-8")
    print(json.dumps({"status": "PASS", "summary": summary, "outputs": [str(json_path), str(csv_path), str(html_path)]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
