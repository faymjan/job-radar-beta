# -*- coding: utf-8 -*-
"""Non-destructive company-by-company source ownership migration.

The legacy ``jobs`` and document ingestion path remain the production read
model. Shadow synchronization writes only the additive tables defined here.
Promotion is an explicit superadmin action and never deletes legacy evidence.
"""
import hashlib
import json
import os
import secrets
import urllib.error

import config
import store


MIGRATION_STATES = {
    "LEGACY_ONLY", "SHADOW_SYNC", "READY_TO_SWITCH", "OFFICIAL_PRIMARY",
    "FALLBACK_ACTIVE", "PAUSED", "ROLLBACK_REQUIRED",
}
SYNC_OUTCOMES = {
    "REQUEST_FAILED", "TIMEOUT", "BLOCKED", "PARSER_FAILED",
    "SCHEMA_CHANGED", "PARTIAL_RESULT", "EMPTY_RESULT_ANOMALY",
    "COMPLETE_SUCCESS", "JOB_CONFIRMED_CLOSED",
}
SHADOW_STATES = {"SHADOW_SYNC", "READY_TO_SWITCH"}
OFFICIAL_STATES = {"OFFICIAL_PRIMARY", "FALLBACK_ACTIVE"}
LEGACY_SOURCE_IDS = tuple(source["id"] for source in config.SOURCES)


def _stable_id(prefix, *parts):
    digest = hashlib.sha256("\0".join(str(part or "") for part in parts).encode("utf-8")).hexdigest()
    return f"{prefix}_{digest[:24]}"


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _loads(value, fallback=None):
    try:
        return json.loads(value or "")
    except (TypeError, ValueError):
        return [] if fallback is None else fallback


def _active_deadline_sql(alias="j"):
    return f"COALESCE({alias}.deadline_status,'UNKNOWN') NOT IN ('EXPIRED','OFFICIAL_CLOSED','CLOSED')"


def _source_type(source_id):
    if source_id in LEGACY_SOURCE_IDS:
        return "spreadsheet"
    if source_id.startswith("ats:"):
        return "ats"
    if source_id.startswith("official:") or source_id.startswith("company:"):
        return "company_website"
    return "public_platform"


def _company_legacy_sources(c, company_id):
    placeholders = ",".join("?" for _ in LEGACY_SOURCE_IDS)
    rows = c.execute(
        f"""SELECT DISTINCT r.source_id
              FROM job_source_records r
             WHERE r.source_id IN ({placeholders})
               AND company_key(r.company)=?
             ORDER BY r.source_id""",
        (*LEGACY_SOURCE_IDS, company_id),
    ).fetchall()
    return [row["source_id"] for row in rows]


def get_company_migration(company_id):
    c = store.conn()
    row = c.execute(
        "SELECT * FROM company_source_migrations WHERE company_id=?", (company_id,)
    ).fetchone()
    c.close()
    if not row:
        return None
    item = dict(row)
    item["legacy_source_ids"] = _loads(item.get("legacy_source_ids"))
    item["fallback_source_ids"] = _loads(item.get("fallback_source_ids"))
    return item


def get_source_migrations(source_id):
    c = store.conn()
    rows = c.execute(
        """SELECT m.* FROM company_source_migrations m
             JOIN company_migration_sources x ON x.company_id=m.company_id
            WHERE x.source_id=? AND x.enabled=1
            ORDER BY m.company_name""",
        (source_id,),
    ).fetchall()
    c.close()
    return [dict(row) for row in rows]


def source_sync_mode(source_id):
    states = {row["migration_state"] for row in get_source_migrations(source_id)}
    if states & SHADOW_STATES:
        return "shadow"
    if states & OFFICIAL_STATES:
        return "official"
    if states:
        return "paused"
    return "legacy"


