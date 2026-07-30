# -*- coding: utf-8 -*-
"""Staging-first monitoring for dynamic document and Sheet sources.

The serving tables are touched only by the PUBLISH callback after discovery,
fetch, completeness, schema, integrity, and stable-key validation succeed.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import unicodedata
import urllib.parse
import uuid

import store


PIPELINE_VERSION = "source-monitor-v1"
PIPELINE_STAGES = (
    "DISCOVER", "FETCH", "VALIDATE", "DIFF", "QUARANTINE",
    "RECONCILE", "PUBLISH",
)
GUIDANCE_PATTERN = re.compile(
    r"(使用说明|筛选.*方法|求职科普|笔面试资料|内推码|必看|readme|guide)",
    re.IGNORECASE,
)
AUTH_FAILURES = {"unauthorized", "auth_failed", "login_required", "forbidden"}
FETCH_FAILURES = {"error", "failed", "unavailable", "not_fetched"}
NATIVE_RECORD_ID_FIELDS = (
    "providerRecordId", "provider_record_id", "record_id", "permanent_row_id",
    "external_job_id", "external_requisition_id", "requisition_id",
    "source_record_key", "source_job_key",
)


def _text(value):
    return re.sub(r"\s+", " ", unicodedata.normalize(
        "NFKC", str(value or ""))).strip()


def _canonical_url(value):
    text = _text(value)
    if not text:
        return ""
    try:
        parsed = urllib.parse.urlsplit(text)
    except ValueError:
        return text
    query = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    query = sorted((key, val) for key, val in query
                   if not key.lower().startswith("utm_") and key.lower() not in {
                       "from", "source", "tracking", "share_token"})
    return urllib.parse.urlunsplit((
        parsed.scheme.lower(), parsed.netloc.lower(), parsed.path.rstrip("/"),
        urllib.parse.urlencode(query), ""))


def _digest(prefix, *parts, length=28):
    material = "\0".join(_text(part) for part in parts)
    return prefix + hashlib.sha256(material.encode("utf-8")).hexdigest()[:length]


def provider_document_id(document):
    explicit = _text(document.get("providerDocumentId")
                     or document.get("provider_document_id"))
    if explicit:
        return explicit
    url = _canonical_url(document.get("url") or document.get("sourceUrl"))
    parsed = urllib.parse.urlsplit(url)
    token = parsed.path.rstrip("/").rsplit("/", 1)[-1]
    return token or _digest("document-", document.get("sourceId"), url)


def document_key(document):
    return _digest(
        "doc_", document.get("provider"), provider_document_id(document),
        length=32)


def sheet_key(document_key_value, provider_sheet_id):
    return _digest("sheet_", document_key_value, provider_sheet_id, length=32)


def _normalized_business_value(field, value):
    value = _text(value).lower()
    if field in ("apply_url", "notice_url", "official_url"):
        return _canonical_url(value)
    return value


def stable_record_key(sheet_key_value, record):
    """Return a source-stable key without using a row number or row index."""
    for field in NATIVE_RECORD_ID_FIELDS:
        value = _text(record.get(field))
        if value:
            return "provider:" + _digest("", sheet_key_value, field, value, length=40)
    material = [sheet_key_value]
    for field in ("company", "position", "location", "apply_url", "batch"):
        material.append(_normalized_business_value(field, record.get(field)))
    if not any(material[1:]):
        raise ValueError("missing_stable_business_identity")
    return "business:" + hashlib.sha256(
        "\0".join(material).encode("utf-8")).hexdigest()


def record_content_hash(record):
    ignored = {
        "row_index", "rowIndex", "row_number", "rowNumber", "row_coordinate",
        "_source_row_number", "_imported_at", "_import_batch_id",
        "source_record_key", "source_job_key",
    }
    payload = {key: record[key] for key in sorted(record) if key not in ignored}
    return hashlib.sha256(json.dumps(
        payload, ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), default=str).encode("utf-8")).hexdigest()


def schema_hash(sheet):
    schema = sheet.get("schema")
    if not isinstance(schema, list):
        fields = set()
        for record in sheet.get("records") or []:
            if isinstance(record, dict):
                fields.update(key for key in record if not key.startswith("_")
                              and key not in {"row_index", "row_number"})
        schema = sorted(fields)
    normalized = [_text(item).lower() for item in schema if _text(item)]
    return hashlib.sha256(json.dumps(
        normalized, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")).hexdigest()


def _manifest_hash(manifest):
    payload = {key: value for key, value in manifest.items()
               if key not in {"capturedAt", "startedAt", "idempotencyKey"}}
    return hashlib.sha256(json.dumps(
        payload, ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), default=str).encode("utf-8")).hexdigest()


def _run_id():
    return "smr_" + uuid.uuid4().hex


def _alert(connection, run_id, code, severity, detail,
           document_key_value=None, sheet_key_value=None):
    alert_id = _digest(
        "sma_", run_id, code, document_key_value or "",
        sheet_key_value or "", detail, length=32)
    connection.execute(
        """INSERT INTO source_monitor_alerts(
             alert_id,run_id,document_key,sheet_key,alert_code,severity,
             state,detail,created_at)
           VALUES(?,?,?,?,?,?,'OPEN',?,?) ON CONFLICT DO NOTHING""",
        (alert_id, run_id, document_key_value, sheet_key_value,
         code, severity, _text(detail), store.now_iso()),
    )
    return alert_id


def _resolve_alerts(connection, document_key_value, sheet_key_value=None):
    now = store.now_iso()
    if sheet_key_value:
        connection.execute(
            """UPDATE source_monitor_alerts SET state='RESOLVED',resolved_at=?
                 WHERE state='OPEN' AND sheet_key=?""",
            (now, sheet_key_value),
        )
    else:
        connection.execute(
            """UPDATE source_monitor_alerts SET state='RESOLVED',resolved_at=?
                 WHERE state='OPEN' AND document_key=? AND sheet_key IS NULL""",
            (now, document_key_value),
        )


def _stage_event(connection, run_id, stage, event_kind, stage_status,
                 sheet_run_id=None, sheet_key_value=None, detail=None):
    ordinal = int(connection.execute(
        """SELECT COALESCE(MAX(event_ordinal),0)+1 next_ordinal
             FROM source_monitor_stage_events WHERE run_id=?""",
        (run_id,),
    ).fetchone()["next_ordinal"])
    event_id = _digest("sme_", run_id, ordinal, stage, length=32)
    connection.execute(
        """INSERT INTO source_monitor_stage_events(
             event_id,run_id,sheet_run_id,sheet_key,event_ordinal,stage,
             event_kind,stage_status,detail_json,occurred_at)
           VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (event_id, run_id, sheet_run_id, sheet_key_value, ordinal, stage,
         event_kind, stage_status,
         json.dumps(detail or {}, ensure_ascii=False, sort_keys=True, default=str),
         store.now_iso()),
    )
    return event_id


