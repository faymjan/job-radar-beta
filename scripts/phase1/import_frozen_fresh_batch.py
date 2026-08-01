#!/usr/bin/env python3
"""Import one immutable Fresh batch through JobRadar's durable pipeline."""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit


ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "app"
sys.path.insert(0, str(APP))
HOST = "127.0.0.1"
PORT = 55441
DATABASE = "jobradar_full_refresh_20260730_test"
LOCAL_DATABASE = "jobradar_local"
EXPECTED_JOBS = 67135
EXPECTED_LEADS = 3823
FIXED_EMAILS = ("286512146@qq.com", "chowyeeh@qq.com", "faymeg@qq.com")


def guarded_target(database_url, allow_jobradar_local=False):
    parsed = urlsplit(str(database_url or "").strip())
    database = unquote(parsed.path.rsplit("/", 1)[-1]).strip()
    allowed_databases = {DATABASE}
    if allow_jobradar_local:
        allowed_databases.add(LOCAL_DATABASE)
    if (parsed.scheme not in ("postgres", "postgresql")
            or parsed.hostname != HOST or parsed.port != PORT
            or database not in allowed_databases):
        raise ValueError("refusing_database_outside_frozen_full_refresh_scope")
    return database


def runtime_data_dir(database):
    suffix = "local-sync" if database == LOCAL_DATABASE else "test"
    return ROOT / ".runtime" / f"full-refresh-{suffix}"


def stable_import_batch_id(source_id, batch_id):
    return f"{source_id}:frozen:{batch_id}"


def sha256_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_and_load_manifest(path):
    path = path.resolve()
    if ROOT not in path.parents:
        raise ValueError("manifest_outside_workspace")
    subprocess.run([
        "node", str(ROOT / "scripts/phase1/freeze_fresh_batch.mjs"),
        "--verify", str(path),
    ], cwd=ROOT, check=True, capture_output=True, text=True)
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if (manifest.get("frozen") is not True
            or manifest.get("credential_data_persisted") is not False
            or manifest.get("counts", {}).get("structured_jobs") != EXPECTED_JOBS
            or manifest.get("counts", {}).get("company_leads") != EXPECTED_LEADS):
        raise ValueError("frozen_manifest_gate_failed")
    return manifest


def load_artifacts(manifest):
    grouped = collections.defaultdict(lambda: {"jobs": [], "leads": [], "artifacts": []})
    for item in manifest["normalization"]["outputs"]:
        path = (ROOT / item["artifact"]).resolve()
        if ROOT not in path.parents or sha256_file(path) != item["artifact_sha256"]:
            raise ValueError(f"artifact_hash_mismatch:{item['artifact']}")
        artifact = json.loads(path.read_text(encoding="utf-8"))
        if artifact.get("credential_data_persisted") is not False:
            raise ValueError(f"artifact_credential_gate_failed:{item['artifact']}")
        source_id = artifact["source_id"]
        grouped[source_id]["jobs"].extend(artifact.get("structured_jobs") or [])
        grouped[source_id]["leads"].extend(artifact.get("company_leads") or [])
        grouped[source_id]["artifacts"].append(item["artifact"])
    jobs = sum(len(group["jobs"]) for group in grouped.values())
    leads = sum(len(group["leads"]) for group in grouped.values())
    if jobs != EXPECTED_JOBS or leads != EXPECTED_LEADS:
        raise ValueError(f"artifact_count_mismatch:{jobs}:{leads}")
    keys = [(source_id, str(job.get("source_record_key") or ""))
            for source_id, group in grouped.items() for job in group["jobs"]]
    if any(not key for _, key in keys) or len(keys) != len(set(keys)):
        raise ValueError("source_record_identity_not_unique")
    return grouped


def scalar(connection, statement, params=()):
    row = connection.execute(statement, params).fetchone()
    return row[0] if row else None


