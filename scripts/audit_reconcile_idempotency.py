#!/usr/bin/env python3
"""Capture row-level evidence for repeated real-snapshot reconciliation."""

from __future__ import annotations

import argparse
import csv
import datetime
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unicodedata


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
DEFAULT_SNAPSHOT = os.path.join(ROOT, "reports", "nondemo_snapshot_evidence.json")
BUSINESS_FIELDS = {
    "company", "position", "location", "industry", "industry_basis",
    "company_nature", "company_nature_basis", "batch", "jiebie_years",
    "requirements", "apply_url", "apply_instruction", "notice_url",
    "deadline_status", "days_left", "deadline_at", "deadline_raw",
    "deadline_evidence", "recruit_status", "job_collection", "record_kind",
    "source_job_id", "requisition_id", "canonical_url", "company_domain",
    "normalized_position", "normalized_location", "body_fingerprint",
    "sources", "discovery_sources", "verification_sources", "active",
    "job_id", "source_job_key",
}
TECHNICAL_FIELDS = {
    "first_seen_at", "last_seen_at", "last_change_at",
    "last_successful_snapshot_at", "imported_at", "import_batch_id",
    "source_filename", "source_row_number", "updated_at", "created_at",
    "processed_at", "checked_at", "tracing_id", "migration_metadata",
    "last_uploaded_by",
}
EMPTY_EQUIVALENT_FIELDS = {
    "location", "industry", "industry_basis", "company_nature",
    "company_nature_basis", "batch", "requirements", "apply_url",
    "apply_instruction", "notice_url", "deadline_at", "deadline_raw",
    "deadline_evidence", "recruit_status", "source_job_id", "requisition_id",
    "canonical_url", "company_domain", "normalized_location",
}
JSON_SET_FIELDS = {
    "jiebie_years", "sources", "discovery_sources", "verification_sources",
}


def _text(value):
    return re.sub(r"\s+", " ", unicodedata.normalize(
        "NFKC", str(value or ""))).strip()