def _upsert_document(connection, document, run_id):
    now = store.now_iso()
    doc_key = document_key(document)
    provider_id = provider_document_id(document)
    connection.execute(
        """INSERT INTO source_documents(
             document_key,source_id,provider,provider_document_id,canonical_url,
             title,requires_authorization,enabled,health_state,last_discovered_at,
             created_at,updated_at)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(document_key) DO UPDATE SET
             source_id=excluded.source_id,provider=excluded.provider,
             provider_document_id=excluded.provider_document_id,
             canonical_url=excluded.canonical_url,title=excluded.title,
             requires_authorization=excluded.requires_authorization,
             enabled=excluded.enabled,last_discovered_at=excluded.last_discovered_at,
             updated_at=excluded.updated_at""",
        (doc_key, _text(document.get("sourceId")), _text(document.get("provider")),
         provider_id, _canonical_url(document.get("url") or document.get("sourceUrl")),
         _text(document.get("title")), bool(document.get("requiresAuthorization")),
         bool(document.get("enabled", True)), "DISCOVERED", now, now, now),
    )
    return doc_key


def _upsert_sheet(connection, doc_key, sheet):
    now = store.now_iso()
    provider_sheet_id = _text(
        sheet.get("sheetId") or sheet.get("providerSheetId") or sheet.get("id"))
    if not provider_sheet_id:
        raise ValueError("provider_sheet_id_required")
    key = sheet_key(doc_key, provider_sheet_id)
    connection.execute(
        """INSERT INTO source_sheets(
             sheet_key,document_key,provider_sheet_id,sheet_name,sheet_kind,
             enabled,health_state,last_discovered_at,metadata_json,created_at,updated_at)
           VALUES(?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(sheet_key) DO UPDATE SET
             sheet_name=excluded.sheet_name,sheet_kind=excluded.sheet_kind,
             enabled=excluded.enabled,last_discovered_at=excluded.last_discovered_at,
             metadata_json=excluded.metadata_json,updated_at=excluded.updated_at""",
        (key, doc_key, provider_sheet_id,
         _text(sheet.get("name") or sheet.get("sheetName")),
         _text(sheet.get("kind") or "jobs"), bool(sheet.get("enabled", True)),
         "DISCOVERED", now,
         json.dumps(sheet.get("metadata") or {}, ensure_ascii=False, sort_keys=True),
         now, now),
    )
    return key


def _lkg_records(connection, sheet_row):
    snapshot_id = sheet_row.get("last_lkg_snapshot_id") if sheet_row else None
    if not snapshot_id:
        return {}
    return {
        row["stable_record_key"]: row["content_hash"]
        for row in connection.execute(
            """SELECT stable_record_key,content_hash
                 FROM source_sheet_snapshot_records WHERE snapshot_id=?""",
            (snapshot_id,),
        ).fetchall()
    }


def _classification(sheet, prior_lkg, current_schema, records, duplicate_keys):
    fetch_status = _text(sheet.get("fetchStatus") or "ok").lower()
    complete = bool(sheet.get("complete", True))
    physical = max(0, int(sheet.get("physicalRows") or len(records)))
    name = _text(sheet.get("name") or sheet.get("sheetName"))
    kind = _text(sheet.get("kind") or "jobs").lower()
    if fetch_status in AUTH_FAILURES:
        return "AUTHORIZATION_LOST", True
    if fetch_status in FETCH_FAILURES:
        return "FETCH_FAILED", True
    if not complete:
        return "PARTIAL_FETCH", True
    if sheet.get("integrityValid") is False:
        return "INTEGRITY_MISMATCH", True
    expected = _text(sheet.get("sourceFileHash"))
    actual = _text(sheet.get("actualFileHash"))
    if expected and actual and expected != actual:
        return "INTEGRITY_MISMATCH", True
    if duplicate_keys:
        return "BUSINESS_KEY_DUPLICATE", True
    if prior_lkg and prior_lkg.get("current_schema_hash") \
            and prior_lkg["current_schema_hash"] != current_schema:
        return "SCHEMA_DRIFT", True
    if physical > 0 and not records:
        if kind in {"guidance", "non_job"} or GUIDANCE_PATTERN.search(name):
            return "GUIDANCE_NON_JOB", False
        return "MAPPING_ERROR", True
    if physical == 0 and not records:
        if prior_lkg and prior_lkg.get("last_lkg_snapshot_id"):
            return "EMPTY_WITH_LKG", True
        return "EMPTY_DATA_REGION", False
    return "VALID", False


