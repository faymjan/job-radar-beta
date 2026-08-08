# -*- coding: utf-8 -*-
"""Local client-sync -> ordinary-user visibility end-to-end acceptance."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
CLIENT = os.path.join(ROOT, "client_sync")
PORT = int(os.environ.get("TEST_PORT", "38149"))
BASE = f"http://127.0.0.1:{PORT}"
EMAIL = "e2e-user@example.test"
PASSWORD = "E2e-Visible-2026!"
SECRET = "s" * 24

sys.path.insert(0, APP)
sys.path.insert(0, CLIENT)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


OPENER = urllib.request.build_opener(_NoRedirect)


def _request(method, path, body=None, cookie="", csrf=""):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if cookie:
        req.add_header("Cookie", cookie)
    if csrf:
        req.add_header("X-CSRF-Token", csrf)
    try:
        response = OPENER.open(req, timeout=20)
        raw = response.read().decode("utf-8")
        return response.status, json.loads(raw) if raw else {}, response.headers
    except urllib.error.HTTPError as exc:
        try:
            payload = json.loads(exc.read().decode("utf-8"))
        except Exception:
            payload = {}
        return exc.code, payload, exc.headers


def _start_server(env, hybrid_enabled):
    run_env = dict(env)
    run_env["ENABLE_HYBRID_JOB_READ"] = "1" if hybrid_enabled else "0"
    proc = subprocess.Popen(
        [sys.executable, "job_radar.py", "serve"],
        cwd=APP,
        env=run_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    for _ in range(120):
        try:
            status, payload, _ = _request("GET", "/api/health")
            if status == 200 and payload.get("ok") is True:
                return proc
        except Exception:
            pass
        if proc.poll() is not None:
            break
        time.sleep(0.1)
    proc.terminate()
    try:
        output = proc.communicate(timeout=5)[0].decode("utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        proc.kill()
        output = proc.communicate(timeout=5)[0].decode("utf-8", errors="replace")
    raise RuntimeError("local server did not start\n" + output[-3000:])


def _stop_server(proc):
    if not proc:
        return
    proc.terminate()
    try:
        proc.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate(timeout=5)


def _sign_payload(sync_client, sources, idempotency_key, dry_run):
    payload = sync_client.build_snapshot(sources, "visibility-e2e")
    payload["nonce"] = os.urandom(16).hex()
    payload["idempotency_key"] = idempotency_key
    payload["dry_run"] = bool(dry_run)
    return sync_client.sign_payload(payload, SECRET)


def _job(job_id, company, position, location="", requirements="", apply_url="",
         source_job_key="", batch="公开 Beta 验收"):
    return {
        "job_id": job_id,
        "job_key": job_id,
        "company": company,
        "position": position,
        "location": location,
        "industry": "",
        "batch": batch,
        "jiebie_years": [],
        "requirements": requirements,
        "apply_url": apply_url,
        "deadline_at": "",
        "deadline_raw": "招满即止",
        "deadline_evidence": "招满即止",
        "sources": ["td1"],
        "source_job_key": source_job_key or f"td1:{job_id}",
    }


def _counts(store):
    c = store.conn()
    result = {
        "jobs": int(c.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]),
        "sourceRecords": int(c.execute(
            "SELECT COUNT(*) FROM job_source_records").fetchone()[0]),
        "canonicalJobs": int(c.execute(
            "SELECT COUNT(*) FROM fusion_canonical_jobs").fetchone()[0]),
        "importBatches": int(c.execute(
            "SELECT COUNT(*) FROM source_import_batches").fetchone()[0]),
        "uploadReceipts": int(c.execute(
            "SELECT COUNT(*) FROM sync_upload_receipts").fetchone()[0]),
        "applications": int(c.execute(
            "SELECT COUNT(*) FROM applications").fetchone()[0]),
        "history": int(c.execute(
            "SELECT COUNT(*) FROM job_diff_log").fetchone()[0]),
    }
    c.close()
    catalog = store.get_job_catalog_stats()
    result["visibleJobs"] = int(catalog["visibleRows"])
    result["activeVisibleJobs"] = int(catalog["activeVisibleRows"])
    import hybrid_jobs
    confirmed = hybrid_jobs.comparison({}, page_size=20)["canonicalOverlayCount"]
    result["canonicalVisibleJobs"] = int(confirmed)
    result["legacyPassthroughJobs"] = max(0, result["visibleJobs"] - int(confirmed))
    return result


def _seed(store):
    now = store.now_iso()
    existing_id = "e2e-existing-update"
    canonical_seed_id = "e2e-canonical-seed"
    existing = _job(
        existing_id, "E2E 存量企业", "存量数据工程师", "上海",
        "旧要求：SQL", "https://jobs.local.test/existing",
    )
    canonical_seed = _job(
        canonical_seed_id, "E2E 存量企业", "数据分析师", "北京",
        "旧读取要求", "https://jobs.local.test/canonical-seed",
    )
    for job in (existing, canonical_seed):
        source = dict(job)
        source.update({
            "_import_batch_id": "seed-batch",
            "_source_filename": "seed.json",
            "_source_row_number": 1,
            "_imported_at": now,
            "_provenance_quality": "captured",
        })
        store.upsert_job(job, source_records={"td1": source})

    employer_id = store.company_key("E2E 存量企业")
    c = store.conn()
    c.execute(
        """INSERT INTO employer_entities(
             employer_id,canonical_name,entity_type,created_at,updated_at)
           VALUES(?,?,?,?,?)""",
        (employer_id, "E2E 存量企业", "PRIVATE_COMPANY", now, now),
    )
    raw_id = "raw-e2e-canonical-seed"
    canonical_id = "cj-e2e-canonical-seed"
    c.execute(
        """INSERT INTO raw_job_source_record(
             raw_record_id,source_id,batch_id,raw_company_name,raw_job_title,
             raw_payload,import_time,content_hash)
           VALUES(?,?,?,?,?,?,?,?)""",
        (raw_id, "td1", "seed-batch", "E2E 存量企业", "数据分析师",
         json.dumps(canonical_seed, ensure_ascii=False), now, "seed-content-hash"),
    )
    c.execute(
        """INSERT INTO fusion_canonical_jobs(
             canonical_job_id,canonical_employer_id,canonical_title,location,
             requirement,application_url,source_count,quality_score,quality_level,
             job_status,production_job_id,created_at,updated_at)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (canonical_id, employer_id, "Canonical 混合读取标题", "北京",
         "Canonical 完整要求", canonical_seed["apply_url"], 1, 90, "A",
         "ACTIVE", canonical_seed_id, now, now),
    )
    c.execute(
        """INSERT INTO fusion_source_job_record(
             source_record_id,raw_record_id,source_id,canonical_job_id,raw_title,
             content_hash,match_type,match_confidence,created_at,updated_at)
           VALUES(?,?,?,?,?,?,?,?,?,?)""",
        ("fsr-e2e-canonical-seed", raw_id, "td1", canonical_id,
         "数据分析师", "seed-content-hash", "EXACT_MATCH", 1, now, now),
    )
    c.execute(
        """INSERT INTO job_diff_log(job_id,change_type,changed_fields,at)
           VALUES(?,?,?,?)""",
        (existing_id, "new", "{}", now),
    )
    c.commit()
    c.close()
    return existing_id, canonical_seed_id