def _canonical_json(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            return _text(value)
    if isinstance(value, dict):
        return {key: _canonical_json(value[key]) for key in sorted(value)}
    if isinstance(value, list):
        normalized = [_canonical_json(item) for item in value]
        return sorted(normalized, key=lambda item: json.dumps(
            item, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    if value is None:
        return None
    return value


def normalize_field(field, value):
    if field in JSON_SET_FIELDS:
        if value in (None, ""):
            return []
        return _canonical_json(value)
    if field in EMPTY_EQUIVALENT_FIELDS and value is None:
        return ""
    if isinstance(value, str):
        return _text(value)
    return value


def normalized_diff(before, after):
    result = {}
    for field in sorted(set(before) | set(after)):
        old = normalize_field(field, before.get(field))
        new = normalize_field(field, after.get(field))
        if old != new:
            result[field] = {"before": old, "after": new}
    return result


def connect(path):
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    return connection


def rows_by_key(connection, table, keys):
    rows = connection.execute(f'SELECT * FROM "{table}"').fetchall()
    return {
        tuple(row[key] for key in keys): dict(row)
        for row in rows
    }


def business_row_changed(before, after):
    return bool(set(normalized_diff(before, after)) - TECHNICAL_FIELDS)


def run_metrics(before, after):
    sources_before = rows_by_key(
        before, "source_record_current_identities",
        ("source_id", "source_record_key"))
    sources_after = rows_by_key(
        after, "source_record_current_identities",
        ("source_id", "source_record_key"))
    jobs_before = rows_by_key(before, "jobs", ("job_id",))
    jobs_after = rows_by_key(after, "jobs", ("job_id",))
    openings_before = rows_by_key(
        before, "job_openings", ("opening_id",))
    openings_after = rows_by_key(
        after, "job_openings", ("opening_id",))
    occurrences_before = rows_by_key(
        before, "job_source_occurrences", ("source_id", "source_job_key"))
    occurrences_after = rows_by_key(
        after, "job_source_occurrences", ("source_id", "source_job_key"))
    source_common = set(sources_before) & set(sources_after)
    job_common = set(jobs_before) & set(jobs_after)
    opening_common = set(openings_before) & set(openings_after)
    occurrence_common = set(occurrences_before) & set(occurrences_after)
    source_changed = sum(
        business_row_changed(sources_before[key], sources_after[key])
        for key in source_common)
    job_changed = sum(
        business_row_changed(jobs_before[key], jobs_after[key])
        for key in job_common)
    opening_changed = sum(
        business_row_changed(openings_before[key], openings_after[key])
        for key in opening_common)
    technical_refreshes = sum(
        sources_before[key].get("last_seen_at")
        != sources_after[key].get("last_seen_at")
        for key in source_common)
    new_occurrences = set(occurrences_after) - set(occurrences_before)
    activated = sum(
        int(occurrences_after[key].get("active") or 0) == 1
        for key in new_occurrences)
    activated += sum(
        int(occurrences_before[key].get("active") or 0) == 0
        and int(occurrences_after[key].get("active") or 0) == 1
        for key in occurrence_common)
    deactivated = sum(
        int(occurrences_before[key].get("active") or 0) == 1
        and int(occurrences_after[key].get("active") or 0) == 0
        for key in occurrence_common)
    new_jobs = len(set(jobs_after) - set(jobs_before))
    return {
        "new_source_records": len(set(sources_after) - set(sources_before)),
        "changed_source_records": source_changed,
        "new_split_jobs": len(set(openings_after) - set(openings_before)),
        "changed_split_jobs": opening_changed,
        "new_canonical_jobs": new_jobs,
        "changed_canonical_jobs": job_changed,
        "new_occurrences": len(new_occurrences),
        "active_occurrence_increase": activated,
        "deactivated_occurrences": deactivated,
        "business_changes": new_jobs + job_changed,
        "technical_identity_refreshes": technical_refreshes,
    }


def rows_for_job(connection, table, job_id):
    columns = {row[1] for row in connection.execute(
        f'PRAGMA table_info("{table}")').fetchall()}
    predicates, params = [], []
    for field in ("job_id", "incoming_job_id", "canonical_job_id",
                  "production_job_id"):
        if field in columns:
            predicates.append(f"{field}=?")
            params.append(job_id)
    if not predicates:
        return []
    return [dict(row) for row in connection.execute(
        f'SELECT * FROM "{table}" WHERE ' + " OR ".join(predicates),
        params).fetchall()]


def source_context(connection, job_id, source_id="", source_job_key=""):
    records = rows_for_job(connection, "job_source_records", job_id)
    matches = rows_for_job(connection, "sync_job_match_audit", job_id)
    if source_id:
        records = [row for row in records if row.get("source_id") == source_id]
        matches = [row for row in matches if row.get("source_id") == source_id]
    record = records[0] if records else {}
    match = matches[0] if matches else {}
    return {
        "source_id": source_id or record.get("source_id") or match.get("source_id") or "",
        "source_record_key": record.get("source_record_key")
            or match.get("source_record_key") or "",
        "legacy_job_id": match.get("incoming_job_id") or job_id,
        "canonical_job_id": match.get("canonical_job_id") or job_id,
        "occurrence_id": (
            f"{source_id}:{source_job_key}" if source_id and source_job_key else ""),
        "source_records": records,
        "match_audits": matches,
    }


def classify_diff(diff):
    fields = set(diff)
    business = sorted(fields & BUSINESS_FIELDS)
    technical = sorted(fields & TECHNICAL_FIELDS)
    other = sorted(fields - BUSINESS_FIELDS - TECHNICAL_FIELDS)
    return {
        "business_fields": business,
        "technical_fields": technical,
        "other_fields": other,
        "change_class": "BUSINESS" if business else "TECHNICAL",
    }


def backup_database(source_path, target_path):
    source = connect(source_path)
    target = sqlite3.connect(target_path)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()


def result_row(kind, table, key, before, after, context, trigger, dedup_key):
    diff = normalized_diff(before or {}, after or {})
    return {
        "kind": kind,
        "table": table,
        "primary_key": key,
        **context,
        "before": before,
        "after": after,
        "normalized_diff": diff,
        **classify_diff(diff),
        "trigger": trigger,
        "dedup_key": dedup_key,
    }


def run_command(args, env):
    result = subprocess.run(
        [sys.executable, "job_radar.py", *args], cwd=APP, env=env,
        capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(result.stdout + result.stderr)
    return result.stdout


def write_csv(path, evidence):
    fields = (
        "kind", "table", "primary_key", "source_id", "source_record_key",
        "legacy_job_id", "canonical_job_id", "occurrence_id",
        "change_class", "business_fields", "technical_fields", "other_fields",
        "dedup_key", "trigger", "normalized_diff",
    )
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in evidence:
            item = {field: row.get(field, "") for field in fields}
            for field in ("business_fields", "technical_fields", "other_fields",
                          "normalized_diff"):
                item[field] = json.dumps(
                    item[field], ensure_ascii=False, sort_keys=True)
            writer.writerow(item)


def write_deactivation_csv(path, before, after, snapshot):
    before_rows = rows_by_key(
        before, "job_source_occurrences", ("source_id", "source_job_key"))
    after_rows = rows_by_key(
        after, "job_source_occurrences", ("source_id", "source_job_key"))
    source_names = {
        "td1": "腾讯文档·2027届校招信息汇总表",
        "td4": "腾讯文档·2027秋招提前批+正式批",
        "fs24": "飞书·24-26届校招",
        "xiaolin": "飞书·小林多附表",
    }
    fields = (
        "source_id", "source_name", "occurrence_id", "source_job_key",
        "job_id", "company", "position", "last_seen_at", "missing_count",
        "snapshot_status", "snapshot_is_complete", "source_sync_healthy",
        "requires_login", "authorization_valid", "schema_parse_success",
        "row_count_valid", "absence_means_inactive", "explicitly_closed",
        "active_in_other_sources", "canonical_redirect", "classification",
        "audit_reason",
    )
    deactivated = [
        (key, before_rows[key], after_rows[key])
        for key in sorted(set(before_rows) & set(after_rows))
        if int(before_rows[key].get("active") or 0) == 1
        and int(after_rows[key].get("active") or 0) == 0
    ]
    sources = snapshot.get("sources") or {}
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for (source_id, source_job_key), old, new in deactivated:
            job_id = new.get("job_id") or old.get("job_id") or ""
            job = after.execute(
                "SELECT company,position,deadline_status FROM jobs WHERE job_id=?",
                (job_id,),
            ).fetchone()
            other_active = after.execute(
                """SELECT COUNT(*) FROM job_source_occurrences
                    WHERE job_id=? AND source_id<>? AND active=1""",
                (job_id, source_id),
            ).fetchone()[0]
            match = after.execute(
                """SELECT match_type,incoming_job_id,canonical_job_id
                    FROM sync_job_match_audit
                    WHERE source_id=? AND canonical_job_id=?
                    ORDER BY created_at DESC LIMIT 1""",
                (source_id, job_id),
            ).fetchone()
            spec = sources.get(source_id) or {}
            explicitly_closed = bool(
                job and job["deadline_status"] in ("EXPIRED", "OFFICIAL_CLOSED"))
            if explicitly_closed:
                classification = "CONFIRMED_ALREADY_ENDED"
            elif int(other_active or 0) > 0:
                classification = "STILL_ACTIVE_IN_OTHER_SOURCE"
            else:
                classification = "SOURCE_INCOMPLETE_CANNOT_DEACTIVATE"
            writer.writerow({
                "source_id": source_id,
                "source_name": source_names.get(source_id, source_id),
                "occurrence_id": f"{source_id}:{source_job_key}",
                "source_job_key": source_job_key,
                "job_id": job_id,
                "company": job["company"] if job else "",
                "position": job["position"] if job else "",
                "last_seen_at": old.get("last_seen_at") or "",
                "missing_count": "NOT_TRACKED_BY_LEGACY_FINALIZER",
                "snapshot_status": spec.get("status") or "",
                "snapshot_is_complete": spec.get("is_complete"),
                "source_sync_healthy": spec.get("status") == "complete_success",
                "requires_login": True,
                "authorization_valid": spec.get("authorization_valid"),
                "schema_parse_success": spec.get("schema_parse_success"),
                "row_count_valid": spec.get("row_count_valid"),
                "absence_means_inactive": spec.get("absence_means_inactive"),
                "explicitly_closed": explicitly_closed,
                "active_in_other_sources": int(other_active or 0),
                "canonical_redirect": (
                    f"{match['incoming_job_id']}->{match['canonical_job_id']}"
                    if match and match["incoming_job_id"] != match["canonical_job_id"] else ""),
                "classification": classification,
                "audit_reason": (
                    "status=ok is not COMPLETE_SUCCESS; completeness, authorization, "
                    "schema, row-count and absence-semantics evidence are absent"),
            })
    return len(deactivated)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--snapshot", default=DEFAULT_SNAPSHOT)
    parser.add_argument(
        "--report-prefix",
        default=os.path.join(ROOT, "reports", "reconcile_idempotency_evidence"))
    parser.add_argument("--keep-work-dir", action="store_true")
    parser.add_argument(
        "--deactivation-report",
        default=os.path.join(ROOT, "reports", "occurrence_deactivation_992.csv"))
    args = parser.parse_args()
    if not os.path.isfile(args.snapshot):
        raise SystemExit(f"snapshot not found: {args.snapshot}")

    work_dir = tempfile.mkdtemp(prefix="jobradar_reconcile_audit_")
    data_dir = os.path.join(work_dir, "data")
    os.makedirs(data_dir, exist_ok=True)
    environment = dict(os.environ)
    environment.update({
        "SESSION_SECRET": "reconcile-audit-session-secret",
        "SIGN_SECRET": "reconcile-audit-sign-secret",
        "CSRF_SECRET": "reconcile-audit-csrf-secret",
        "SYNC_SECRET": "reconcile-audit-sync-secret",
        "JOBRADAR_DATA_DIR": data_dir,
        "JOBRADAR_RECONCILE_MODE": "1",
        "SECURE_COOKIE": "0",
        "PYTHONPATH": APP,
        "PYTHONPYCACHEPREFIX": os.path.join(work_dir, "pycache"),
    })
    os.environ.update(environment)
    sys.path.insert(0, APP)
    import tasks

    database_path = os.path.join(data_dir, "job-radar-beta.sqlite3")
    baseline_path = os.path.join(work_dir, "baseline.sqlite3")
    first_path = os.path.join(work_dir, "after_first.sqlite3")
    second_path = os.path.join(work_dir, "after_second.sqlite3")
    snapshot_path = os.path.join(work_dir, "snapshot.json")
    shutil.copyfile(args.snapshot, snapshot_path)
    try:
        run_command(("initdb",), environment)
        baseline_output = run_command(("import-baseline",), environment)
        backup_database(database_path, baseline_path)
        first = tasks.process_client_snapshot(snapshot_path)
        backup_database(database_path, first_path)
        second = tasks.process_client_snapshot(snapshot_path)
        backup_database(database_path, second_path)
        third = tasks.process_client_snapshot(snapshot_path)

        baseline = connect(baseline_path)
        before = connect(first_path)
        after = connect(second_path)
        after_third = connect(database_path)
        try:
            jobs_before = rows_by_key(before, "jobs", ("job_id",))
            jobs_after = rows_by_key(after, "jobs", ("job_id",))
            occurrences_before = rows_by_key(
                before, "job_source_occurrences", ("source_id", "source_job_key"))
            occurrences_after = rows_by_key(
                after, "job_source_occurrences", ("source_id", "source_job_key"))
            new_job_keys = sorted(set(jobs_after) - set(jobs_before))
            changed_job_keys = sorted(
                key for key in set(jobs_before) & set(jobs_after)
                if normalized_diff(jobs_before[key], jobs_after[key]))
            new_occurrence_keys = sorted(
                key for key in set(occurrences_after) - set(occurrences_before)
                if int(occurrences_after[key].get("active") or 0) == 1)
            jobs_third = rows_by_key(after_third, "jobs", ("job_id",))
            occurrences_third = rows_by_key(
                after_third, "job_source_occurrences",
                ("source_id", "source_job_key"))
            third_new_jobs = sorted(set(jobs_third) - set(jobs_after))
            third_changed_jobs = sorted(
                key for key in set(jobs_after) & set(jobs_third)
                if normalized_diff(jobs_after[key], jobs_third[key]))
            third_new_occurrences = sorted(
                key for key in set(occurrences_third) - set(occurrences_after)
                if int(occurrences_third[key].get("active") or 0) == 1)
            identities_second = rows_by_key(
                after, "source_record_current_identities",
                ("source_id", "source_record_key"))
            identities_third = rows_by_key(
                after_third, "source_record_current_identities",
                ("source_id", "source_record_key"))
            technical_refreshes = sum(
                1 for key in set(identities_second) & set(identities_third)
                if identities_second[key].get("last_seen_at")
                != identities_third[key].get("last_seen_at"))
            with open(snapshot_path, "r", encoding="utf-8") as handle:
                snapshot_payload = json.load(handle)
            deactivation_count = write_deactivation_csv(
                args.deactivation_report, after, after_third, snapshot_payload)

            evidence = []
            for key in new_job_keys:
                job_id = key[0]
                context = source_context(after, job_id)
                evidence.append(result_row(
                    "NEW_JOB", "jobs", job_id, None, jobs_after[key], context,
                    "tasks.process_client_snapshot -> store.upsert_job INSERT jobs",
                    f"jobs.job_id={job_id}"))
            for key in changed_job_keys:
                job_id = key[0]
                context = source_context(after, job_id)
                evidence.append(result_row(
                    "CHANGED_JOB", "jobs", job_id, jobs_before[key], jobs_after[key],
                    context,
                    "tasks.process_client_snapshot -> store.upsert_job UPDATE jobs",
                    f"jobs.job_id={job_id}"))
            for key in new_occurrence_keys:
                source_id, source_job_key = key
                occurrence = occurrences_after[key]
                job_id = occurrence["job_id"]
                context = source_context(
                    after, job_id, source_id=source_id,
                    source_job_key=source_job_key)
                evidence.append(result_row(
                    "NEW_ACTIVE_OCCURRENCE", "job_source_occurrences",
                    f"{source_id}|{source_job_key}", None, occurrence, context,
                    "tasks.process_client_snapshot -> store.upsert_source_occurrence INSERT",
                    f"(source_id,source_job_key)=({source_id},{source_job_key})"))

            report = {
                "generated_at": datetime.datetime.now(
                    datetime.timezone.utc).isoformat(),
                "snapshot": os.path.relpath(args.snapshot, ROOT),
                "baseline_output": baseline_output.strip(),
                "first_result": {
                    "new": first[0], "changed": first[1], "event": first[3],
                    "push_new": first[4], "push_changed": first[5],
                },
                "second_result": {
                    "new": second[0], "changed": second[1], "event": second[3],
                    "push_new": second[4], "push_changed": second[5],
                },
                "third_result": {
                    "new": third[0], "changed": third[1], "event": third[3],
                    "push_new": third[4], "push_changed": third[5],
                },
                "run_metrics": {
                    "first": run_metrics(baseline, before),
                    "second": run_metrics(before, after),
                    "third": run_metrics(after, after_third),
                },
                "counts": {
                    "new_jobs": len(new_job_keys),
                    "changed_jobs": len(changed_job_keys),
                    "new_active_occurrences": len(new_occurrence_keys),
                    "third_new_jobs": len(third_new_jobs),
                    "third_changed_jobs": len(third_changed_jobs),
                    "third_new_active_occurrences": len(third_new_occurrences),
                    "third_technical_identity_refreshes": technical_refreshes,
                    "third_deactivated_occurrences": deactivation_count,
                },
                "evidence": evidence,
                "work_dir": work_dir if args.keep_work_dir else "removed",
            }
            os.makedirs(os.path.dirname(args.report_prefix), exist_ok=True)
            with open(args.report_prefix + ".json", "w", encoding="utf-8") as handle:
                json.dump(report, handle, ensure_ascii=False, indent=2, sort_keys=True)
            write_csv(args.report_prefix + ".csv", evidence)
            print(json.dumps({
                "first": report["first_result"],
                "second": report["second_result"],
                "third": report["third_result"],
                "runMetrics": report["run_metrics"],
                "counts": report["counts"],
                "json": args.report_prefix + ".json",
                "csv": args.report_prefix + ".csv",
                "deactivationCsv": args.deactivation_report,
                "workDir": report["work_dir"],
            }, ensure_ascii=False, indent=2))
        finally:
            after_third.close()
            after.close()
            before.close()
            baseline.close()
    finally:
        if not args.keep_work_dir:
            shutil.rmtree(work_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