def run_manifest(manifest, publisher=None, trigger_kind="scheduled",
                 actor_user_id=None, connection=None):
    """Execute one fail-closed, deterministic monitoring run."""
    if not isinstance(manifest, dict) or not isinstance(manifest.get("documents"), list):
        raise ValueError("monitor manifest must contain a documents list")
    own_connection = connection is None
    db = connection or store.conn()
    run_id = _run_id()
    explicit_idempotency = _text(manifest.get("idempotencyKey"))
    idempotency_key = explicit_idempotency or "capture:" + _manifest_hash(manifest)
    try:
        return _run_manifest(
            manifest, publisher, trigger_kind, actor_user_id, db,
            run_id, idempotency_key)
    except Exception as exc:
        db.rollback()
        failed_at = store.now_iso()
        existing = db.execute(
            "SELECT run_id FROM source_monitor_runs WHERE run_id=?", (run_id,)
        ).fetchone()
        failure_summary = json.dumps({
            "runId": run_id, "status": "FAILED",
            "errorCode": type(exc).__name__,
        }, ensure_ascii=False, sort_keys=True)
        if existing:
            db.execute(
                """UPDATE source_monitor_runs SET status='FAILED',error_code=?,
                     summary_json=?,completed_at=? WHERE run_id=?""",
                (type(exc).__name__, failure_summary, failed_at, run_id),
            )
        else:
            db.execute(
                """INSERT INTO source_monitor_runs(
                     run_id,idempotency_key,trigger_kind,actor_user_id,
                     pipeline_version,status,current_stage,summary_json,error_code,
                     started_at,completed_at)
                   VALUES(?,?,?,?,?,'FAILED','DISCOVER',?,?,?,?)""",
                (run_id, idempotency_key, trigger_kind, actor_user_id,
                 PIPELINE_VERSION, failure_summary, type(exc).__name__,
                 failed_at, failed_at),
            )
        db.execute(
            """UPDATE source_monitor_idempotency SET state='FAILED',completed_at=?
                 WHERE authority_run_id=?""", (failed_at, run_id))
        db.commit()
        raise
    finally:
        if own_connection:
            db.close()


