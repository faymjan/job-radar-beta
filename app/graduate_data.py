# -*- coding: utf-8 -*-
"""Employer mapping, audience-scoped migration and graduate metrics."""
import hashlib
import json

import config
import store
import company_public_quality


AUDIENCE_SCOPES = ("FRESH_GRADUATE", "PREVIOUS_GRADUATE", "BOTH", "GENERAL_GRADUATE")
MIGRATION_STATES = (
    "LEGACY_ONLY", "SOURCE_DISCOVERY", "SHADOW_SYNC", "READY_TO_SWITCH",
    "OFFICIAL_PRIMARY", "FALLBACK_ACTIVE", "PAUSED", "ROLLBACK_REQUIRED",
)


def _id(prefix, *parts):
    raw = "|".join(str(part or "") for part in parts)
    return f"{prefix}_{hashlib.sha256(raw.encode()).hexdigest()[:24]}"


def infer_entity_type(name, nature=""):
    text = f"{name} {nature}"
    if "央企" in text or "中央企业" in text:
        return "CENTRAL_SOE"
    if "国企" in text or "国有企业" in text:
        return "LOCAL_SOE"
    if any(token in text for token in ("银行", "证券", "保险")):
        return "FINANCIAL_INSTITUTION"
    if any(token in text for token in ("大学", "学院")):
        return "UNIVERSITY"
    if any(token in text for token in ("研究院", "研究所")):
        return "RESEARCH_INSTITUTE"
    if "医院" in text:
        return "HOSPITAL"
    if any(token in text for token in ("学校", "中学", "小学")):
        return "SCHOOL"
    if "事业单位" in text:
        return "PUBLIC_INSTITUTION"
    if "外企" in text or "外资" in text:
        return "FOREIGN_COMPANY"
    if "民营" in text or "民企" in text:
        return "PRIVATE_COMPANY"
    return "OTHER"