def password_fingerprints(connection):
    rows = connection.execute(
        "SELECT email,user_id,pwd_hash,pwd_salt FROM users WHERE email IN (?,?,?)",
        FIXED_EMAILS).fetchall()
    result = {}
    for row in rows:
        material = "\0".join(str(row[key]) for key in (
            "email", "user_id", "pwd_hash", "pwd_salt"))
        result[row["email"]] = hashlib.sha256(material.encode()).hexdigest()[:32]
    if set(result) != set(FIXED_EMAILS):
        raise RuntimeError("fixed_accounts_missing")
    return result


def database_counts(connection):
    tables = {
        "jobs": "jobs",
        "source_records": "source_record_current_identities",
        "compatibility_source_records": "job_source_records",
        "structured_openings": "job_openings",
        "canonical_jobs": "fusion_canonical_jobs",
        "canonical_links": "fusion_source_job_record",
        "raw_records": "raw_job_source_record",
        "employers": "employer_entities",
        "company_summaries": "company_public_summaries",
        "company_leads": "source_company_leads",
    }
    return {key: int(scalar(connection, f"SELECT COUNT(*) FROM {table}") or 0)
            for key, table in tables.items()}


def duplicate_locations(connection):
    """Verify the public location contract emits de-duplicated regions.

    Raw cells may intentionally repeat a province/city alias (for example
    ``北京/北京市``).  That is not a data error: the public contract must
    collapse it before display.  Validate the actual normalized output instead
    of rejecting the raw source text.
    """
    import public_contracts

    duplicates = 0
    for row in connection.execute(
            "SELECT job_id,location FROM jobs WHERE TRIM(COALESCE(location,''))<>''"):
        regions = public_contracts.normalize_regions(row["location"] or "")
        if len(regions) != len(set(regions)):
            duplicates += 1
    return duplicates


def backfill_source_identities(store, grouped):
    """Persist the source-record identity layer after durable job upserts.

    ``tasks.import_authorized_source_jobs`` owns the compatibility serving
    tables.  This adapter deliberately runs afterward so a source row that was
    resolved to an existing canonical/production job points at that actual
    job_id, while the original incoming id remains in ``incoming_job_id``.
    """
    connection = store.conn()
    inserted = updated = skipped = 0
    try:
        for source_id in sorted(grouped):
            for row_number, job in enumerate(grouped[source_id]["jobs"], start=1):
                source_record_key = store.stable_source_record_key(source_id, job)
                existing = connection.execute(
                    """SELECT source_record_key,canonical_job_id,content_hash,match_type,
                              match_confidence
                         FROM source_record_current_identities
                        WHERE source_id=? AND source_record_key=?""",
                    (source_id, source_record_key),
                ).fetchone()
                content_hash = store.source_record_content_hash(job)
                if existing is None:
                    action = "INSERT"
                    canonical_job_id = None
                    match_type = "NO_MATCH"
                    match_confidence = 0
                elif existing["content_hash"] == content_hash:
                    action = "SKIP"
                    canonical_job_id = existing["canonical_job_id"]
                    match_type = existing["match_type"] or "NO_MATCH"
                    match_confidence = existing["match_confidence"] or 0
                else:
                    action = "UPDATE"
                    canonical_job_id = existing["canonical_job_id"]
                    match_type = existing["match_type"] or "NO_MATCH"
                    match_confidence = existing["match_confidence"] or 0
                if canonical_job_id is None:
                    row = connection.execute(
                        """SELECT job_id FROM job_source_records
                            WHERE source_id=? AND source_record_key=?""",
                        (source_id, source_record_key),
                    ).fetchone()
                    # A source can contain multiple structured rows that
                    # normalize to one canonical job.  The compatibility
                    # table intentionally keeps the first source key for
                    # that job, so resolve later identities by their
                    # incoming job id when the exact stable key is absent.
                    if not row and job.get("job_id"):
                        row = connection.execute(
                            """SELECT job_id FROM job_source_records
                                WHERE source_id=? AND job_id=?
                                ORDER BY source_record_key LIMIT 1""",
                            (source_id, str(job["job_id"])),
                        ).fetchone()
                    if not row:
                        # The durable upsert may have resolved this incoming
                        # row to a canonical job before the compatibility
                        # table was written. Reuse the project's exact
                        # identity resolver; do not invent a fuzzy match.
                        resolved_job_id = store.resolve_upsert_job_id(
                            job, connection=connection)
                        if resolved_job_id and resolved_job_id != str(job.get("job_id") or ""):
                            row = connection.execute(
                                """SELECT job_id FROM jobs WHERE job_id=?""",
                                (resolved_job_id,),
                            ).fetchone()
                    if not row:
                        row = connection.execute(
                            """SELECT job_id FROM job_source_records
                                WHERE source_id=? AND import_batch_id=?
                                  AND source_row_number=?
                                ORDER BY source_record_key LIMIT 1""",
                            (source_id,
                             stable_import_batch_id(source_id, grouped[source_id]["_batch_id"]),
                             row_number),
                        ).fetchone()
                    if not row:
                        raise RuntimeError(
                            f"source_identity_missing_compatibility_row:{source_id}:{source_record_key}:{job.get('job_id') or ''}")
                    canonical_job_id = row["job_id"]
                store.upsert_source_record_identity(
                    source_id, source_record_key, job.get("job_id") or canonical_job_id,
                    canonical_job_id, job, action, match_type,
                    match_confidence=match_confidence, connection=connection)
                if action == "INSERT":
                    inserted += 1
                elif action == "UPDATE":
                    updated += 1
                else:
                    skipped += 1
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
    return {"inserted": inserted, "updated": updated, "skipped": skipped}