def _run_manifest(manifest, publisher, trigger_kind, actor_user_id, db,
                  run_id, idempotency_key):
    now = store.now_iso()
    db.execute(
        """INSERT INTO source_monitor_runs(
             run_id,idempotency_key,trigger_kind,actor_user_id,pipeline_version,
             status,current_stage,started_at,duplicate_of_run_id)
           VALUES(?,?,?,?,?,'RUNNING','DISCOVER',?,?)""",
        (run_id, idempotency_key, trigger_kind, actor_user_id,
         PIPELINE_VERSION, now, None),
    )
    request_hash = _manifest_hash(manifest)
    db.execute(
        """INSERT INTO source_monitor_idempotency(
             idempotency_key,authority_run_id,state,request_hash,claimed_at)
           VALUES(?,?,'CLAIMED',?,?) ON CONFLICT DO NOTHING""",
        (idempotency_key, run_id, request_hash, now),
    )
    authority = db.execute(
        """SELECT authority_run_id,request_hash,state FROM source_monitor_idempotency
             WHERE idempotency_key=?""", (idempotency_key,)).fetchone()
    if authority and authority["request_hash"] != request_hash:
        raise ValueError("idempotency_key_conflict")
    if (authority and authority["authority_run_id"] != run_id
            and authority["state"] in {"FAILED", "DEGRADED"}):
        db.execute(
            """UPDATE source_monitor_idempotency
                 SET authority_run_id=?,state='CLAIMED',claimed_at=?,completed_at=NULL
                 WHERE idempotency_key=? AND authority_run_id=?
                   AND state IN ('FAILED','DEGRADED')""",
            (run_id, now, idempotency_key, authority["authority_run_id"]),
        )
        authority = db.execute(
            """SELECT authority_run_id,request_hash,state
                 FROM source_monitor_idempotency WHERE idempotency_key=?""",
            (idempotency_key,),
        ).fetchone()
    duplicate = (
        {"run_id": authority["authority_run_id"]}
        if authority and authority["authority_run_id"] != run_id else None)
    if duplicate:
        db.execute(
            "UPDATE source_monitor_runs SET duplicate_of_run_id=? WHERE run_id=?",
            (duplicate["run_id"], run_id),
        )
        _stage_event(
            db, run_id, "PUBLISH", "IDEMPOTENT_NOOP", "COMPLETED",
            detail={"duplicateOfRunId": duplicate["run_id"]})
        summary = {"runId": run_id, "status": "IDEMPOTENT_NOOP",
                   "duplicateOfRunId": duplicate["run_id"], "publishedSheets": 0}
        db.execute(
            """UPDATE source_monitor_runs SET status='COMPLETED',
                 current_stage='PUBLISH',summary_json=?,completed_at=? WHERE run_id=?""",
            (json.dumps(summary, ensure_ascii=False, sort_keys=True), now, run_id),
        )
        db.commit()
        return summary

    _stage_event(db, run_id, "DISCOVER", "STAGE_STARTED", "RUNNING")

    documents = manifest["documents"]
    sheet_work = []
    alerts = []
    quarantined = 0
    for document in documents:
        if not isinstance(document, dict):
            continue
        doc_key = _upsert_document(db, document, run_id)
        discovery_complete = bool(document.get("discoveryComplete", True))
        existing = {
            row["provider_sheet_id"]: dict(row)
            for row in db.execute(
                "SELECT * FROM source_sheets WHERE document_key=? AND enabled=?",
                (doc_key, True),
            ).fetchall()
        }
        sheets = [sheet for sheet in document.get("sheets") or []
                  if isinstance(sheet, dict)]
        discovered_ids = {
            _text(sheet.get("sheetId") or sheet.get("providerSheetId") or sheet.get("id"))
            for sheet in sheets
        }
        superseded_ids = {
            _text(value) for value in document.get("supersededSheetIds") or []
            if _text(value)
        } & set(existing)
        for provider_sheet_id in superseded_ids:
            db.execute(
                """UPDATE source_sheets SET enabled=?,health_state='SUPERSEDED',
                     updated_at=? WHERE sheet_key=?""",
                (False, now, existing[provider_sheet_id]["sheet_key"]),
            )
        document_blocked = not discovery_complete
        if not discovery_complete:
            alerts.append(_alert(
                db, run_id, "PARTIAL_DISCOVERY", "ERROR",
                "document discovery did not prove a complete Sheet list", doc_key))
        else:
            _resolve_alerts(db, doc_key)
        missing = sorted(
            set(existing) - discovered_ids - superseded_ids
        ) if discovery_complete else []
        for provider_sheet_id in missing:
            document_blocked = True
            alerts.append(_alert(
                db, run_id, "SHEET_MISSING", "ERROR",
                f"previously discovered Sheet is absent: {provider_sheet_id}",
                doc_key, existing[provider_sheet_id]["sheet_key"]))
            db.execute(
                "UPDATE source_sheets SET health_state='MISSING',updated_at=? WHERE sheet_key=?",
                (now, existing[provider_sheet_id]["sheet_key"]),
            )
        for sheet in sheets:
            key = _upsert_sheet(db, doc_key, sheet)
            current = dict(db.execute(
                "SELECT * FROM source_sheets WHERE sheet_key=?", (key,)).fetchone())
            raw_records = [dict(record) for record in sheet.get("records") or []
                           if isinstance(record, dict)]
            stable_records = []
            seen = set()
            duplicate_keys = set()
            for record in raw_records:
                try:
                    stable_key = stable_record_key(key, record)
                except ValueError:
                    stable_key = ""
                if not stable_key or stable_key in seen:
                    duplicate_keys.add(stable_key or "missing")
                    continue
                seen.add(stable_key)
                stable_records.append({
                    "stableRecordKey": stable_key,
                    "providerRecordId": next((_text(record.get(field))
                                              for field in NATIVE_RECORD_ID_FIELDS
                                              if _text(record.get(field))), ""),
                    "contentHash": record_content_hash(record),
                    "rowCoordinate": _text(record.get("row_coordinate")
                                           or record.get("row_index")
                                           or record.get("row_number")
                                           or record.get("_source_row_coordinate")
                                           or record.get("_source_row_number")),
                    "record": record,
                })
            current_schema = schema_hash(sheet)
            code, is_quarantine = _classification(
                sheet, current, current_schema, stable_records, duplicate_keys)
            if is_quarantine:
                quarantined += 1
                document_blocked = True
                alerts.append(_alert(
                    db, run_id, code, "ERROR", code.replace("_", " ").lower(),
                    doc_key, key))
            else:
                _resolve_alerts(db, doc_key, key)
            old_records = _lkg_records(db, current)
            new_records = {row["stableRecordKey"]: row["contentHash"]
                           for row in stable_records}
            added = len(set(new_records) - set(old_records))
            removed = len(set(old_records) - set(new_records))
            changed = sum(1 for record_key in set(new_records) & set(old_records)
                          if new_records[record_key] != old_records[record_key])
            content_hash = hashlib.sha256(json.dumps(
                sorted(new_records.items()), separators=(",", ":")
            ).encode("utf-8")).hexdigest()
            snapshot_id = _digest("sms_", run_id, key, content_hash, length=36)
            snapshot_state = (
                "QUARANTINED" if is_quarantine else
                "NON_JOB" if code == "GUIDANCE_NON_JOB" else
                "EMPTY" if code == "EMPTY_DATA_REGION" else "VALIDATED")
            db.execute(
                """INSERT INTO source_sheet_snapshots(
                     snapshot_id,run_id,sheet_key,state,fetch_complete,
                     discovery_complete,schema_hash,content_hash,physical_row_count,
                     structured_record_count,record_count,source_file_hash,captured_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (snapshot_id, run_id, key, snapshot_state,
                 bool(sheet.get("complete", True)), discovery_complete,
                 current_schema, content_hash,
                 max(0, int(sheet.get("physicalRows") or len(raw_records))),
                 len(stable_records), len(stable_records),
                 _text(sheet.get("sourceFileHash")), now),
            )
            for item in stable_records:
                record = item["record"]
                db.execute(
                    """INSERT INTO source_sheet_snapshot_records(
                         snapshot_id,stable_record_key,provider_record_id,
                         content_hash,canonical_job_id,row_coordinate,payload_json,created_at)
                       VALUES(?,?,?,?,?,?,?,?)""",
                    (snapshot_id, item["stableRecordKey"], item["providerRecordId"],
                     item["contentHash"], _text(record.get("job_id")),
                     item["rowCoordinate"], json.dumps(
                         record, ensure_ascii=False, sort_keys=True, default=str), now),
                )
            sheet_run_id = _digest("smsh_", run_id, key, length=32)
            publish_allowed = code == "VALID" and not is_quarantine
            db.execute(
                """INSERT INTO source_sheet_runs(
                     sheet_run_id,run_id,sheet_key,stage,status,fetch_status,
                     physical_row_count,structured_record_count,schema_hash,
                     content_hash,validation_code,quarantine_reason,added_count,
                     changed_count,removed_count,publish_allowed,absence_eligible,
                     lkg_preserved,snapshot_id,started_at,completed_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (sheet_run_id, run_id, key,
                 "QUARANTINE" if is_quarantine else "DIFF",
                 snapshot_state, _text(sheet.get("fetchStatus") or "ok").lower(),
                 max(0, int(sheet.get("physicalRows") or len(raw_records))),
                 len(stable_records), current_schema, content_hash, code,
                 code if is_quarantine else None, added, changed, removed,
                 publish_allowed, False, bool(current.get("last_lkg_snapshot_id")),
                 snapshot_id, now, now),
            )
            db.execute(
                "UPDATE source_sheets SET health_state=?,updated_at=? WHERE sheet_key=?",
                ("QUARANTINED" if is_quarantine else
                 "NON_JOB" if code == "GUIDANCE_NON_JOB" else
                 "EMPTY" if code == "EMPTY_DATA_REGION" else "VALIDATED",
                 now, key),
            )
            _stage_event(
                db, run_id, "FETCH", "STAGE_COMPLETED",
                "FAILED" if _text(sheet.get("fetchStatus") or "ok").lower()
                in AUTH_FAILURES | FETCH_FAILURES else "COMPLETED",
                sheet_run_id=sheet_run_id, sheet_key_value=key,
                detail={"fetchStatus": sheet.get("fetchStatus") or "ok",
                        "physicalRows": max(0, int(
                            sheet.get("physicalRows") or len(raw_records)))})
            _stage_event(
                db, run_id, "VALIDATE", "STAGE_COMPLETED", code,
                sheet_run_id=sheet_run_id, sheet_key_value=key,
                detail={"structuredRecords": len(stable_records),
                        "schemaHash": current_schema})
            _stage_event(
                db, run_id, "DIFF", "STAGE_COMPLETED", "COMPLETED",
                sheet_run_id=sheet_run_id, sheet_key_value=key,
                detail={"added": added, "changed": changed, "removed": removed})
            if is_quarantine:
                _stage_event(
                    db, run_id, "QUARANTINE", "SHEET_QUARANTINED", code,
                    sheet_run_id=sheet_run_id, sheet_key_value=key,
                    detail={"lkgPreserved": bool(current.get("last_lkg_snapshot_id"))})
            sheet_work.append({
                "document": document, "documentKey": doc_key, "sheet": sheet,
                "sheetKey": key, "snapshotId": snapshot_id, "code": code,
                "quarantine": is_quarantine, "records": stable_records,
                "documentBlocked": document_blocked,
            })
        db.execute(
            """UPDATE source_documents SET health_state=?,
                 last_complete_discovery_at=CASE WHEN ? THEN ?
                   ELSE last_complete_discovery_at END,updated_at=?
               WHERE document_key=?""",
            ("QUARANTINED" if document_blocked else "DISCOVERED",
             discovery_complete, now, now, doc_key),
        )
    _stage_event(
        db, run_id, "DISCOVER", "STAGE_COMPLETED", "COMPLETED",
        detail={"documents": len(documents), "sheets": len(sheet_work)})
    db.commit()

    published_sheets = 0
    by_source = {}
    for item in sheet_work:
        source_id = _text(item["document"].get("sourceId"))
        by_source.setdefault(source_id, []).append(item)
    publish_results = []
    for source_id, items in by_source.items():
        valid = [item for item in items if item["code"] == "VALID"
                 and not item["quarantine"]]
        if not valid:
            continue
        document = dict(items[0]["document"])
        document["sourceId"] = source_id
        document["documentKeys"] = sorted({item["documentKey"] for item in items})
        absence_eligible = (
            all(bool(item["document"].get("discoveryComplete", True)) for item in items)
            and not any(item["quarantine"] for item in items)
            and not any(item["documentBlocked"] for item in items)
        )
        published_records = []
        for item in valid:
            for record in item["records"]:
                payload = dict(record["record"])
                payload["source_record_key"] = record["stableRecordKey"]
                payload["_source_document_key"] = item["documentKey"]
                payload["_source_sheet_key"] = item["sheetKey"]
                payload["_source_snapshot_id"] = item["snapshotId"]
                payload["_source_row_coordinate"] = record["rowCoordinate"]
                published_records.append(payload)
        db.execute(
            "UPDATE source_monitor_runs SET current_stage='RECONCILE' WHERE run_id=?",
            (run_id,))
        db.execute(
            """UPDATE source_sheet_runs SET stage='RECONCILE',status='RECONCILING'
                 WHERE run_id=? AND sheet_key IN ({})""".format(
                     ",".join("?" for _ in valid)),
            (run_id, *[item["sheetKey"] for item in valid]),
        )
        _stage_event(
            db, run_id, "RECONCILE", "STAGE_COMPLETED",
            "ABSENCE_ELIGIBLE" if absence_eligible else "LKG_PROTECTED",
            detail={"sourceId": source_id, "records": len(published_records),
                    "absenceEligible": absence_eligible})
        db.commit()
        try:
            result = (publisher or publish_document)(
                document, published_records, absence_eligible, run_id)
            publish_results.append(result or {})
        except Exception as exc:
            for item in valid:
                alerts.append(_alert(
                    db, run_id, "PUBLISH_FAILED", "ERROR", type(exc).__name__,
                    item["documentKey"], item["sheetKey"]))
                db.execute(
                    """UPDATE source_sheet_runs SET stage='QUARANTINE',
                         status='QUARANTINED',validation_code='PUBLISH_FAILED',
                         quarantine_reason=?,publish_allowed=?,absence_eligible=?
                       WHERE run_id=? AND sheet_key=?""",
                    (type(exc).__name__, False, False, run_id, item["sheetKey"]),
                )
                db.execute(
                    "UPDATE source_sheet_snapshots SET state='QUARANTINED' WHERE snapshot_id=?",
                    (item["snapshotId"],),
                )
                _stage_event(
                    db, run_id, "PUBLISH", "STAGE_FAILED", "PUBLISH_FAILED",
                    sheet_key_value=item["sheetKey"],
                    detail={"errorType": type(exc).__name__})
            quarantined += len(valid)
            db.commit()
            continue
        published_at = store.now_iso()
        for item in valid:
            published_sheets += 1
            db.execute(
                """UPDATE source_sheet_snapshots SET state='PUBLISHED',published_at=?
                     WHERE snapshot_id=?""", (published_at, item["snapshotId"]),
            )
            db.execute(
                """UPDATE source_sheets SET health_state='HEALTHY',
                     current_schema_hash=(SELECT schema_hash FROM source_sheet_snapshots
                                           WHERE snapshot_id=?),
                     last_lkg_snapshot_id=?,last_success_at=?,updated_at=?
                   WHERE sheet_key=?""",
                (item["snapshotId"], item["snapshotId"], published_at,
                 published_at, item["sheetKey"]),
            )
            db.execute(
                """UPDATE source_sheet_runs SET stage='PUBLISH',status='PUBLISHED',
                     absence_eligible=?,lkg_preserved=?,completed_at=?
                   WHERE run_id=? AND sheet_key=?""",
                (absence_eligible, False, published_at, run_id, item["sheetKey"]),
            )
            sheet_run = db.execute(
                """SELECT sheet_run_id FROM source_sheet_runs
                     WHERE run_id=? AND sheet_key=?""",
                (run_id, item["sheetKey"]),
            ).fetchone()
            _stage_event(
                db, run_id, "PUBLISH", "STAGE_COMPLETED", "PUBLISHED",
                sheet_run_id=sheet_run["sheet_run_id"] if sheet_run else None,
                sheet_key_value=item["sheetKey"],
                detail={"absenceEligible": absence_eligible})
        for doc_key in document["documentKeys"]:
            db.execute(
                "UPDATE source_documents SET health_state=?,updated_at=? WHERE document_key=?",
                ("HEALTHY" if absence_eligible else "DEGRADED",
                 published_at, doc_key),
            )
        db.commit()

    status = "DEGRADED" if quarantined or alerts else "COMPLETED"
    summary = {
        "runId": run_id,
        "status": status,
        "pipeline": list(PIPELINE_STAGES),
        "documents": len(documents),
        "sheets": len(sheet_work),
        "publishedSheets": published_sheets,
        "quarantinedSheets": quarantined,
        "alerts": len(alerts),
        "publishResults": publish_results,
    }
    completed = store.now_iso()
    db.execute(
        """UPDATE source_monitor_runs SET status=?,current_stage='PUBLISH',
             discovered_documents=?,discovered_sheets=?,published_sheets=?,
             quarantined_sheets=?,alert_count=?,summary_json=?,completed_at=?
           WHERE run_id=?""",
        (status, len(documents), len(sheet_work), published_sheets, quarantined,
         len(alerts), json.dumps(summary, ensure_ascii=False, sort_keys=True),
         completed, run_id),
    )
    db.execute(
        """UPDATE source_monitor_idempotency SET state=?,completed_at=?
             WHERE authority_run_id=?""", (status, completed, run_id))
    db.commit()
    return summary


def publish_document(document, records, absence_eligible, run_id):
    """Publish one fully staged document through the existing durable importer."""
    import tasks
    return tasks.import_authorized_source_jobs(
        _text(document.get("sourceId")), records,
        actor_user_id=document.get("actorUserId"), origin="source_monitor",
        normalize_openings=True,
        source_filename=_text(document.get("title") or document.get("sourceId")),
        raw_record_count=len(records),
        source_metadata={"monitorRunId": run_id, "pipelineVersion": PIPELINE_VERSION},
        absence_eligible=absence_eligible,
    )


def _registered_documents():
    path = os.path.join(os.path.dirname(__file__), "document_sources.json")
    try:
        payload = json.loads(open(path, "r", encoding="utf-8").read())
    except (OSError, ValueError):
        return {}
    return {
        _text(item.get("id")): item
        for item in payload.get("sources") or []
        if isinstance(item, dict) and _text(item.get("id"))
    }


def manifest_from_client_snapshot(snapshot):
    """Build a dynamic monitor manifest from one signed client snapshot."""
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("sources"), dict):
        raise ValueError("invalid_client_snapshot")
    registry = _registered_documents()
    documents = []
    full_snapshot = _text(snapshot.get("sync_mode") or "FULL_SNAPSHOT").upper() \
        == "FULL_SNAPSHOT"
    for source_id, raw_spec in snapshot["sources"].items():
        spec = raw_spec if isinstance(raw_spec, dict) else {
            "status": "ok", "jobs": raw_spec if isinstance(raw_spec, list) else []}
        registered = registry.get(_text(source_id), {})
        document_meta = spec.get("document") if isinstance(spec.get("document"), dict) else {}
        source_url = (document_meta.get("url") or registered.get("url") or "")
        provider = (document_meta.get("provider") or registered.get("provider")
                    or "client_export")
        status = _text(spec.get("status") or "ok").lower()
        fetch_status = "ok" if status == "ok" else (
            "login_required" if status in AUTH_FAILURES | {"unavailable"}
            and _text(spec.get("error_code")).lower() in AUTH_FAILURES | {"login_required"}
            else "failed")
        raw_sheets = spec.get("sheets") if isinstance(spec.get("sheets"), list) else []
        sheets = []
        for index, raw_sheet in enumerate(raw_sheets):
            if not isinstance(raw_sheet, dict):
                continue
            records = raw_sheet.get("records")
            if not isinstance(records, list):
                records = raw_sheet.get("jobs") if isinstance(raw_sheet.get("jobs"), list) else []
            identifier = _text(
                raw_sheet.get("sheetId") or raw_sheet.get("sheet_id")
                or raw_sheet.get("providerSheetId") or raw_sheet.get("id"))
            if not identifier:
                identifier = _digest("export_", source_id, index, length=20)
            sheets.append({
                "sheetId": identifier,
                "name": _text(raw_sheet.get("name") or raw_sheet.get("sheetName")
                              or identifier),
                "kind": _text(raw_sheet.get("kind") or "jobs"),
                "fetchStatus": _text(raw_sheet.get("fetchStatus") or fetch_status),
                "complete": bool(raw_sheet.get("complete", status == "ok")),
                "physicalRows": max(0, int(
                    raw_sheet.get("physicalRows") or raw_sheet.get("physical_rows")
                    or len(records))),
                "schema": raw_sheet.get("schema"),
                "records": records,
                "sourceFileHash": _text(raw_sheet.get("sourceFileHash")
                                        or raw_sheet.get("source_file_hash")),
                "actualFileHash": _text(raw_sheet.get("actualFileHash")
                                        or raw_sheet.get("actual_file_hash")),
                "integrityValid": raw_sheet.get("integrityValid", True),
                "metadata": raw_sheet.get("metadata") or {},
            })
        if not sheets:
            jobs = spec.get("jobs") if isinstance(spec.get("jobs"), list) else []
            sheets = [{
                "sheetId": _text(spec.get("sheet_id") or "legacy-export"),
                "name": _text(spec.get("sheet_name") or "legacy-export"),
                "kind": "jobs", "fetchStatus": fetch_status,
                "complete": bool(status == "ok" and full_snapshot),
                "physicalRows": max(0, int(spec.get("record_count") or len(jobs))),
                "records": jobs,
                "metadata": {"legacyFlatExport": True},
            }]
        documents.append({
            "sourceId": _text(source_id),
            "provider": provider,
            "providerDocumentId": _text(
                document_meta.get("providerDocumentId")
                or registered.get("providerDocumentId")
                or provider_document_id({"url": source_url, "sourceId": source_id})),
            "url": source_url,
            "title": _text(document_meta.get("title") or registered.get("title")
                           or source_id),
            "requiresAuthorization": bool(
                document_meta.get("requiresLogin", registered.get("requiresLogin", True))),
            # Legacy flat exports never prove that all provider Sheets were
            # enumerated. New clients must send an explicit completeness claim.
            "discoveryComplete": bool(
                spec.get("discovery_complete", False) and status == "ok"
                and full_snapshot and raw_sheets),
            "sheets": sheets,
        })
    return {
        "idempotencyKey": _text(snapshot.get("idempotency_key"))
        or "signed:" + _manifest_hash({"documents": documents}),
        "documents": documents,
    }