def seed_employers():
    if not config.ENABLE_EMPLOYER_ENTITY_MAPPING:
        return {"enabled": False, "inserted": 0}
    c = store.conn()
    nature_by_company = {
        row["company_id"]: row["nature"] or ""
        for row in c.execute(
            """SELECT company_key(company) company_id,MAX(company_nature) nature
                 FROM jobs WHERE TRIM(COALESCE(company_nature,''))<>''
                GROUP BY company_key(company)"""
        ).fetchall()
    }
    rows = c.execute(
        "SELECT * FROM company_source_assets ORDER BY company_id").fetchall()
    ts = store.now_iso()
    inserted = 0
    for row in rows:
        display_name, name_reasons, name_ready = company_public_quality.natural_display_name(
            row["company_name"], row["company_id"], (row["company_name"],))
        if not name_ready:
            task_id = _id("task", "COMPANY_PUBLIC_QUALITY", row["company_id"])
            c.execute(
                """INSERT INTO data_enrichment_queue(
                     task_id,task_type,target_id,priority,status,retry_count,last_error,
                     created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
                (task_id, "COMPANY_PUBLIC_QUALITY", row["company_id"], 95, "PENDING", 0,
                 ",".join(name_reasons), ts, ts),
            )
            continue
        nature = nature_by_company.get(row["company_id"], "")
        entity_type = infer_entity_type(display_name, nature)
        quality = company_public_quality.assess_entity({
            "employer_id": row["company_id"], "canonical_name": display_name,
            "country": "", "province": "", "city": "", "employer_status": "ACTIVE",
            "public_quality_evidence": "{}",
        }, (display_name,))
        cursor = c.execute(
            """INSERT INTO employer_entities(
                 employer_id,canonical_name,official_domain,entity_type,ownership_type,
                 recruiting_activity_score,data_completeness_score,monitoring_priority_score,
                 monitoring_tier,public_quality_status,public_quality_reasons,
                 public_quality_rule_version,public_quality_evidence,public_quality_updated_at,
                 created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
            (row["company_id"], display_name, row["best_evidence_domain"] or "",
             entity_type, nature,
             min(100, int(row["active_recruitment_count"] or 0)),
             80 if row["best_evidence_url"] else 40,
             min(100, int(row["current_open_job_count"] or 0)),
             "TIER_1" if int(row["current_open_job_count"] or 0) >= 10 else "TIER_3",
             quality["status"], json.dumps(quality["reasons"], ensure_ascii=False),
             quality["rule_version"], json.dumps(quality["evidence"], ensure_ascii=False), ts,
             ts, ts),
        )
        inserted += int(cursor.rowcount or 0)
        alias = display_name
        c.execute(
            """INSERT INTO employer_aliases(
                 alias_id,employer_id,alias_name,normalized_alias,confidence,evidence,created_at)
               VALUES(?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
            (_id("alias", row["company_id"], alias), row["company_id"], alias,
             store.company_key(alias), 1.0,
             json.dumps({"source": "company_source_assets"}, ensure_ascii=False), ts),
        )
    c.commit()
    c.close()
    return {"enabled": True, "examined": len(rows), "inserted": inserted}


def seed_source_mappings():
    c = store.conn()
    rows = c.execute("SELECT * FROM company_source_registry").fetchall()
    ts = store.now_iso()
    inserted = 0
    for row in rows:
        if not c.execute(
                "SELECT 1 FROM employer_entities WHERE employer_id=?",
                (row["company_id"],)).fetchone():
            continue
        cursor = c.execute(
            """INSERT INTO employer_source_mappings(
                 employer_id,source_id,audience_scope,is_primary,confidence,evidence,
                 created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
            (row["company_id"], row["source_id"], "UNKNOWN", 0, 1.0,
             json.dumps({"review_status": row["review_status"]}), ts, ts),
        )
        inserted += int(cursor.rowcount or 0)
    c.commit()
    c.close()
    return {"examined": len(rows), "inserted": inserted}


def seed_audience_migrations_from_company_shadow():
    """Mirror the first company shadow cohort without broadening production serving."""
    c = store.conn()
    rows = c.execute(
        """SELECT company_id,official_source_id,migration_state
             FROM company_source_migrations
            WHERE migration_state IN ('SHADOW_SYNC','READY_TO_SWITCH')"""
    ).fetchall()
    c.close()
    seeded = 0
    for row in rows:
        enroll_audience(
            row["company_id"], "GENERAL_GRADUATE", row["official_source_id"] or "",
            state="SHADOW_SYNC")
        enroll_audience(row["company_id"], "FRESH_GRADUATE", state="LEGACY_ONLY")
        enroll_audience(row["company_id"], "PREVIOUS_GRADUATE", state="LEGACY_ONLY")
        seeded += 1
    return {"shadowEmployers": seeded, "audienceRows": seeded * 3}


def enroll_audience(employer_id, audience_scope, source_id="", state="SHADOW_SYNC"):
    if audience_scope not in AUDIENCE_SCOPES or state not in MIGRATION_STATES:
        raise ValueError("invalid_audience_migration")
    if state == "OFFICIAL_PRIMARY":
        raise ValueError("manual_transition_required")
    c = store.conn()
    ts = store.now_iso()
    c.execute(
        """INSERT INTO employer_audience_migrations(
             employer_id,audience_scope,migration_state,previous_state,official_source_id,
             created_at,updated_at)
           VALUES(?,?,?,?,?,?,?)
           ON CONFLICT(employer_id,audience_scope) DO UPDATE SET
             official_source_id=COALESCE(excluded.official_source_id,official_source_id),
             updated_at=excluded.updated_at""",
        (employer_id, audience_scope, state, "LEGACY_ONLY", source_id or None, ts, ts),
    )
    c.commit()
    row = c.execute(
        "SELECT * FROM employer_audience_migrations WHERE employer_id=? AND audience_scope=?",
        (employer_id, audience_scope)).fetchone()
    c.close()
    return dict(row)


def rollback_audience(employer_id, audience_scope, actor_user_id, reason=""):
    c = store.conn()
    row = c.execute(
        "SELECT * FROM employer_audience_migrations WHERE employer_id=? AND audience_scope=?",
        (employer_id, audience_scope)).fetchone()
    if not row:
        c.close()
        return "not_found", None
    ts = store.now_iso()
    c.execute(
        """UPDATE employer_audience_migrations
              SET previous_state=migration_state,migration_state='LEGACY_ONLY',
                  state_version=state_version+1,rollback_reason=?,updated_at=?
            WHERE employer_id=? AND audience_scope=?""",
        (f"{actor_user_id}:{reason}"[:500], ts, employer_id, audience_scope),
    )
    c.commit()
    updated = c.execute(
        "SELECT * FROM employer_audience_migrations WHERE employer_id=? AND audience_scope=?",
        (employer_id, audience_scope)).fetchone()
    c.close()
    return "ok", dict(updated)


def dashboard_metrics():
    c = store.conn()
    audience = {
        row["audience_type"]: int(row["n"])
        for row in c.execute(
            "SELECT audience_type,COUNT(*) n FROM job_graduate_eligibility GROUP BY audience_type"
        ).fetchall()
    }
    employers = int(c.execute("SELECT COUNT(*) FROM employer_entities").fetchone()[0])
    migrations = {
        f"{row['audience_scope']}:{row['migration_state']}": int(row["n"])
        for row in c.execute(
            """SELECT audience_scope,migration_state,COUNT(*) n
                 FROM employer_audience_migrations GROUP BY audience_scope,migration_state"""
        ).fetchall()
    }
    classified = sum(audience.values())
    total = int(c.execute("SELECT COUNT(*) FROM jobs").fetchone()[0])
    c.close()
    return {
        "canonicalEmployers": employers,
        "totalJobs": total,
        "audienceClassificationCoverage": round(classified / total, 4) if total else 0,
        "byAudience": audience,
        "audienceMigrations": migrations,
        "productionAudienceFiltering": bool(config.ENABLE_AUDIENCE_FILTERING),
        "officialPrimarySwitchEnabled": bool(config.ENABLE_OFFICIAL_PRIMARY_SWITCH),
    }
