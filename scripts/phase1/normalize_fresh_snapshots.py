#!/usr/bin/env python3
"""Normalize and split credential-free Fresh snapshots without touching a database."""

from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "app"))

import collectors
import document_capture
import opening_normalization
import store


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(
        payload, ensure_ascii=False, indent=2, default=str).encode("utf-8") + b"\n"
    path.write_bytes(encoded)
    return hashlib.sha256(encoded).hexdigest()


def safe_name(value):
    return re.sub(r"[^A-Za-z0-9_-]+", "_", str(value or "item")).strip("_")[:120]


def expand_json_strings(value, depth=0):
    if depth > 12:
        return value
    if isinstance(value, list):
        return [expand_json_strings(item, depth + 1) for item in value]
    if isinstance(value, dict):
        result = {}
        for key, child in value.items():
            if key in {"userMap", "accountMap", "tracking", "headers"}:
                continue
            result[key] = expand_json_strings(child, depth + 1)
        # Feishu's records endpoint wraps the business recordMap in a gzip/base64
        # string. Decode only this known business container before semantic parsing.
        encoded_records = result.get("records")
        if isinstance(encoded_records, str) and encoded_records.lstrip().startswith("H4sI"):
            try:
                decoded = gzip.decompress(base64.b64decode(encoded_records)).decode("utf-8")
                result["records"] = expand_json_strings(json.loads(decoded), depth + 1)
            except (ValueError, OSError, EOFError, UnicodeDecodeError):
                pass
        field_map = result.get("fieldMap")
        if isinstance(field_map, dict):
            for field_id, field in field_map.items():
                if isinstance(field, dict):
                    field.setdefault("field_id", str(field_id))
                    field.setdefault("field_name", field.get("name") or str(field_id))
        shared_view = result.get("viewShareEntity")
        if isinstance(shared_view, dict) and isinstance(shared_view.get("recordMap"), dict):
            result["records"] = [
                {"record_id": str(record_id), "fields": fields}
                for record_id, fields in shared_view["recordMap"].items()
                if isinstance(fields, dict)
            ]
        record_map = result.get("recordMap") or result.get("record_map")
        if isinstance(record_map, dict):
            result["records"] = [
                {"record_id": str(record_id), "fields": fields}
                for record_id, fields in record_map.items()
                if isinstance(fields, dict)
            ]
        return result
    if isinstance(value, str) and len(value) <= 24 * 1024 * 1024:
        stripped = value.strip()
        if stripped.startswith(("{", "[")):
            try:
                return expand_json_strings(json.loads(stripped), depth + 1)
            except ValueError:
                pass
    return value


def wps_envelope(snapshot):
    row_start = int(snapshot.get("first_row") or 1)
    column_start = int(snapshot.get("first_column") or 1)
    link_map = {
        (int(link.get("original_row") or 0), int(link.get("original_column") or 0)): link
        for link in snapshot.get("links") or []
        if link.get("link_url")
    }
    records = {int(record["original_row"]): record for record in snapshot.get("records") or []}
    rows = []
    for original_row in range(row_start, row_start + int(snapshot.get("physical_rows") or 0)):
        record = records.get(original_row) or {"cells": []}
        cells = {int(cell["column"]): cell.get("value") for cell in record.get("cells") or []}
        width = int(snapshot.get("physical_columns") or 0)
        row = []
        for column in range(column_start, column_start + width):
            value = cells.get(column)
            link = link_map.get((original_row, column))
            if link:
                value = {"value": value or link.get("link_text") or "", "link": link["link_url"]}
            row.append(value)
        rows.append(row)
    return {"sheets": [{
        "name": snapshot.get("sheet_name") or snapshot.get("source_sheet_key"),
        "sheetId": snapshot.get("source_sheet_key"),
        "rows": rows,
    }]}, len(rows)