def quality_gates(connection, expected_lineage, opportunity_cte):
    lineage_missing = int(scalar(connection, """
        SELECT COUNT(*) FROM source_record_current_identities
         WHERE COALESCE(raw_json,'')=''
            OR COALESCE(raw_json::jsonb#>>'{source_evidence,lineage_complete}','false')<>'true'
            OR COALESCE(raw_json::jsonb#>>'{source_evidence,source_document_key}','')=''
            OR COALESCE(raw_json::jsonb#>>'{source_evidence,source_sheet_key}','')=''
            OR COALESCE(raw_json::jsonb#>>'{source_evidence,original_row}','')=''
    """) or 0)
    gates = {
        "job_source_orphans": int(scalar(connection, """SELECT COUNT(*)
            FROM job_source_records r LEFT JOIN jobs j USING(job_id)
            WHERE j.job_id IS NULL""") or 0),
        "source_identity_orphans": int(scalar(connection, """SELECT COUNT(*)
            FROM source_record_current_identities r
            LEFT JOIN jobs j ON j.job_id=r.canonical_job_id
            WHERE j.job_id IS NULL""") or 0),
        "canonical_link_orphans": int(scalar(connection, """SELECT COUNT(*)
            FROM fusion_source_job_record r LEFT JOIN fusion_canonical_jobs c USING(canonical_job_id)
            WHERE r.canonical_job_id IS NOT NULL AND c.canonical_job_id IS NULL""") or 0),
        "source_record_duplicate_groups": int(scalar(connection, """SELECT COUNT(*) FROM (
            SELECT source_id,source_record_key FROM source_record_current_identities
            GROUP BY source_id,source_record_key HAVING COUNT(*)>1) d""") or 0),
        "opening_duplicate_groups": int(scalar(connection, """SELECT COUNT(*) FROM (
            SELECT duplicate_key FROM job_openings
             WHERE review_status IN ('structured','verified')
               AND TRIM(COALESCE(duplicate_key,''))<>''
             GROUP BY duplicate_key HAVING COUNT(*)>1) d""") or 0),
        "lineage_missing": lineage_missing,
        "lineage_expected": expected_lineage,
        "location_duplicate_rows": duplicate_locations(connection),
        "company_detail_duplicate_job_ids": int(scalar(connection,
            opportunity_cte + """ SELECT COUNT(*) FROM (
                SELECT company_key(company),job_id FROM opportunities
                 GROUP BY company_key(company),job_id HAVING COUNT(*)>1) d""") or 0),
    }
    return gates


def compact_backfill(result):
    return {key: value for key, value in result.items()
            if key not in ("changes", "assessments")}