def process_staged_snapshot(path):
    """Run a signed client upload through monitoring and return sync-cron metrics."""
    with open(path, "r", encoding="utf-8") as handle:
        snapshot = json.load(handle)
    manifest = manifest_from_client_snapshot(snapshot)
    result = run_manifest(manifest, trigger_kind="signed_client_snapshot")
    publish_results = result.get("publishResults") or []
    return {
        "event": "source_monitor_" + result["status"].lower(),
        "new": sum(int(item.get("new") or 0) for item in publish_results),
        "changed": sum(int(item.get("changed") or 0) for item in publish_results),
        "push_new": 0,
        "push_changed": 0,
        "sources": sorted(snapshot.get("sources") or {}),
        "monitorRunId": result["runId"],
        "monitorStatus": result["status"],
        "publishedSheets": result.get("publishedSheets", 0),
        "quarantinedSheets": result.get("quarantinedSheets", 0),
        "alerts": result.get("alerts", 0),
    }


def _sheet_schema(sheet):
    if isinstance(sheet.get("rows"), list) and sheet["rows"]:
        return [_text(value) for value in sheet["rows"][0]]
    records = sheet.get("records") or []
    if records and isinstance(records[0], dict):
        fields = records[0].get("fields")
        return sorted((fields if isinstance(fields, dict) else records[0]).keys())
    return []