def tencent_envelope(snapshot, sheet_key):
    business_tables = snapshot.get("business_tables") or []
    if business_tables:
        selected = [
            table for table in business_tables
            if str(table.get("source_sheet_key") or "") == str(sheet_key)
        ] or business_tables
        sheets = []
        physical_rows = 0
        for table in selected:
            width = int(table.get("physical_columns") or 0)
            rows = []
            for record in table.get("records") or []:
                cells = {
                    int(cell.get("column") or 0): cell
                    for cell in record.get("cells") or []
                }
                row = []
                for column in range(1, width + 1):
                    cell = cells.get(column) or {}
                    value = cell.get("value")
                    links = cell.get("links") or []
                    if links:
                        value = {
                            "value": value or links[0].get("link_text") or "",
                            "link": links[0].get("link_url") or "",
                        }
                    row.append(value)
                rows.append(row)
            sheets.append({
                "name": table.get("sheet_name") or sheet_key,
                "sheetId": table.get("source_sheet_key") or sheet_key,
                "rows": rows,
            })
            physical_rows += int(table.get("physical_rows") or len(rows))
        return {"sheets": sheets}, physical_rows
    sheets = []
    seen_payloads = set()
    payloads = []
    for response in snapshot.get("responses") or []:
        payload = response.get("payload")
        payload_hash = response.get("payload_sha256")
        if payload is None or payload_hash in seen_payloads:
            continue
        seen_payloads.add(payload_hash)
        payloads.append(expand_json_strings(payload))
        if response.get("url_path") == "/dop-api/get/sheet":
            sheets.extend(document_capture.decode_tencent_response(
                payload, expected_sheet_id=sheet_key))
    if not sheets:
        sheets = document_capture.extract_tabular_payload(payloads).get("sheets") or []
    physical_rows = sum(len(sheet.get("rows") or []) for sheet in sheets)
    return {"sheets": sheets}, physical_rows


def record_map_count(value):
    count = 0
    stack = [value]
    seen = set()
    while stack:
        current = stack.pop()
        if isinstance(current, dict):
            record_map = current.get("recordMap") or current.get("record_map")
            if isinstance(record_map, dict):
                seen.update(str(key) for key in record_map)
            stack.extend(current.values())
        elif isinstance(current, list):
            stack.extend(current)
    count = len(seen)
    return count


def feishu_envelope(snapshot, sheet_key):
    business_tables = snapshot.get("business_tables") or []
    if business_tables:
        selected = [
            table for table in business_tables
            if str(table.get("source_sheet_key") or "") == str(sheet_key)
        ] or business_tables
        sheets = []
        physical_rows = 0
        for table in selected:
            records = table.get("records") or []
            sheets.append({
                "name": table.get("sheet_name") or sheet_key,
                "sheetId": table.get("source_sheet_key") or sheet_key,
                "records": [
                    {
                        "record_id": record.get("source_record_key") or record.get("record_id"),
                        "fields": record.get("fields") or {},
                    }
                    for record in records
                ],
            })
            physical_rows += int(table.get("physical_rows") or len(records))
        return {"sheets": sheets}, physical_rows
    payloads = [
        expand_json_strings(response["payload"])
        for response in snapshot.get("responses") or []
        if response.get("payload") is not None
    ]
    shared_records = []
    seen_shared_ids = set()
    for payload in payloads:
        snapshot_data = ((payload.get("data") or {}).get("snapshot")
                         if isinstance(payload, dict) else None)
        shared_view = snapshot_data.get("viewShareEntity") if isinstance(snapshot_data, dict) else None
        field_map = snapshot_data.get("fieldMap") if isinstance(snapshot_data, dict) else None
        if not isinstance(shared_view, dict) or not isinstance(shared_view.get("records"), list):
            continue
        for record in shared_view["records"]:
            if not isinstance(record, dict):
                continue
            record_id = str(record.get("record_id") or record.get("id") or "")
            if record_id and record_id in seen_shared_ids:
                continue
            fields = {}
            for field_id, value in (record.get("fields") or {}).items():
                definition = (field_map or {}).get(field_id) if isinstance(field_map, dict) else None
                label = (definition or {}).get("field_name") or (definition or {}).get("name") or str(field_id)
                fields[label] = {"value": value}
            if record_id:
                seen_shared_ids.add(record_id)
            shared_records.append({"record_id": record_id, "fields": fields})
    if shared_records:
        return {"sheets": [{"name": sheet_key, "sheetId": sheet_key, "records": shared_records}]}, len(shared_records)
    physical_rows = max((record_map_count(payload) for payload in payloads), default=0)
    envelope = document_capture.extract_tabular_payload(payloads)
    for chunk in envelope.get("sheets") or []:
        for record in chunk.get("records") or []:
            record.setdefault("sheet_id", sheet_key)
    return envelope, physical_rows