def materialize_company_entities(store, graduate_data):
    """Build source-backed employer entities before canonical job fusion."""
    assets = store.refresh_company_source_assets()
    entities = graduate_data.seed_employers()
    if not entities.get("enabled"):
        raise RuntimeError("employer_entity_mapping_disabled")
    mappings = graduate_data.seed_source_mappings()
    return assets, entities, mappings


def materialization_gate_failures(after):
    required = ("employers", "canonical_jobs", "canonical_links")
    return {f"{key}_empty": True for key in required if int(after.get(key) or 0) <= 0}


def run_pipeline(manifest, grouped, pass_number, expected_database=DATABASE):
    import company_public_quality
    import data_fusion
    import db
    import graduate_data
    import hybrid_jobs
    import source_registry
    import store
    import tasks
    from db.migrations.runner import apply_migrations, migration_status

    connection = db.get_connection()
    identity = dict(connection.execute(
        "SELECT current_database() database,inet_server_port() port").fetchone())
    if identity != {"database": expected_database, "port": PORT}:
        raise RuntimeError(f"database_identity_mismatch:{identity}")
    applied = apply_migrations(connection)
    migrations = migration_status(connection)
    before = database_counts(connection)
    passwords_before = password_fingerprints(connection)
    connection.close()

    imports = []
    failures = []
    imported_at = manifest["generated_at"]
    for source_id in sorted(grouped):
        group = grouped[source_id]
        group["_batch_id"] = manifest["batch_id"]
        try:
            if group["jobs"]:
                imports.append(tasks.import_authorized_source_jobs(
                    source_id, group["jobs"], origin="frozen_fresh_batch",
                    normalize_openings=False,
                    source_filename=f"{manifest['batch_id']}:{source_id}",
                    raw_record_count=len(group["jobs"]),
                    source_metadata={
                        "frozenBatchId": manifest["batch_id"],
                        "batchInputSha256": manifest["batch_input_sha256"],
                        "artifacts": group["artifacts"],
                    },
                    absence_eligible=False,
                    import_batch_id=stable_import_batch_id(
                        source_id, manifest["batch_id"]),
                    imported_at=imported_at,
                ))
            if group["leads"]:
                store.upsert_source_company_leads(source_id, group["leads"])
        except Exception as exc:
            failures.append({
                "source_id": source_id,
                "source_record_ids": [job.get("source_record_key")
                                      for job in group["jobs"]],
                "reason": f"{type(exc).__name__}:{exc}",
            })
    if failures:
        raise RuntimeError(json.dumps({"import_failures": failures}, ensure_ascii=False))

    identities = backfill_source_identities(store, grouped)
    openings = tasks.normalize_openings_after_ingest()
    source_assets = source_registry.discover_from_existing_jobs()
    company_assets, employer_entities, employer_source_mappings = (
        materialize_company_entities(store, graduate_data))
    fusion = data_fusion.run_fusion(company_limit=0, job_limit=0)
    deadlines = store.recompute_deadlines()
    initial_summaries = store.refresh_company_public_summaries(limit=0)
    connection = store.conn()
    quality = company_public_quality.backfill(
        connection, execute=True, now=store.now_iso(),
        bump_generation=store.bump_catalog_data_generation)
    connection.close()
    connection = store.conn()
    initial_tiers = company_public_quality.backfill_public_tiers(
        connection, execute=True, now=store.now_iso(),
        bump_generation=store.bump_catalog_data_generation)
    connection.close()
    summaries = store.refresh_company_public_summaries(limit=0)
    connection = store.conn()
    tiers = company_public_quality.backfill_public_tiers(
        connection, execute=True, now=store.now_iso(),
        bump_generation=store.bump_catalog_data_generation)
    tier_rerun = company_public_quality.backfill_public_tiers(
        connection, execute=False, now=store.now_iso())
    after = database_counts(connection)
    passwords_after = password_fingerprints(connection)
    gates = quality_gates(
        connection, EXPECTED_JOBS, store._opportunity_cte(hybrid=True))
    unknown = int(scalar(connection,
        "SELECT COUNT(*) FROM jobs WHERE deadline_status='UNKNOWN'") or 0)
    possible = int(scalar(connection,
        "SELECT COUNT(*) FROM fusion_source_job_record WHERE match_type='POSSIBLE_MATCH'") or 0)
    confirmed = int(scalar(connection, """SELECT COUNT(*) FROM fusion_source_job_record
        WHERE match_type IN ('EXACT_MATCH','HIGH_CONFIDENCE')""") or 0)
    connection.close()

    catalog = store.get_job_catalog_stats(hybrid=True)
    public_jobs = store.get_public_opportunity_total(hybrid=True)
    active_jobs = catalog["activeVisibleRows"]
    db.close_pool()

    gate_failures = {key: value for key, value in gates.items()
                     if key not in ("lineage_expected",) and value != 0}
    if after["source_records"] != EXPECTED_JOBS:
        gate_failures["source_record_count"] = after["source_records"]
    gate_failures.update(materialization_gate_failures(after))
    if passwords_before != passwords_after:
        gate_failures["password_fingerprints_changed"] = True
    if tier_rerun["changedTotal"]:
        gate_failures["company_tier_not_at_fixed_point"] = tier_rerun["changedTotal"]
    if any(item["state"] != "APPLIED" for item in migrations):
        gate_failures["migration_not_applied"] = True
    if gate_failures:
        raise RuntimeError(json.dumps({"quality_gate_failures": gate_failures}, ensure_ascii=False))

    return {
        "pass": pass_number,
        "batch_id": manifest["batch_id"],
        "database": identity,
        "migrations_applied_now": applied,
        "before": before,
        "after": after,
        "delta": {key: after[key] - before[key] for key in after},
        "imports": imports,
        "failures": failures,
        "source_identity_backfill": identities,
        "openings": openings,
        "fusion": fusion,
        "deadlines_recomputed": deadlines,
        "hybrid": {
            "public_jobs": public_jobs,
            "active_public_jobs": active_jobs,
            "confirmed_production_jobs": hybrid_jobs._count_confirmed_production_jobs(),
            "confirmed_duplicate_links": confirmed,
            "possible_matches": possible,
            "unknown_deadline": unknown,
        },
        "source_assets": source_assets.get("assets"),
        "company_assets": company_assets,
        "employer_entities": employer_entities,
        "employer_source_mappings": employer_source_mappings,
        "initial_company_summaries": initial_summaries,
        "company_summaries": summaries,
        "company_quality": compact_backfill(quality),
        "initial_company_tiers": compact_backfill(initial_tiers),
        "company_tiers": compact_backfill(tiers),
        "company_tier_safe_rerun_changed": tier_rerun["changedTotal"],
        "quality_gates": gates,
        "password_fingerprints_before": passwords_before,
        "password_fingerprints_after": passwords_after,
        "provisioning_run": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--pass-number", type=int, choices=(1, 2), required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument(
        "--allow-jobradar-local-sync", action="store_true",
        help="Explicitly allow the frozen batch to update jobradar_local on 127.0.0.1:55441",
    )
    args = parser.parse_args()
    target_database = guarded_target(
        args.database_url,
        allow_jobradar_local=args.allow_jobradar_local_sync,
    )
    os.environ.update({
        "DATABASE_BACKEND": "postgresql", "DATABASE_URL": args.database_url,
        "DB_STATEMENT_TIMEOUT": "900000",
        # Keep importer-side reports/cache state inside the project runtime
        # boundary; the PostgreSQL database remains the sole durable target.
        "JOBRADAR_DATA_DIR": str(runtime_data_dir(target_database)),
        "ENABLE_HYBRID_JOB_READ": "1",
    })
    manifest = verify_and_load_manifest(Path(args.manifest))
    grouped = load_artifacts(manifest)
    payload = run_pipeline(
        manifest, grouped, args.pass_number,
        expected_database=target_database,
    )
    output = Path(args.output).resolve()
    if ROOT not in output.parents:
        raise SystemExit("output_outside_workspace")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n",
                      encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    raise SystemExit(main())