def manifest_from_capture(source, captured, idempotency_key=""):
    """Convert one provider capture into independently validated Sheet inputs."""
    from collectors import SourceParseError, parse_tabular_export

    payload = captured.get("payload") or {}
    diagnostic = captured.get("diagnostic") or {}
    payload_sheets = payload.get("sheets") if isinstance(payload, dict) else []
    payload_sheets = payload_sheets if isinstance(payload_sheets, list) else []
    discovered = diagnostic.get("discoveredSheets") or []
    discovered_by_id = {
        _text(item.get("sheetId") or item.get("id")): item
        for item in discovered if isinstance(item, dict)
        and _text(item.get("sheetId") or item.get("id"))
    }
    sheets = []
    grouped_sheets = {}
    source_url = source.get("sourceUrl") or source.get("url") or ""
    url_tab = urllib.parse.parse_qs(
        urllib.parse.urlsplit(source_url).query).get("tab", [""])[0]
    for index, raw_sheet in enumerate(payload_sheets):
        if not isinstance(raw_sheet, dict):
            continue
        identifier = _text(raw_sheet.get("sheetId") or raw_sheet.get("id")
                           or raw_sheet.get("name") or url_tab or "default")
        group = grouped_sheets.setdefault(identifier, {
            "sheetId": identifier,
            "name": _text(raw_sheet.get("name")
                         or discovered_by_id.get(identifier, {}).get("name") or identifier),
            "rows": [], "records": [], "chunks": [],
        })
        rows = raw_sheet.get("rows") if isinstance(raw_sheet.get("rows"), list) else []
        raw_records = (raw_sheet.get("records")
                       if isinstance(raw_sheet.get("records"), list) else [])
        for row in rows:
            fingerprint = json.dumps(row, ensure_ascii=False, sort_keys=True, default=str)
            if fingerprint not in group["chunks"]:
                group["chunks"].append(fingerprint)
                group["rows"].append(row)
        for record in raw_records:
            fingerprint = json.dumps(record, ensure_ascii=False, sort_keys=True, default=str)
            if fingerprint not in group["chunks"]:
                group["chunks"].append(fingerprint)
                group["records"].append(record)
    for index, (identifier, raw_sheet) in enumerate(grouped_sheets.items()):
        rows = raw_sheet["rows"]
        raw_records = raw_sheet["records"]
        physical = len(rows) if rows else len(raw_records)
        jobs = []
        parse_error = ""
        try:
            jobs = parse_tabular_export({"sheets": [raw_sheet]}, source["sourceId"])
        except SourceParseError as exc:
            parse_error = type(exc).__name__
        name = raw_sheet["name"]
        sheets.append({
            "sheetId": identifier,
            "name": name,
            "kind": "guidance" if GUIDANCE_PATTERN.search(name) else "jobs",
            "fetchStatus": "ok",
            "complete": bool(diagnostic.get("captureComplete", True)),
            "physicalRows": physical,
            "schema": _sheet_schema(raw_sheet),
            "records": jobs,
            "metadata": {"captureChunk": index, "parseError": parse_error},
        })
    for identifier, descriptor in discovered_by_id.items():
        if identifier in grouped_sheets:
            continue
        sheets.append({
            "sheetId": identifier,
            "name": _text(descriptor.get("name") or identifier),
            "kind": "jobs",
            "fetchStatus": "not_fetched",
            "complete": False,
            "physicalRows": 0,
            "records": [],
        })
    if not sheets:
        sheets.append({
            "sheetId": _text(url_tab or "default"),
            "name": _text(source.get("title") or "default"),
            "kind": "jobs", "fetchStatus": "ok",
            "complete": bool(diagnostic.get("captureComplete", False)),
            "physicalRows": 0, "records": [],
        })
    return {
        "idempotencyKey": idempotency_key,
        "documents": [{
            "sourceId": source["sourceId"],
            "provider": source.get("provider") or "document",
            "providerDocumentId": provider_document_id(source),
            "url": source_url,
            "title": source.get("name") or source.get("title") or source["sourceId"],
            "requiresAuthorization": bool(source.get("requiresLogin")),
            "discoveryComplete": bool(diagnostic.get("discoveryComplete",
                                                       diagnostic.get("captureComplete", False))),
            "sheets": sheets,
        }],
    }