def source_lookup(manifest):
    result = {}
    for document in manifest.get("documents") or []:
        for sheet in document.get("sheets") or []:
            result[(document["stable_id"], sheet["stable_id"])] = document["source_id"]
            result[(document["stable_id"], sheet["name"])] = document["source_id"]
    return result


def classify_job(job, document_key, sheet_key, capture, ordinal):
    job = dict(job)
    job["record_kind"] = store.classify_record_kind(
        job.get("position"), job.get("company"))
    status, days = store.classify_deadline(
        job.get("deadline_at"), job.get("deadline_raw"),
        job.get("deadline_evidence"), recruit_status=job.get("recruit_status"))
    job["deadline_status"] = status
    job["days_left"] = days
    source_record_key = str(job.get("source_record_key") or job.get("source_job_key") or "").strip()
    if not source_record_key:
        material = "\0".join((
            document_key, sheet_key, str(job.get("company") or ""),
            str(job.get("position") or ""), str(job.get("location") or ""),
            str(job.get("apply_url") or ""), str(ordinal),
        ))
        source_record_key = "fresh:" + hashlib.sha256(material.encode()).hexdigest()
    job["source_record_key"] = source_record_key
    job["source_evidence"] = {
        "source_document_key": document_key,
        "source_sheet_key": sheet_key,
        "source_record_key": source_record_key,
        "original_row": job.get("_source_row_coordinate") or job.get("_source_row_number") or ordinal,
        "snapshot_path": capture["snapshot_path"],
        "snapshot_sha256": capture["payload_hash"],
        "captured_at": capture["captured_at"],
        "confidence": 1.0,
    }
    return job