def _find_item(cookie, job_id, keyword="E2E"):
    query = urllib.parse.urlencode({
        "page": 1, "pageSize": 50, "keyword": keyword, "sort": "updated",
    })
    status, payload, _ = _request(
        "GET", f"/api/v2/jobs?{query}", cookie=cookie)
    assert status == 200, (status, payload)
    return next((item for item in payload.get("items", [])
                 if item.get("job_id") == job_id), None), payload


def main():
    tmp = tempfile.mkdtemp(prefix="jrb_local_sync_visibility_")
    data_dir = os.path.join(tmp, "data")
    os.makedirs(data_dir, exist_ok=True)
    env = dict(os.environ)
    env.update({
        "DATABASE_BACKEND": "sqlite",
        "DATABASE_URL": "",
        "SESSION_SECRET": "x" * 24,
        "SIGN_SECRET": "y" * 24,
        "CSRF_SECRET": "z" * 24,
        "SYNC_SECRET": SECRET,
        "JOBRADAR_DATA_DIR": data_dir,
        "JOBRADAR_PORT": str(PORT),
        "JOBRADAR_BIND": "127.0.0.1",
        "SECURE_COOKIE": "0",
        "JOBRADAR_ENVIRONMENT": "development",
        "REGISTRATION_MODE": "invite",
        "JOBRADAR_RECONCILE_MODE": "0",
        "JOBRADAR_TEST_MODE": "1",
        "ENABLE_HYBRID_JOB_READ": "1",
        "HYBRID_READ_TEST_EMAILS": EMAIL,
        "ENABLE_FRESH_GRADUATE_VIEW": "0",
        "ENABLE_PREVIOUS_GRADUATE_VIEW": "0",
        "ENABLE_AUDIENCE_FILTERING": "0",
        "ENABLE_OFFICIAL_PRIMARY_SWITCH": "0",
        "PYTHONPATH": APP,
        "PYTHONPYCACHEPREFIX": os.path.join(tmp, "pycache"),
    })
    os.environ.update(env)
    import store
    import sync_client

    server = None
    report = {}
    try:
        store.init_db()
        existing_id, canonical_seed_id = _seed(store)
        invite = store.create_invite(EMAIL)
        server = _start_server(env, hybrid_enabled=True)

        status, registered, headers = _request("POST", "/api/register", {
            "invite_code": invite,
            "email": EMAIL,
            "display_name": "E2E 普通用户",
            "password": PASSWORD,
        })
        assert status == 200 and registered.get("ok") is True
        cookie = "sid=" + headers.get("Set-Cookie").split("sid=", 1)[1].split(";", 1)[0]
        csrf = registered["csrf_token"]
        session_status, session_payload, _ = _request(
            "GET", "/api/v2/session", cookie=cookie)
        assert session_status == 200
        assert session_payload["user"]["role"] == "user"

        app_status, _, _ = _request("POST", "/api/v2/applications", {
            "jobId": existing_id, "status": "intended", "note": "同步前关系保护",
        }, cookie=cookie, csrf=csrf)
        assert app_status == 201

        before = _counts(store)
        c = store.conn()
        before_job_ids = {
            row["job_id"] for row in c.execute("SELECT job_id FROM jobs").fetchall()
        }
        before_application = dict(c.execute(
            "SELECT * FROM applications WHERE user_id=? AND job_id=?",
            (registered["user_id"], existing_id),
        ).fetchone())
        before_history_row = dict(c.execute(
            "SELECT * FROM job_diff_log WHERE job_id=? ORDER BY id LIMIT 1",
            (existing_id,),
        ).fetchone())
        c.close()

        incomplete_id = "e2e-new-company-incomplete"
        existing_new_id = "e2e-existing-company-new"
        unknown_id = "e2e-eligibility-unknown"
        possible_a = "e2e-possible-duplicate-a"
        possible_b = "e2e-possible-duplicate-b"
        incomplete = _job(
            incomplete_id, "E2E 全新企业", "数据运营助理",
            "", "", "", "td1:e2e-incomplete",
        )
        existing_new = _job(
            existing_new_id, "E2E 存量企业", "全新平台工程师",
            "深圳", "负责平台工程", "https://jobs.local.test/existing-new",
            "td1:e2e-existing-new",
        )
        existing_update = _job(
            existing_id, "E2E 存量企业", "存量数据工程师",
            "上海", "补全要求：SQL、Python、数据建模",
            "https://jobs.local.test/existing", "td1:e2e-existing-update",
        )
        unknown = _job(
            unknown_id, "E2E 资格待确认企业", "研究助理",
            "杭州", "招聘对象以公告后续说明为准",
            "https://jobs.local.test/unknown", "td1:e2e-unknown",
        )
        duplicate_a = _job(
            possible_a, "E2E 相似岗位企业", "产品运营专员",
            "广州", "负责产品运营", "https://jobs.local.test/possible-a",
            "td1:e2e-possible-a",
        )
        duplicate_b = _job(
            possible_b, "E2E 相似岗位企业", "产品运营专员",
            "广州", "负责产品运营及用户反馈",
            "https://jobs.local.test/possible-b", "td1:e2e-possible-b",
        )
        source_rows = [
            incomplete, existing_new, existing_update, unknown,
            duplicate_a, duplicate_b, dict(existing_new),
        ]
        sources = {
            "td1": {"status": "ok", "error_code": "", "jobs": source_rows},
        }

        dry_payload = _sign_payload(
            sync_client, sources, "e2e-dry-run-visibility", True)
        dry_status, dry_response = sync_client.upload_snapshot(
            dry_payload, BASE)
        assert dry_status == 200 and dry_response.get("status") == "DRY_RUN"
        after_dry = _counts(store)
        assert after_dry["jobs"] == before["jobs"]
        assert after_dry["sourceRecords"] == before["sourceRecords"]
        assert after_dry["importBatches"] == before["importBatches"]

        real_payload = _sign_payload(
            sync_client, sources, "e2e-real-upload-visibility", False)
        upload_status, upload_response = sync_client.upload_snapshot(
            real_payload, BASE)
        assert upload_status == 200 and upload_response.get("status") == "STAGED"
        repeat_status, repeat_response = sync_client.upload_snapshot(
            real_payload, BASE)
        assert repeat_status == 200 and repeat_response.get("replayed") is True

        cron = subprocess.run(
            [sys.executable, "job_radar.py", "sync-cron"],
            cwd=APP, env=env, capture_output=True, text=True, timeout=30)
        assert cron.returncode == 0, cron.stdout + cron.stderr
        after = _counts(store)

        incomplete_item, list_payload = _find_item(cookie, incomplete_id)
        assert incomplete_item is not None
        assert incomplete_item.get("information_status") == "partially_public"
        assert "未公开" in str(incomplete_item.get("information_reason") or "")
        existing_new_item, _ = _find_item(cookie, existing_new_id)
        assert existing_new_item is not None
        unknown_item, _ = _find_item(cookie, unknown_id)
        assert unknown_item is not None
        possible_a_item, _ = _find_item(cookie, possible_a)
        possible_b_item, _ = _find_item(cookie, possible_b)
        assert possible_a_item is not None and possible_b_item is not None

        status, detail, _ = _request(
            "GET", f"/api/v2/jobs/{existing_id}", cookie=cookie)
        assert status == 200
        assert detail["job"]["requirements"] == "补全要求：SQL、Python、数据建模"
        assert detail["job"]["job_id"] == existing_id

        c = store.conn()
        all_new_ids = {
            incomplete_id, existing_new_id, unknown_id, possible_a, possible_b,
        }
        linked_sources = int(c.execute(
            "SELECT COUNT(*) FROM job_source_records WHERE source_id='td1' "
            "AND job_id IN (?,?,?,?,?)",
            tuple(sorted(all_new_ids)),
        ).fetchone()[0])
        duplicate_job_rows = int(c.execute(
            "SELECT COUNT(*) FROM jobs WHERE job_id=?",
            (existing_new_id,),
        ).fetchone()[0])
        import_batch_delta = int(c.execute(
            "SELECT COUNT(*) FROM source_import_batches").fetchone()[0]) - before["importBatches"]
        receipts = int(c.execute(
            "SELECT COUNT(*) FROM sync_upload_receipts").fetchone()[0]) - before["uploadReceipts"]
        unknown_classification = c.execute(
            "SELECT audience_type FROM job_graduate_eligibility WHERE job_id=?",
            (unknown_id,),
        ).fetchone()
        after_application = dict(c.execute(
            "SELECT * FROM applications WHERE user_id=? AND job_id=?",
            (registered["user_id"], existing_id),
        ).fetchone())
        after_history_row = dict(c.execute(
            "SELECT * FROM job_diff_log WHERE id=?",
            (before_history_row["id"],),
        ).fetchone())
        c.close()
        assert linked_sources == len(all_new_ids)
        assert duplicate_job_rows == 1
        assert import_batch_delta == 1
        assert receipts == 2
        assert unknown_classification is None or unknown_classification["audience_type"] in (
            "UNCERTAIN", "UNKNOWN")
        assert before_application == after_application
        assert before_history_row == after_history_row
        c = store.conn()
        after_job_ids = {
            row["job_id"] for row in c.execute("SELECT job_id FROM jobs").fetchall()
        }
        c.close()
        assert before_job_ids.issubset(after_job_ids)

        # Upload visibility is proven before any restart.
        same_process_visibility = all(
            item is not None for item in (
                incomplete_item, existing_new_item, unknown_item,
                possible_a_item, possible_b_item,
            )
        )
        assert same_process_visibility

        canonical_on, on_payload = _find_item(cookie, canonical_seed_id)
        assert canonical_on and canonical_on["position"] == "Canonical 混合读取标题", {
            "item": canonical_on,
            "hybridRead": on_payload.get("hybridRead"),
        }
        _stop_server(server)
        server = _start_server(env, hybrid_enabled=False)
        canonical_off, off_payload = _find_item(cookie, canonical_seed_id)
        assert canonical_off and canonical_off["position"] == "数据分析师"
        for job_id in all_new_ids:
            item, _ = _find_item(cookie, job_id)
            assert item is not None
        _stop_server(server)
        server = _start_server(env, hybrid_enabled=True)
        canonical_restored, restored_payload = _find_item(cookie, canonical_seed_id)
        assert canonical_restored
        assert canonical_restored["position"] == "Canonical 混合读取标题"
        for job_id in all_new_ids:
            item, _ = _find_item(cookie, job_id)
            assert item is not None

        report = {
            "result": "PASS",
            "before": before,
            "after": after,
            "upload": {
                "dryRun": dry_response,
                "first": upload_response,
                "repeat": repeat_response,
                "syncCron": cron.stdout.strip(),
                "payloadRecords": len(source_rows),
                "uniquePayloadJobs": len({row["job_id"] for row in source_rows}),
                "duplicateSkipped": len(source_rows) - len({row["job_id"] for row in source_rows}),
                "new": after["jobs"] - before["jobs"],
                "updated": 1,
            },
            "assertions": {
                "newCompanyIncompleteVisible": True,
                "unknownEligibilityVisible": True,
                "existingCompanyNewVisible": True,
                "existingJobUpdatedWithoutDuplicate": True,
                "possibleDuplicatesRemainSeparate": True,
                "sameIdempotencyKeyNoSecondBatch": True,
                "allNewSourcesLinked": linked_sources == len(all_new_ids),
                "ordinaryUserCanRead": True,
                "hybridDisableRestoresLegacy": True,
                "hybridEnableRestoresOverlay": True,
                "relationshipsPreserved": True,
                "visibleWithoutRestartOrFrontendBuild": same_process_visibility,
            },
            "details": {
                "normalUserRole": session_payload["user"]["role"],
                "importBatchDelta": import_batch_delta,
                "receiptDelta": receipts,
                "listTotalAfter": list_payload["total"],
                "listTotalHybridOff": off_payload["total"],
                "listTotalHybridRestored": restored_payload["total"],
                "testDatabase": os.path.join(data_dir, "job-radar-beta.sqlite3"),
            },
        }
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        report = {
            "result": "FAIL",
            "error": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc(),
        }
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 1
    finally:
        _stop_server(server)
        if os.environ.get("KEEP_E2E_DATA") != "1":
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