def monitor_capture(source, captured, actor_user_id=None, trigger_kind="browser"):
    manifest = manifest_from_capture(source, captured)
    manifest["documents"][0]["actorUserId"] = actor_user_id
    return run_manifest(
        manifest, trigger_kind=trigger_kind, actor_user_id=actor_user_id)


def monitor_manual_jobs(source_id, jobs, filename, source_file_hash,
                        actor_user_id=None, discovery_complete=False,
                        sheet_id="manual-upload", sheet_name=""):
    source = next((row for row in store.get_source_management_rows()
                   if row["sourceId"] == source_id), None)
    if not source:
        raise ValueError("unknown_source")
    manifest = {
        "idempotencyKey": (
            "manual-full:" if discovery_complete else "manual:"
        ) + source_id + ":" + source_file_hash,
        "documents": [{
            "sourceId": source_id,
            "provider": source.get("provider") or "manual",
            "providerDocumentId": provider_document_id(source),
            "url": source.get("sourceUrl") or "",
            "title": source.get("name") or filename or source_id,
            "requiresAuthorization": bool(source.get("requiresLogin")),
            "actorUserId": actor_user_id,
            "supersededSheetIds": (
                ["manual-upload"] if discovery_complete
                and sheet_id != "manual-upload" else []
            ),
            # Manual uploads stay partial unless their caller has independently
            # verified that the file is the provider's complete workbook.
            "discoveryComplete": bool(discovery_complete),
            "sheets": [{
                "sheetId": sheet_id or "manual-upload",
                "name": sheet_name or filename or "manual-upload",
                "kind": "jobs", "fetchStatus": "ok", "complete": True,
                "physicalRows": len(jobs), "records": jobs,
                "sourceFileHash": source_file_hash,
                "actualFileHash": source_file_hash,
            }],
        }],
    }
    result = run_manifest(
        manifest, trigger_kind="manual_upload", actor_user_id=actor_user_id)
    # Preserve the existing manual-upload response contract while exposing
    # the auditable monitor run beside it.
    published = (result.get("publishResults") or [{}])[0]
    flattened = {**result, **published, "monitorStatus": result.get("status"),
                 "monitorRunId": result.get("runId")}
    return flattened