def opening_rows(job):
    result = []
    for candidate in opening_normalization.candidates_for_record(job):
        candidate = dict(candidate)
        candidate.update({
            "parent_job_id": job["job_id"],
            "company": job.get("company") or "",
            "location": job.get("location") or "",
            "batch": job.get("batch") or "",
            "apply_url": job.get("apply_url") or "",
            "notice_url": job.get("notice_url") or "",
            "deadline_status": job.get("deadline_status") or "UNKNOWN",
            "source_record_key": job["source_record_key"],
            "source_evidence": job["source_evidence"],
        })
        result.append(candidate)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--coverage", default=str(
        ROOT / "reports/overnight/fallback/fresh_coverage_20260730.json"))
    parser.add_argument("--manifest", default=str(
        ROOT / "reports/overnight/manifest/full_dynamic_manifest_20260730.json"))
    parser.add_argument("--output-dir", default=str(
        ROOT / "reports/overnight/normalized/fresh_20260730"))
    args = parser.parse_args()
    coverage = load(args.coverage)
    manifest = load(args.manifest)
    source_ids = source_lookup(manifest)
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    items = []
    all_jobs = []
    all_openings = []
    all_leads = []
    errors = []
    for item in coverage.get("data_items") or []:
        capture = item.get("capture")
        if not item.get("fresh") or not capture:
            errors.append({"item": item, "error": "fresh_capture_missing"})
            continue
        snapshot = load(ROOT / capture["snapshot_path"])
        provider = item["provider"]
        sheet_key = item["source_sheet_key"]
        document_key = item["source_document_key"]
        source_id = source_ids.get((document_key, sheet_key)) or source_ids.get(
            (document_key, item["item_name"]))
        try:
            if provider == "wps":
                envelope, physical_rows = wps_envelope(snapshot)
            elif provider == "tencent":
                envelope, physical_rows = tencent_envelope(snapshot, sheet_key)
            elif provider == "feishu":
                envelope, physical_rows = feishu_envelope(snapshot, sheet_key)
            else:
                raise ValueError(f"unsupported_provider:{provider}")
            if item["classification"] == "company_lead_table":
                leads = collectors.parse_company_leads(envelope, source_id)
                jobs = []
            else:
                jobs = collectors.parse_tabular_export(envelope, source_id)
                leads = []
            structured = [
                classify_job(job, document_key, sheet_key, capture, ordinal)
                for ordinal, job in enumerate(jobs, start=1)
            ]
            openings = [opening for job in structured for opening in opening_rows(job)]
            artifact = {
                "schema_version": "jobradar.fresh-normalized/v1",
                "provider": provider,
                "source_id": source_id,
                "source_document_key": document_key,
                "source_sheet_key": sheet_key,
                "item_name": item["item_name"],
                "classification": item["classification"],
                "capture": capture,
                "counts": {
                    "physical_rows": physical_rows,
                    "source_records": len(structured),
                    "company_leads": len(leads),
                    "structured_jobs": len(structured),
                    "opening_candidates": len(openings),
                    "unknown_status": sum(
                        job["deadline_status"] == "UNKNOWN" for job in structured),
                },
                "structured_jobs": structured,
                "opening_candidates": openings,
                "company_leads": leads,
                "credential_data_persisted": False,
            }
            artifact_path = output_dir / (
                f"{provider}__{safe_name(document_key)}__{safe_name(sheet_key)}.json")
            artifact_hash = write(artifact_path, artifact)
            item_result = {
                "provider": provider,
                "source_id": source_id,
                "source_document_key": document_key,
                "source_sheet_key": sheet_key,
                "item_name": item["item_name"],
                "classification": item["classification"],
                **artifact["counts"],
                "artifact": str(artifact_path.relative_to(ROOT)),
                "artifact_sha256": artifact_hash,
                "status": "normalized",
            }
            items.append(item_result)
            all_jobs.extend(structured)
            all_openings.extend(openings)
            all_leads.extend(leads)
        except Exception as exc:
            errors.append({
                "provider": provider,
                "source_id": source_id,
                "source_document_key": document_key,
                "source_sheet_key": sheet_key,
                "item_name": item["item_name"],
                "error": f"{type(exc).__name__}:{exc}",
            })

    report = {
        "schema_version": "jobradar.fresh-normalization-report/v1",
        "opening_extraction_version": opening_normalization.EXTRACTION_VERSION,
        "items_expected": len(coverage.get("data_items") or []),
        "items_normalized": len(items),
        "items_failed": len(errors),
        "counts": {
            "physical_rows": sum(item["physical_rows"] for item in items),
            "source_records": len(all_jobs),
            "company_leads": len(all_leads),
            "structured_jobs": len(all_jobs),
            "opening_candidates": len(all_openings),
            "unknown_status": sum(job["deadline_status"] == "UNKNOWN" for job in all_jobs),
            "record_kinds": dict(Counter(job["record_kind"] for job in all_jobs)),
            "split_methods": dict(Counter(opening["method"] for opening in all_openings)),
        },
        "items": items,
        "errors": errors,
        "database_touched": False,
        "credential_data_persisted": False,
    }
    report_hash = write(output_dir / "normalization-report.json", report)
    print(json.dumps({
        "report": str((output_dir / "normalization-report.json").relative_to(ROOT)),
        "report_sha256": report_hash,
        "items_expected": report["items_expected"],
        "items_normalized": report["items_normalized"],
        "items_failed": report["items_failed"],
        "counts": report["counts"],
        "errors": errors,
    }, ensure_ascii=False, indent=2))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