def _upsert_migration(c, company_id, company_name, source_id, actor_user_id, state):
    ts = store.now_iso()
    current = c.execute(
        "SELECT * FROM company_source_migrations WHERE company_id=?", (company_id,)
    ).fetchone()
    legacy_sources = _company_legacy_sources(c, company_id)
    fallback_sources = list(dict.fromkeys([*legacy_sources, source_id] if source_id else legacy_sources))
    if current:
        c.execute(
            """UPDATE company_source_migrations
                  SET company_name=?,official_source_id=COALESCE(official_source_id,?),
                      legacy_source_ids=?,fallback_source_ids=?,updated_at=?
                WHERE company_id=?""",
            (company_name, source_id, _json(legacy_sources), _json(fallback_sources), ts, company_id),
        )
        return dict(current), False
    c.execute(
        """INSERT INTO company_source_migrations(
             company_id,company_name,migration_state,previous_state,official_source_id,
             legacy_source_ids,fallback_source_ids,state_version,rollback_ready,
             created_at,updated_at)
           VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
        (company_id, company_name, state, "LEGACY_ONLY", source_id,
         _json(legacy_sources), _json(fallback_sources), 1, 1, ts, ts),
    )
    c.execute(
        """INSERT INTO company_migration_events(
             company_id,from_state,to_state,state_version,actor_user_id,reason,metadata_json,created_at)
           VALUES(?,?,?,?,?,?,?,?)""",
        (company_id, "LEGACY_ONLY", state, 1, actor_user_id,
         "first_shadow_batch_enrollment", _json({"sourceId": source_id}), ts),
    )
    return None, True


def enroll_company(company_id, company_name, source_id, actor_user_id="system",
                   state="SHADOW_SYNC"):
    if state not in ("LEGACY_ONLY", "SHADOW_SYNC", "PAUSED"):
        raise ValueError("invalid_enrollment_state")
    c = store.conn()
    try:
        source = c.execute(
            "SELECT source_id FROM company_source_registry WHERE source_id=?", (source_id,)
        ).fetchone()
        if not source:
            raise ValueError("source_not_found")
        _current, created = _upsert_migration(
            c, company_id, company_name, source_id, actor_user_id, state)
        ts = store.now_iso()
        c.execute(
            """INSERT INTO company_migration_sources(
                 company_id,source_id,source_role,enabled,created_at,updated_at)
               VALUES(?,?,?,?,?,?)
               ON CONFLICT(company_id,source_id) DO UPDATE SET
                 enabled=1,source_role=excluded.source_role,updated_at=excluded.updated_at""",
            (company_id, source_id, "official_candidate", 1, ts, ts),
        )
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()
    return {"created": created, "migration": get_company_migration(company_id)}


def _candidate_source(c, asset):
    if asset.get("canonical_source_id"):
        return asset["canonical_source_id"]
    row = c.execute(
        """SELECT source_id FROM company_source_registry
            WHERE ats_type=? AND COALESCE(tenant_key,'')=COALESCE(?, '')
              AND company_domain=?
            ORDER BY CASE review_status WHEN 'verified' THEN 0 ELSE 1 END,created_at
            LIMIT 1""",
        (asset["detected_ats_type"], asset.get("tenant_key") or "",
         asset.get("best_evidence_domain") or ""),
    ).fetchone()
    return row["source_id"] if row else ""


def seed_first_shadow_batch(limit=None, actor_user_id="system", dry_run=False):
    """Select at most 20 evidence-backed companies without changing serving data."""
    limit = max(1, min(int(limit or config.SOURCE_MIGRATION_BATCH_SIZE), 20))
    c = store.conn()
    supported = ("greenhouse", "lever", "ashby", "workday", "smartrecruiters", "workable")
    placeholders = ",".join("?" for _ in supported)
    assets = [
        dict(row) for row in c.execute(
            f"""SELECT * FROM company_source_assets
                 WHERE official_source_status IN ('verified','ats_candidate')
                   AND detected_ats_type IN ({placeholders})
                 ORDER BY CASE official_source_status WHEN 'verified' THEN 0 ELSE 1 END,
                          current_open_job_count DESC,recruitment_record_count DESC,company_name
                 LIMIT ?""",
            (*supported, limit),
        ).fetchall()
    ]
    c.close()
    planned = []
    for asset in assets:
        lookup = store.conn()
        source_id = _candidate_source(lookup, asset)
        lookup.close()
        if not source_id:
            tenant = str(asset.get("tenant_key") or "").strip()
            ats_type = str(asset.get("detected_ats_type") or "").strip()
            source_id = f"ats:{ats_type}:{tenant.lower()}"
            if not dry_run:
                status, _row = store.upsert_company_source({
                    "source_id": source_id,
                    "company_id": asset["company_id"],
                    "company_name": asset["company_name"],
                    "company_domain": asset.get("best_evidence_domain") or "",
                    "careers_url": asset.get("best_evidence_url") or "",
                    "ats_type": ats_type,
                    "tenant_key": tenant,
                    "source_priority": 40,
                    "discovery_source": "first_shadow_batch",
                    "review_status": "verified",
                    "sync_enabled": True,
                }, actor_user_id=actor_user_id)
                if status == "duplicate":
                    duplicate_connection = store.conn()
                    duplicate = duplicate_connection.execute(
                        """SELECT source_id FROM company_source_registry
                            WHERE ats_type=? AND COALESCE(tenant_key,'')=COALESCE(?, '')
                              AND company_domain=? LIMIT 1""",
                        (ats_type, tenant, asset.get("best_evidence_domain") or ""),
                    ).fetchone()
                    duplicate_connection.close()
                    source_id = duplicate["source_id"] if duplicate else ""
                elif status != "ok":
                    source_id = ""
        planned.append({
            "companyId": asset["company_id"],
            "companyName": asset["company_name"],
            "sourceId": source_id,
            "atsType": asset["detected_ats_type"],
            "evidenceUrl": asset.get("best_evidence_url") or "",
        })
        if dry_run or not source_id:
            continue
        company_connection = store.conn()
        try:
            _upsert_migration(
                company_connection, asset["company_id"], asset["company_name"],
                source_id, actor_user_id, "SHADOW_SYNC")
            ts = store.now_iso()
            company_connection.execute(
                """INSERT INTO company_migration_sources(
                     company_id,source_id,source_role,enabled,created_at,updated_at)
                   VALUES(?,?,?,?,?,?)
                   ON CONFLICT(company_id,source_id) DO UPDATE SET
                     enabled=1,updated_at=excluded.updated_at""",
                (asset["company_id"], source_id, "official_candidate", 1, ts, ts),
            )
            company_connection.commit()
        except Exception:
            company_connection.rollback()
            raise
        finally:
            company_connection.close()
    return {
        "dryRun": bool(dry_run),
        "requested": limit,
        "selected": len(planned),
        "readySources": sum(bool(row["sourceId"]) for row in planned),
        "companies": planned,
    }


def classify_exception(exc):
    if isinstance(exc, (TimeoutError, urllib.error.URLError)) and "timed out" in str(exc).lower():
        return "TIMEOUT"
    if isinstance(exc, PermissionError):
        return "BLOCKED"
    if isinstance(exc, (json.JSONDecodeError, ValueError, TypeError)):
        return "PARSER_FAILED"
    return "REQUEST_FAILED"


def _legacy_jobs(c, company_id):
    placeholders = ",".join("?" for _ in LEGACY_SOURCE_IDS)
    rows = c.execute(
        f"""SELECT DISTINCT j.* FROM jobs j
              JOIN job_source_records r ON r.job_id=j.job_id
             WHERE company_key(j.company)=?
               AND r.source_id IN ({placeholders})
               AND {_active_deadline_sql('j')}""",
        (company_id, *LEGACY_SOURCE_IDS),
    ).fetchall()
    return [dict(row) for row in rows]


def _all_active_company_jobs(c, company_id):
    return [
        dict(row) for row in c.execute(
            f"SELECT * FROM jobs j WHERE company_key(j.company)=? AND {_active_deadline_sql('j')}",
            (company_id,),
        ).fetchall()
    ]


def _match_canonical(c, company_id, job):
    job_id = str(job.get("job_id") or "")
    if job_id:
        row = c.execute("SELECT job_id FROM jobs WHERE job_id=?", (job_id,)).fetchone()
        if row:
            return row["job_id"], "canonical_job_id", 1.0
    canonical_url = store.canonical_job_url(job.get("canonical_url") or job.get("apply_url"))
    if canonical_url:
        row = c.execute(
            """SELECT job_id FROM jobs
                WHERE company_key(company)=? AND canonical_url=? LIMIT 1""",
            (company_id, canonical_url),
        ).fetchone()
        if row:
            return row["job_id"], "canonical_url", 0.98
    requisition_id = str(job.get("requisition_id") or "").strip()
    domain = store.company_domain(job.get("company_domain") or job.get("apply_url"))
    if requisition_id and domain:
        row = c.execute(
            """SELECT job_id FROM jobs
                WHERE company_key(company)=? AND company_domain=? AND requisition_id=? LIMIT 1""",
            (company_id, domain, requisition_id),
        ).fetchone()
        if row:
            return row["job_id"], "requisition_id", 0.97
    position = store._norm_ws(job.get("normalized_position") or job.get("position")).lower()
    location = store._norm_ws(job.get("normalized_location") or job.get("location")).lower()
    if position:
        rows = c.execute(
            """SELECT job_id,normalized_position,position,normalized_location,location
                 FROM jobs WHERE company_key(company)=?""",
            (company_id,),
        ).fetchall()
        for row in rows:
            current_position = store._norm_ws(
                row["normalized_position"] or row["position"]).lower()
            current_location = store._norm_ws(
                row["normalized_location"] or row["location"]).lower()
            if current_position == position and (not location or not current_location or current_location == location):
                return row["job_id"], "company_position_location", 0.90
    return None, "unmatched", 0.0


def _field_completeness(jobs):
    if not jobs:
        return 0.0
    fields = ("company", "position", "location", "apply_url", "requirements")
    present = sum(
        bool(str(job.get(field) or "").strip())
        for job in jobs for field in fields
    )
    return round(present / (len(jobs) * len(fields)), 4)


def _snapshot_outcome(c, company_id, source_id, jobs, diagnostics):
    requested = str(diagnostics.get("outcome") or "COMPLETE_SUCCESS")
    if requested not in SYNC_OUTCOMES:
        requested = "REQUEST_FAILED"
    previous = c.execute(
        """SELECT job_count FROM source_sync_snapshots
            WHERE source_id=? AND company_id=? AND outcome='COMPLETE_SUCCESS'
            ORDER BY completed_at DESC LIMIT 1""",
        (source_id, company_id),
    ).fetchone()
    previous_count = int(previous["job_count"] if previous else 0)
    legacy_count = len(_legacy_jobs(c, company_id))
    page_count = int(diagnostics.get("pageCount") or 0)
    expected_pages = diagnostics.get("expectedPageCount")
    detail_total = int(diagnostics.get("detailTotal") or len(jobs))
    detail_succeeded = int(diagnostics.get("detailSucceeded") or len(jobs))
    detail_failed = int(diagnostics.get("detailFailed") or 0)
    complete = bool(diagnostics.get("complete", requested == "COMPLETE_SUCCESS"))
    if requested != "COMPLETE_SUCCESS":
        return requested, previous_count, 0.0
    if not complete or (expected_pages is not None and page_count < int(expected_pages)):
        return "PARTIAL_RESULT", previous_count, 0.0
    if detail_failed or detail_succeeded < detail_total:
        return "PARTIAL_RESULT", previous_count, 0.0
    if not jobs and (previous_count > 0 or legacy_count > 0):
        return "EMPTY_RESULT_ANOMALY", previous_count, 1.0
    drop_ratio = (
        max(0.0, (previous_count - len(jobs)) / previous_count)
        if previous_count else 0.0
    )
    if previous_count and drop_ratio > config.SOURCE_DROP_REVIEW_RATIO:
        return "PARTIAL_RESULT", previous_count, round(drop_ratio, 4)
    return "COMPLETE_SUCCESS", previous_count, round(drop_ratio, 4)


def _record_versions(c, snapshot_id, source_id, company_id, jobs, diagnostics):
    versions = []
    source_type = diagnostics.get("sourceType") or _source_type(source_id)
    imported_at = store.now_iso()
    for index, job in enumerate(jobs, start=1):
        raw = dict(job)
        source_job_id = str(
            raw.get("source_job_id") or raw.get("source_job_key")
            or raw.get("requisition_id") or raw.get("job_id") or index)
        payload = _json(raw)
        payload_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        version_id = _stable_id("srv", snapshot_id, source_id, source_job_id, payload_hash)
        canonical_job_id, method, confidence = _match_canonical(c, company_id, raw)
        c.execute(
            """INSERT INTO source_job_record_versions(
                 record_version_id,snapshot_id,source_id,company_id,source_type,source_job_id,
                 canonical_job_id,requisition_id,company,position,location,requirements,
                 apply_url,canonical_url,normalized_position,normalized_location,body_fingerprint,
                 record_status,import_batch_id,source_filename,source_row_number,imported_at,
                 payload_hash,raw_json,created_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT DO NOTHING""",
            (version_id, snapshot_id, source_id, company_id, source_type, source_job_id,
             canonical_job_id, str(raw.get("requisition_id") or ""), raw.get("company"),
             raw.get("position"), raw.get("location"), raw.get("requirements"),
             raw.get("apply_url"), store.canonical_job_url(
                 raw.get("canonical_url") or raw.get("apply_url")),
             raw.get("normalized_position"), raw.get("normalized_location"),
             raw.get("body_fingerprint"), str(raw.get("record_status") or "OPEN"),
             diagnostics.get("importBatchId") or snapshot_id,
             diagnostics.get("sourceFilename") or "", int(
                 diagnostics.get("sourceRowOffset") or 0) + index,
             imported_at, payload_hash, payload, imported_at),
        )
        if canonical_job_id:
            c.execute(
                """INSERT INTO canonical_job_source_links(
                     canonical_job_id,record_version_id,source_relationship,match_method,
                     match_confidence,active,linked_at,linked_by)
                   VALUES(?,?,?,?,?,?,?,?)
                   ON CONFLICT(canonical_job_id,record_version_id) DO UPDATE SET
                     source_relationship=excluded.source_relationship,
                     match_method=excluded.match_method,
                     match_confidence=excluded.match_confidence,
                     active=excluded.active,linked_at=excluded.linked_at,
                     linked_by=excluded.linked_by""",
                (canonical_job_id, version_id, "verification", method, confidence,
                 1, imported_at, "shadow_matcher"),
            )
        versions.append({
            "recordVersionId": version_id,
            "sourceJobId": source_job_id,
            "canonicalJobId": canonical_job_id,
            "matchMethod": method,
            "matchConfidence": confidence,
        })
    return versions


def _diff_report(c, company_id, company_name, source_id, snapshot_id, jobs, versions):
    legacy = _legacy_jobs(c, company_id)
    active = _all_active_company_jobs(c, company_id)
    matched_ids = {
        version["canonicalJobId"] for version in versions if version["canonicalJobId"]
    }
    official_keys = [
        str(job.get("job_id") or job.get("source_job_id") or job.get("source_job_key") or "")
        for job in jobs
    ]
    duplicates = max(0, len(official_keys) - len(set(official_keys)))
    official_count = len(jobs)
    matched = len(matched_ids)
    legacy_ids = {row["job_id"] for row in legacy}
    legacy_only = len(legacy_ids - matched_ids)
    official_only = max(0, official_count - matched)
    completeness = _field_completeness(jobs)
    recent = c.execute(
        """SELECT outcome FROM source_sync_snapshots
            WHERE source_id=? AND company_id=? ORDER BY completed_at DESC LIMIT 10""",
        (source_id, company_id),
    ).fetchall()
    success_rate = round(
        sum(row["outcome"] == "COMPLETE_SUCCESS" for row in recent) / len(recent), 4
    ) if recent else 0.0
    anomalies = sum(row["outcome"] != "COMPLETE_SUCCESS" for row in recent)
    match_rate = round(matched / official_count, 4) if official_count else 0.0
    report_id = _stable_id("cdr", company_id, source_id, snapshot_id)
    details = {
        "matchedCanonicalJobIds": sorted(matched_ids),
        "legacyOnlyCanonicalJobIds": sorted(legacy_ids - matched_ids),
        "officialOnlySourceJobIds": [
            version["sourceJobId"] for version in versions if not version["canonicalJobId"]
        ],
    }
    c.execute(
        """INSERT INTO company_source_diff_reports(
             report_id,company_id,company_name,source_id,snapshot_id,generated_at,
             legacy_job_count,official_job_count,matched_count,legacy_only_count,
             official_only_count,duplicate_count,field_completeness,match_rate,
             sync_success_rate,anomaly_source_count,effective_jobs_before,
             projected_jobs_after,details_json)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(report_id) DO UPDATE SET
             company_id=excluded.company_id,company_name=excluded.company_name,
             source_id=excluded.source_id,snapshot_id=excluded.snapshot_id,
             generated_at=excluded.generated_at,legacy_job_count=excluded.legacy_job_count,
             official_job_count=excluded.official_job_count,matched_count=excluded.matched_count,
             legacy_only_count=excluded.legacy_only_count,
             official_only_count=excluded.official_only_count,
             duplicate_count=excluded.duplicate_count,
             field_completeness=excluded.field_completeness,match_rate=excluded.match_rate,
             sync_success_rate=excluded.sync_success_rate,
             anomaly_source_count=excluded.anomaly_source_count,
             effective_jobs_before=excluded.effective_jobs_before,
             projected_jobs_after=excluded.projected_jobs_after,
             details_json=excluded.details_json""",
        (report_id, company_id, company_name, source_id, snapshot_id, store.now_iso(),
         len(legacy), official_count, matched, legacy_only, official_only, duplicates,
         completeness, match_rate, success_rate, anomalies, len(active),
         len(active) + official_only, _json(details)),
    )
    return {
        "reportId": report_id,
        "legacyJobCount": len(legacy),
        "officialJobCount": official_count,
        "matchedCount": matched,
        "legacyOnlyCount": legacy_only,
        "officialOnlyCount": official_only,
        "duplicateCount": duplicates,
        "fieldCompleteness": completeness,
        "matchRate": match_rate,
        "syncSuccessRate": success_rate,
        "anomalySourceCount": anomalies,
        "effectiveJobsBefore": len(active),
        "projectedJobsAfter": len(active) + official_only,
    }


def record_shadow_snapshot(source_id, jobs, diagnostics=None, company_id=None):
    diagnostics = dict(diagnostics or {})
    jobs = [dict(job) for job in (jobs or []) if isinstance(job, dict)]
    c = store.conn()
    try:
        registry = c.execute(
            "SELECT * FROM company_source_registry WHERE source_id=?", (source_id,)
        ).fetchone()
        if not registry:
            raise ValueError("source_not_found")
        company_id = company_id or registry["company_id"]
        migration = c.execute(
            "SELECT * FROM company_source_migrations WHERE company_id=?", (company_id,)
        ).fetchone()
        company_name = (
            migration["company_name"] if migration else registry["company_name"])
        outcome, previous_count, drop_ratio = _snapshot_outcome(
            c, company_id, source_id, jobs, diagnostics)
        started_at = diagnostics.get("startedAt") or store.now_iso()
        completed_at = store.now_iso()
        payload_hash = hashlib.sha256(
            _json([job.get("source_job_id") or job.get("job_id") for job in jobs]).encode("utf-8")
        ).hexdigest()
        snapshot_id = _stable_id(
            "snap", source_id, company_id, completed_at, payload_hash, outcome,
            secrets.token_hex(8))
        complete = int(outcome == "COMPLETE_SUCCESS")
        c.execute(
            """INSERT INTO source_sync_snapshots(
                 snapshot_id,source_id,company_id,started_at,completed_at,outcome,is_complete,
                 page_count,expected_page_count,detail_total,detail_succeeded,detail_failed,
                 job_count,previous_good_job_count,drop_ratio,payload_hash,error_code,
                 error_detail,created_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (snapshot_id, source_id, company_id, started_at, completed_at, outcome, complete,
             int(diagnostics.get("pageCount") or 0), diagnostics.get("expectedPageCount"),
             int(diagnostics.get("detailTotal") or len(jobs)),
             int(diagnostics.get("detailSucceeded") or len(jobs)),
             int(diagnostics.get("detailFailed") or 0), len(jobs), previous_count,
             drop_ratio, payload_hash, diagnostics.get("errorCode"),
             str(diagnostics.get("errorDetail") or "")[:1000], completed_at),
        )
        try:
            import graduate_eligibility
            audience_counts = {
                "FRESH_GRADUATE": 0, "PREVIOUS_GRADUATE": 0,
                "BOTH": 0, "GENERAL_GRADUATE": 0,
            }
            for candidate in jobs:
                eligibility = graduate_eligibility.classify(candidate)
                fresh = bool(eligibility["fresh_graduate_eligible"])
                previous = bool(eligibility["previous_graduate_eligible"])
                audience_counts["FRESH_GRADUATE"] += int(fresh)
                audience_counts["PREVIOUS_GRADUATE"] += int(previous)
                audience_counts["BOTH"] += int(fresh and previous)
                audience_counts["GENERAL_GRADUATE"] += int(
                    eligibility["audience_type"] not in
                    ("UNCERTAIN", "NON_TARGET_SOCIAL_RECRUITMENT"))
            for audience_scope, count in audience_counts.items():
                c.execute(
                    """INSERT INTO audience_snapshot_counts(
                         snapshot_id,employer_id,audience_scope,job_count,is_complete,created_at)
                       VALUES(?,?,?,?,?,?)
                       ON CONFLICT(snapshot_id,employer_id,audience_scope) DO UPDATE SET
                         job_count=excluded.job_count,is_complete=excluded.is_complete,
                         created_at=excluded.created_at""",
                    (snapshot_id, company_id, audience_scope, count, complete, completed_at),
                )
        except Exception:
            # Audience analytics must never make the protected company snapshot fail.
            pass
        versions = _record_versions(
            c, snapshot_id, source_id, company_id, jobs, diagnostics)
        report = _diff_report(
            c, company_id, company_name, source_id, snapshot_id, jobs, versions)
        if migration:
            successes = (
                int(migration["consecutive_complete_successes"] or 0) + 1
                if outcome == "COMPLETE_SUCCESS" else 0)
            c.execute(
                """UPDATE company_source_migrations
                      SET consecutive_complete_successes=?,
                          last_complete_success_at=CASE WHEN ?='COMPLETE_SUCCESS' THEN ? ELSE last_complete_success_at END,
                          last_good_snapshot_id=CASE WHEN ?='COMPLETE_SUCCESS' THEN ? ELSE last_good_snapshot_id END,
                          last_diff_report_id=?,field_completeness=?,match_rate=?,updated_at=?
                    WHERE company_id=?""",
                (successes, outcome, completed_at, outcome, snapshot_id,
                 report["reportId"], report["fieldCompleteness"],
                 report["matchRate"], completed_at, company_id),
            )
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()
    return {
        "snapshotId": snapshot_id,
        "companyId": company_id,
        "sourceId": source_id,
        "outcome": outcome,
        "acceptedAsLastGood": outcome == "COMPLETE_SUCCESS",
        "jobCount": len(jobs),
        "previousGoodJobCount": previous_count,
        "dropRatio": drop_ratio,
        "versions": len(versions),
        "diff": report,
    }


def record_shadow_failure(source_id, exc, company_id=None):
    outcome = classify_exception(exc)
    return record_shadow_snapshot(source_id, [], {
        "outcome": outcome,
        "complete": False,
        "errorCode": outcome.lower(),
        "errorDetail": str(exc),
    }, company_id=company_id)


def readiness(company_id):
    migration = get_company_migration(company_id)
    if not migration:
        return {"eligible": False, "reasons": ["migration_not_enrolled"]}
    reasons = []
    if migration["migration_state"] != "SHADOW_SYNC":
        reasons.append("state_must_be_shadow_sync")
    if int(migration.get("consecutive_complete_successes") or 0) < config.SOURCE_MIN_COMPLETE_SUCCESSES:
        reasons.append("insufficient_consecutive_complete_successes")
    if float(migration.get("field_completeness") or 0) < config.SOURCE_MIN_FIELD_COMPLETENESS:
        reasons.append("field_completeness_below_threshold")
    if float(migration.get("match_rate") or 0) < config.SOURCE_MIN_MATCH_RATE:
        reasons.append("match_rate_below_threshold")
    if not migration.get("last_diff_report_id"):
        reasons.append("comparison_report_missing")
    if not migration.get("last_good_snapshot_id"):
        reasons.append("last_good_snapshot_missing")
    if not migration.get("rollback_ready"):
        reasons.append("rollback_not_ready")
    return {
        "eligible": not reasons,
        "reasons": reasons,
        "requiredCompleteSuccesses": config.SOURCE_MIN_COMPLETE_SUCCESSES,
        "requiredFieldCompleteness": config.SOURCE_MIN_FIELD_COMPLETENESS,
        "requiredMatchRate": config.SOURCE_MIN_MATCH_RATE,
    }


def _transition(company_id, to_state, actor_user_id, reason="", expected_version=None,
                manual_confirm=False):
    if to_state not in MIGRATION_STATES:
        return "invalid_state", None
    c = store.conn()
    try:
        row = c.execute(
            "SELECT * FROM company_source_migrations WHERE company_id=?", (company_id,)
        ).fetchone()
        if not row:
            return "not_found", None
        current = row["migration_state"]
        version = int(row["state_version"] or 1)
        if expected_version is not None and int(expected_version) != version:
            return "version_conflict", dict(row)
        allowed = {
            "LEGACY_ONLY": {"SHADOW_SYNC", "PAUSED"},
            "SHADOW_SYNC": {"READY_TO_SWITCH", "PAUSED", "LEGACY_ONLY"},
            "READY_TO_SWITCH": {"OFFICIAL_PRIMARY", "SHADOW_SYNC", "PAUSED"},
            "OFFICIAL_PRIMARY": {
                "LEGACY_ONLY", "FALLBACK_ACTIVE", "ROLLBACK_REQUIRED", "PAUSED",
            },
            "FALLBACK_ACTIVE": {"OFFICIAL_PRIMARY", "LEGACY_ONLY", "ROLLBACK_REQUIRED", "PAUSED"},
            "PAUSED": {"LEGACY_ONLY", "SHADOW_SYNC", "FALLBACK_ACTIVE"},
            "ROLLBACK_REQUIRED": {"LEGACY_ONLY", "FALLBACK_ACTIVE", "PAUSED"},
        }
        if to_state not in allowed.get(current, set()):
            return "invalid_transition", dict(row)
        if to_state == "READY_TO_SWITCH":
            ready = readiness(company_id)
            if not ready["eligible"]:
                return "not_ready", ready
        if to_state == "OFFICIAL_PRIMARY" and (current != "READY_TO_SWITCH" or not manual_confirm):
            return "manual_confirmation_required", dict(row)
        ts = store.now_iso()
        next_version = version + 1
        updated = c.execute(
            """UPDATE company_source_migrations
                  SET previous_state=?,migration_state=?,state_version=?,
                      manual_switch_approved_by=CASE WHEN ?='OFFICIAL_PRIMARY' THEN ? ELSE manual_switch_approved_by END,
                      manual_switch_approved_at=CASE WHEN ?='OFFICIAL_PRIMARY' THEN ? ELSE manual_switch_approved_at END,
                      official_primary_since=CASE WHEN ?='OFFICIAL_PRIMARY' THEN ? ELSE official_primary_since END,
                      rollback_reason=CASE WHEN ? IN ('LEGACY_ONLY','FALLBACK_ACTIVE') THEN ? ELSE rollback_reason END,
                      updated_at=?
                WHERE company_id=? AND state_version=?""",
            (current, to_state, next_version, to_state, actor_user_id,
             to_state, ts, to_state, ts, to_state, reason, ts, company_id, version),
        )
        if updated.rowcount < 1:
            c.rollback()
            return "version_conflict", dict(row)
        c.execute(
            """INSERT INTO company_migration_events(
                 company_id,from_state,to_state,state_version,actor_user_id,reason,metadata_json,created_at)
               VALUES(?,?,?,?,?,?,?,?)""",
            (company_id, current, to_state, next_version, actor_user_id,
             str(reason or "")[:500], _json({"manualConfirm": bool(manual_confirm)}), ts),
        )
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()
    return "ok", get_company_migration(company_id)


def _promote_last_good_snapshot(company_id, actor_user_id):
    """Add official-only jobs after an explicit switch; never overwrite matched jobs."""
    migration = get_company_migration(company_id)
    if not migration or not migration.get("last_good_snapshot_id"):
        raise ValueError("last_good_snapshot_missing")
    c = store.conn()
    rows = c.execute(
        """SELECT * FROM source_job_record_versions
            WHERE snapshot_id=? ORDER BY source_job_id""",
        (migration["last_good_snapshot_id"],),
    ).fetchall()
    ts = store.now_iso()
    legacy_rows = c.execute(
        """SELECT job_id,deadline_status,days_left,recruit_status
             FROM jobs WHERE company_key(company)=?""",
        (company_id,),
    ).fetchall()
    for legacy_row in legacy_rows:
        c.execute(
            """INSERT INTO company_migration_job_baselines(
                 company_id,job_id,was_legacy_present,deadline_status,days_left,
                 recruit_status,captured_at,introduced_by_snapshot_id)
               VALUES(?,?,?,?,?,?,?,NULL) ON CONFLICT DO NOTHING""",
            (company_id, legacy_row["job_id"], 1, legacy_row["deadline_status"],
             legacy_row["days_left"], legacy_row["recruit_status"], ts),
        )
    c.commit()
    c.close()
    promoted = linked = unchanged = 0
    for row in rows:
        item = dict(row)
        canonical_job_id = item.get("canonical_job_id")
        if canonical_job_id:
            linked += 1
        else:
            job = _loads(item.get("raw_json"), {})
            if not isinstance(job, dict) or not job.get("job_id"):
                continue
            baseline_connection = store.conn()
            baseline_connection.execute(
                """INSERT INTO company_migration_job_baselines(
                     company_id,job_id,was_legacy_present,captured_at,
                     introduced_by_snapshot_id)
                   VALUES(?,?,0,?,?) ON CONFLICT DO NOTHING""",
                (company_id, job["job_id"], store.now_iso(),
                 migration["last_good_snapshot_id"]),
            )
            baseline_connection.commit()
            baseline_connection.close()
            outcome = store.upsert_job(
                job, source_records={item["source_id"]: job})
            canonical_job_id = job["job_id"]
            promoted += int(outcome == "new")
            unchanged += int(outcome != "new")
            store.mark_verified_public_single_job(canonical_job_id)
        raw_job = _loads(item.get("raw_json"), {})
        if not isinstance(raw_job, dict):
            raw_job = {}
        store.upsert_source_occurrence(
            item["source_id"],
            str(raw_job.get("source_job_key")
                or raw_job.get("source_job_id")
                or item.get("source_job_id")
                or canonical_job_id),
            canonical_job_id,
        )
        link_connection = store.conn()
        ts = store.now_iso()
        link_connection.execute(
            """UPDATE source_job_record_versions SET canonical_job_id=?
                WHERE record_version_id=?""",
            (canonical_job_id, item["record_version_id"]),
        )
        link_connection.execute(
            """INSERT INTO canonical_job_source_links(
                 canonical_job_id,record_version_id,source_relationship,match_method,
                 match_confidence,active,linked_at,linked_by)
               VALUES(?,?,?,?,?,?,?,?)
               ON CONFLICT(canonical_job_id,record_version_id) DO UPDATE SET
                 source_relationship=excluded.source_relationship,
                 match_method=excluded.match_method,
                 match_confidence=excluded.match_confidence,
                 active=excluded.active,linked_at=excluded.linked_at,
                 linked_by=excluded.linked_by""",
            (canonical_job_id, item["record_version_id"], "primary",
             "manual_company_switch" if not item.get("canonical_job_id") else "shadow_match",
             1.0, 1, ts, actor_user_id),
        )
        link_connection.commit()
        link_connection.close()
    return {
        "snapshotId": migration["last_good_snapshot_id"],
        "promotedOfficialOnlyJobs": promoted,
        "linkedExistingJobs": linked,
        "alreadyPresentJobs": unchanged,
    }


def _restore_legacy_serving_baseline(company_id):
    """Restore pre-switch statuses without deleting official evidence."""
    c = store.conn()
    try:
        rows = c.execute(
            """SELECT job_id,deadline_status,days_left,recruit_status
                 FROM company_migration_job_baselines
                WHERE company_id=? AND was_legacy_present=1""",
            (company_id,),
        ).fetchall()
        restored = 0
        for row in rows:
            cursor = c.execute(
                """UPDATE jobs
                      SET deadline_status=?,days_left=?,recruit_status=?
                    WHERE job_id=?""",
                (row["deadline_status"], row["days_left"], row["recruit_status"],
                 row["job_id"]),
            )
            restored += int(cursor.rowcount or 0)
        official_only = int(c.execute(
            """SELECT COUNT(*) FROM company_migration_job_baselines
                WHERE company_id=? AND was_legacy_present=0""",
            (company_id,),
        ).fetchone()[0] or 0)
        c.commit()
        return {
            "restoredLegacyJobs": restored,
            "preservedOfficialOnlyJobs": official_only,
            "deletedJobs": 0,
        }
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()


def promote_latest_snapshot(company_id, actor_user_id="system"):
    return _promote_last_good_snapshot(company_id, actor_user_id)


def transition_company(company_id, to_state, actor_user_id, reason="",
                       expected_version=None, manual_confirm=False):
    if to_state == "OFFICIAL_PRIMARY" and not config.ENABLE_OFFICIAL_PRIMARY_SWITCH:
        return "feature_disabled", {
            "feature": "ENABLE_OFFICIAL_PRIMARY_SWITCH",
            "message": "官方主来源切换默认关闭；影子同步与差异报告不受影响",
        }
    status, item = _transition(
        company_id, to_state, actor_user_id, reason,
        expected_version=expected_version, manual_confirm=manual_confirm)
    if status == "ok" and to_state == "OFFICIAL_PRIMARY":
        try:
            item["promotion"] = _promote_last_good_snapshot(company_id, actor_user_id)
        except Exception as exc:
            latest = get_company_migration(company_id)
            _transition(
                company_id, "ROLLBACK_REQUIRED", actor_user_id,
                f"official_promotion_failed:{str(exc)[:200]}",
                expected_version=latest["state_version"] if latest else None)
            return "promotion_failed", {
                "error": str(exc), "migration": get_company_migration(company_id)}
    elif status == "ok" and to_state == "LEGACY_ONLY":
        item["rollback"] = _restore_legacy_serving_baseline(company_id)
    return status, item


def rollback_company(company_id, actor_user_id, target_state="FALLBACK_ACTIVE",
                     reason="", expected_version=None):
    if target_state not in ("LEGACY_ONLY", "FALLBACK_ACTIVE"):
        return "invalid_rollback_target", None
    status, item = _transition(
        company_id, target_state, actor_user_id, reason or "manual_company_rollback",
        expected_version=expected_version, manual_confirm=False)
    if status == "ok" and target_state == "LEGACY_ONLY":
        item["rollback"] = _restore_legacy_serving_baseline(company_id)
    return status, item


def list_company_migrations(limit=100, state=""):
    c = store.conn()
    where, params = "", []
    if state:
        where = "WHERE m.migration_state=?"
        params.append(state)
    rows = c.execute(
        f"""SELECT m.*,r.ats_type,r.company_domain,r.careers_url,r.health_status,
                   r.last_success_at,r.last_job_count,d.legacy_job_count,d.official_job_count,
                   d.matched_count,d.legacy_only_count,d.official_only_count,d.duplicate_count,
                   d.sync_success_rate,d.effective_jobs_before,d.projected_jobs_after
              FROM company_source_migrations m
              LEFT JOIN company_source_registry r ON r.source_id=m.official_source_id
              LEFT JOIN company_source_diff_reports d ON d.report_id=m.last_diff_report_id
              {where}
             ORDER BY CASE m.migration_state
               WHEN 'ROLLBACK_REQUIRED' THEN 0 WHEN 'FALLBACK_ACTIVE' THEN 1
               WHEN 'READY_TO_SWITCH' THEN 2 WHEN 'SHADOW_SYNC' THEN 3 ELSE 4 END,
               m.company_name LIMIT ?""",
        (*params, max(1, min(int(limit), 1000))),
    ).fetchall()
    c.close()
    result = []
    for row in rows:
        item = dict(row)
        item["legacy_source_ids"] = _loads(item.get("legacy_source_ids"))
        item["fallback_source_ids"] = _loads(item.get("fallback_source_ids"))
        item["readiness"] = readiness(item["company_id"])
        result.append(item)
    return result


def get_company_diff_report(company_id):
    c = store.conn()
    row = c.execute(
        """SELECT d.* FROM company_source_diff_reports d
             JOIN company_source_migrations m ON m.last_diff_report_id=d.report_id
            WHERE m.company_id=?""",
        (company_id,),
    ).fetchone()
    c.close()
    if not row:
        return None
    result = dict(row)
    result["details"] = _loads(result.pop("details_json", "{}"), {})
    return result


def batch_report(limit=20):
    companies = list_company_migrations(limit=limit)
    totals = {
        "companyCount": len(companies),
        "legacyJobCount": 0,
        "officialJobCount": 0,
        "matchedCount": 0,
        "legacyOnlyCount": 0,
        "officialOnlyCount": 0,
        "duplicateCount": 0,
        "anomalySourceCount": 0,
        "effectiveJobsBefore": 0,
        "projectedJobsAfter": 0,
        "switchCompanyCount": 0,
        "rollbackCompanyCount": 0,
    }
    completeness = []
    success_rates = []
    for company in companies:
        for key, source_key in (
            ("legacyJobCount", "legacy_job_count"),
            ("officialJobCount", "official_job_count"),
            ("matchedCount", "matched_count"),
            ("legacyOnlyCount", "legacy_only_count"),
            ("officialOnlyCount", "official_only_count"),
            ("duplicateCount", "duplicate_count"),
            ("effectiveJobsBefore", "effective_jobs_before"),
            ("projectedJobsAfter", "projected_jobs_after"),
        ):
            totals[key] += int(company.get(source_key) or 0)
        totals["anomalySourceCount"] += int(
            (company.get("readiness") or {}).get("eligible") is False
            and company.get("last_diff_report_id") is not None)
        totals["switchCompanyCount"] += int(
            company["migration_state"] == "OFFICIAL_PRIMARY")
        totals["rollbackCompanyCount"] += int(
            company["migration_state"] in ("FALLBACK_ACTIVE", "ROLLBACK_REQUIRED"))
        if company.get("last_diff_report_id"):
            completeness.append(float(company.get("field_completeness") or 0))
            success_rates.append(float(company.get("sync_success_rate") or 0))
    totals["fieldCompleteness"] = round(
        sum(completeness) / len(completeness), 4) if completeness else 0.0
    totals["syncSuccessRate"] = round(
        sum(success_rates) / len(success_rates), 4) if success_rates else 0.0
    totals["effectiveJobDelta"] = (
        totals["projectedJobsAfter"] - totals["effectiveJobsBefore"])
    return {
        "generatedAt": store.now_iso(),
        **totals,
        "companies": companies,
    }


def dashboard_metrics():
    c = store.conn()
    active_jobs = int(c.execute(
        f"SELECT COUNT(*) FROM jobs j WHERE {_active_deadline_sql('j')}"
    ).fetchone()[0] or 0)
    total_companies = int(c.execute(
        "SELECT COUNT(*) FROM company_source_assets"
    ).fetchone()[0] or 0)
    state_rows = c.execute(
        "SELECT migration_state,COUNT(*) n FROM company_source_migrations GROUP BY migration_state"
    ).fetchall()
    states = {row["migration_state"]: int(row["n"] or 0) for row in state_rows}
    enrolled = sum(states.values())
    official_controlled = int(c.execute(
        f"""SELECT COUNT(*) FROM jobs j
              JOIN company_source_migrations m ON m.company_id=company_key(j.company)
             WHERE m.migration_state='OFFICIAL_PRIMARY'
               AND {_active_deadline_sql('j')}"""
    ).fetchone()[0] or 0)
    legacy_only_jobs = max(0, active_jobs - official_controlled)
    last_good_jobs = int(c.execute(
        """SELECT COUNT(*) FROM source_job_record_versions v
            WHERE v.snapshot_id IN (
              SELECT last_good_snapshot_id FROM company_source_migrations
               WHERE last_good_snapshot_id IS NOT NULL
            )"""
    ).fetchone()[0] or 0)
    monitored = int(c.execute(
        """SELECT COUNT(*) FROM company_source_migrations
            WHERE migration_state NOT IN ('LEGACY_ONLY','PAUSED')"""
    ).fetchone()[0] or 0)
    fallback_covered = int(c.execute(
        """SELECT COUNT(*) FROM company_source_migrations
            WHERE migration_state NOT IN ('LEGACY_ONLY','PAUSED')
              AND (last_good_snapshot_id IS NOT NULL OR legacy_source_ids<>'[]')"""
    ).fetchone()[0] or 0)
    c.close()
    ratio = lambda numerator, denominator: round(numerator / denominator, 4) if denominator else 0.0
    return {
        "generatedAt": store.now_iso(),
        "totalCompanies": total_companies,
        "legacyOnlyCompanies": max(0, total_companies - enrolled) + states.get("LEGACY_ONLY", 0),
        "shadowSyncCompanies": states.get("SHADOW_SYNC", 0),
        "readyToSwitchCompanies": states.get("READY_TO_SWITCH", 0),
        "officialPrimaryCompanies": states.get("OFFICIAL_PRIMARY", 0),
        "fallbackActiveCompanies": states.get("FALLBACK_ACTIVE", 0),
        "pausedCompanies": states.get("PAUSED", 0),
        "rollbackRequiredCompanies": states.get("ROLLBACK_REQUIRED", 0),
        "totalActiveJobs": active_jobs,
        "legacyOnlyActiveJobs": legacy_only_jobs,
        "officialControlledActiveJobs": official_controlled,
        "lastGoodSnapshotJobs": last_good_jobs,
        "externalDependencyRate": ratio(legacy_only_jobs, active_jobs),
        "jobSourceControlRate": ratio(official_controlled, active_jobs),
        "fallbackCoverageRate": ratio(fallback_covered, monitored),
        "thresholds": {
            "dropReviewRatio": config.SOURCE_DROP_REVIEW_RATIO,
            "completeSuccessesForReady": config.SOURCE_MIN_COMPLETE_SUCCESSES,
            "completeAbsencesForClose": config.SOURCE_CLOSE_MISSING_SUCCESSES,
            "fieldCompleteness": config.SOURCE_MIN_FIELD_COMPLETENESS,
            "matchRate": config.SOURCE_MIN_MATCH_RATE,
            "lastGoodMaxAgeHours": config.SOURCE_LAST_GOOD_MAX_AGE_HOURS,
        },
    }


def migration_counts():
    c = store.conn()
    tables = (
        "jobs", "job_openings", "job_source_records", "job_source_occurrences",
        "company_source_assets", "company_source_registry", "company_source_migrations",
        "source_sync_snapshots", "source_job_record_versions",
        "company_source_diff_reports", "company_migration_events",
    )
    counts = {}
    for table in tables:
        try:
            counts[table] = int(c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
        except Exception:
            counts[table] = None
    counts["active_jobs"] = int(c.execute(
        f"SELECT COUNT(*) FROM jobs j WHERE {_active_deadline_sql('j')}"
    ).fetchone()[0])
    c.close()
    return counts


def write_comparison_report(path, before, after, operation):
    payload = {
        "generatedAt": store.now_iso(),
        "operation": operation,
        "before": before,
        "after": after,
        "protectedCountsUnchanged": {
            key: before.get(key) == after.get(key)
            for key in ("jobs", "active_jobs", "job_openings", "job_source_records",
                        "job_source_occurrences")
        },
        "noUnexpectedJobDrop": (
            after.get("jobs", 0) >= before.get("jobs", 0)
            and after.get("active_jobs", 0) >= before.get("active_jobs", 0)
        ),
    }
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
    return payload