def monitor_failure(source, fetch_status, detail="", trigger_kind="browser"):
    """Record a failed source attempt against known sheets without publishing."""
    db = store.conn()
    documents = [dict(row) for row in db.execute(
        "SELECT * FROM source_documents WHERE source_id=? AND enabled=?",
        (_text(source.get("sourceId")), True),
    ).fetchall()]
    known_sheets = []
    for document in documents:
        known_sheets.extend(dict(row) for row in db.execute(
            "SELECT * FROM source_sheets WHERE document_key=? AND enabled=?",
            (document["document_key"], True),
        ).fetchall())
    db.close()
    if not known_sheets:
        known_sheets = [{
            "provider_sheet_id": _text(
                urllib.parse.parse_qs(urllib.parse.urlsplit(
                    source.get("sourceUrl") or source.get("url") or "").query
                ).get("tab", [""])[0] or "default"),
            "sheet_name": source.get("name") or source.get("title") or "default",
            "sheet_kind": "jobs",
        }]
    manifest = {
        "documents": [{
            "sourceId": source["sourceId"],
            "provider": source.get("provider") or "document",
            "providerDocumentId": provider_document_id(source),
            "url": source.get("sourceUrl") or source.get("url") or "",
            "title": source.get("name") or source.get("title") or source["sourceId"],
            "requiresAuthorization": bool(source.get("requiresLogin")),
            "discoveryComplete": False,
            "sheets": [{
                "sheetId": row["provider_sheet_id"],
                "name": row.get("sheet_name") or row["provider_sheet_id"],
                "kind": row.get("sheet_kind") or "jobs",
                "fetchStatus": fetch_status,
                "complete": False,
                "physicalRows": 0,
                "records": [],
                "metadata": {"error": _text(detail)},
            } for row in known_sheets],
        }],
    }
    return run_manifest(manifest, trigger_kind=trigger_kind)


def dashboard(limit=50):
    db = store.conn()
    runs = [dict(row) for row in db.execute(
        """SELECT * FROM source_monitor_runs
             ORDER BY started_at DESC,run_id DESC LIMIT ?""", (max(1, min(200, int(limit))),)
    ).fetchall()]
    sheets = [dict(row) for row in db.execute(
        """SELECT s.*,d.source_id,d.provider,d.title AS document_title,
                  r.status AS last_run_status,r.validation_code,r.quarantine_reason,
                  r.physical_row_count,r.structured_record_count,r.added_count,
                  r.changed_count,r.removed_count,r.started_at AS last_run_at
             FROM source_sheets s JOIN source_documents d USING(document_key)
             LEFT JOIN source_sheet_runs r ON r.sheet_run_id=(
               SELECT rr.sheet_run_id FROM source_sheet_runs rr
                WHERE rr.sheet_key=s.sheet_key
                ORDER BY rr.started_at DESC,rr.sheet_run_id DESC LIMIT 1)
            ORDER BY d.source_id,s.sheet_name,s.provider_sheet_id"""
    ).fetchall()]
    alerts = [dict(row) for row in db.execute(
        """SELECT a.*,d.source_id,s.sheet_name FROM source_monitor_alerts a
             LEFT JOIN source_documents d ON d.document_key=a.document_key
             LEFT JOIN source_sheets s ON s.sheet_key=a.sheet_key
            WHERE a.state='OPEN' ORDER BY a.created_at DESC,a.alert_id DESC LIMIT 200"""
    ).fetchall()]
    db.close()
    for run in runs:
        try:
            run["summary"] = json.loads(run.pop("summary_json") or "{}")
        except (TypeError, ValueError):
            run["summary"] = {}
    return {
        "pipeline": list(PIPELINE_STAGES),
        "runs": runs, "sheets": sheets, "alerts": alerts,
        "summary": {
            "documents": len({row["document_key"] for row in sheets}),
            "sheets": len(sheets),
            "healthySheets": sum(row.get("health_state") == "HEALTHY" for row in sheets),
            "openAlerts": len(alerts),
        },
    }
