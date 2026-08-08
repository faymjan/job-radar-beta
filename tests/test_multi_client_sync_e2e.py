# -*- coding: utf-8 -*-
"""Two-client sync, three-layer deduplication and visibility acceptance."""
from __future__ import annotations

import concurrent.futures
import json
import os
import shutil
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
PORT = int(os.environ.get("TEST_PORT", "38183"))
BASE = f"http://127.0.0.1:{PORT}"
EMAIL = "multi-sync-user@example.test"
PASSWORD = "Multi-Sync-Visible-2026!"
CLIENT_A = "CLIENT_A"
CLIENT_B = "CLIENT_B"
SECRET_A = "client-a-secret-2026-acceptance"
SECRET_B = "client-b-secret-2026-acceptance"

sys.path.insert(0, APP)
sys.path.insert(0, CLIENT)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


OPENER = urllib.request.build_opener(_NoRedirect)


def _request(method, path, body=None, cookie="", csrf=""):
    data = (json.dumps(body, ensure_ascii=False).encode("utf-8")
            if body is not None else None)
    request = urllib.request.Request(BASE + path, data=data, method=method)
    if data is not None:
        request.add_header("Content-Type", "application/json")
    if cookie:
        request.add_header("Cookie", cookie)
    if csrf:
        request.add_header("X-CSRF-Token", csrf)
    try:
        response = OPENER.open(request, timeout=20)
        raw = response.read().decode("utf-8")
        return response.status, json.loads(raw) if raw else {}, response.headers
    except urllib.error.HTTPError as exc:
        try:
            payload = json.loads(exc.read().decode("utf-8"))
        except Exception:
            payload = {}
        return exc.code, payload, exc.headers


def _start_server(env, hybrid_enabled=True):
    run_env = dict(env)
    run_env["ENABLE_HYBRID_JOB_READ"] = "1" if hybrid_enabled else "0"
    proc = subprocess.Popen(
        [sys.executable, "job_radar.py", "serve"],
        cwd=APP, env=run_env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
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
    output = proc.communicate(timeout=5)[0].decode(
        "utf-8", errors="replace")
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


def _job(job_id, source_id, source_record_key, company, position,
         location="", requirements="", apply_url="", source_updated_at="",
         batch="", enrichment_type=""):
    row = {
        "job_id": job_id,
        "job_key": job_id,
        "source_record_key": source_record_key,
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
        "sources": [source_id],
        "source_updated_at": source_updated_at,
    }
    if enrichment_type:
        row["enrichment_type"] = enrichment_type
    return row


def _signed(sync_client, client_id, secret, sources, idem,
            sync_mode="INCREMENTAL", dry_run=False):
    payload = sync_client.build_snapshot(
        sources, client_id, sync_mode=sync_mode)
    payload["nonce"] = os.urandom(16).hex()
    payload["idempotency_key"] = idem
    payload["dry_run"] = bool(dry_run)
    return sync_client.sign_payload(payload, secret)


def _upload(payload):
    status, response, _ = _request(
        "POST", "/api/sync/upload", payload)
    return status, response


def _run_cron(env, expect_success=True):
    result = subprocess.run(
        [sys.executable, "job_radar.py", "sync-cron"],
        cwd=APP, env=env, capture_output=True, text=True, timeout=30)
    if expect_success:
        assert result.returncode == 0, result.stdout + result.stderr
    else:
        assert result.returncode != 0, result.stdout + result.stderr
    return result


def _find_job(cookie, job_id, keyword="并发验收"):
    query = urllib.parse.urlencode({
        "page": 1, "pageSize": 100, "keyword": keyword, "sort": "updated"})
    status, payload, _ = _request(
        "GET", f"/api/v2/jobs?{query}", cookie=cookie)
    assert status == 200, (status, payload)
    item = next((
        row for row in payload.get("items", [])
        if row.get("job_id") == job_id), None)
    return item, payload


def _visible_count(store):
    return int(store.get_job_catalog_stats()["activeVisibleRows"])


def _register_user(store):
    invite = store.create_invite(EMAIL)
    status, payload, headers = _request("POST", "/api/register", {
        "invite_code": invite,
        "email": EMAIL,
        "display_name": "多人同步普通用户",
        "password": PASSWORD,
    })
    assert status == 200 and payload.get("ok") is True
    cookie = "sid=" + headers.get("Set-Cookie").split(
        "sid=", 1)[1].split(";", 1)[0]
    return payload, cookie


def _seed_relationship(store, user_id, cookie, csrf):
    seed = _job(
        "multi-existing-seed", "td1", "seed-existing",
        "并发验收存量企业", "并发验收存量岗位", "上海",
        "原始字段", "https://multi.test/jobs/existing",
        "2026-07-25T08:00:00+08:00")
    store.upsert_job(seed, source_records={"td1": seed})
    status, _, _ = _request("POST", "/api/v2/applications", {
        "jobId": seed["job_id"], "status": "intended", "note": "关系保护",
    }, cookie=cookie, csrf=csrf)
    assert status == 201
    c = store.conn()
    application = dict(c.execute(
        """SELECT * FROM applications
            WHERE user_id=? AND job_id=?""",
        (user_id, seed["job_id"]),
    ).fetchone())
    history = [
        dict(row) for row in c.execute(
            "SELECT * FROM job_diff_log WHERE job_id=? ORDER BY id",
            (seed["job_id"],),
        ).fetchall()]
    c.close()
    return seed, application, history


def _receipt_metrics(store):
    c = store.conn()
    rows = c.execute(
        """SELECT response_json FROM sync_upload_receipts_v2
            WHERE status='COMMITTED'""").fetchall()
    totals = {
        "inserted_source_record_count": 0,
        "updated_source_record_count": 0,
        "skipped_source_record_count": 0,
        "canonical_job_created_count": 0,
        "canonical_job_linked_count": 0,
        "possible_match_count": 0,
        "conflict_count": 0,
    }
    for row in rows:
        payload = json.loads(row["response_json"] or "{}")
        for key in totals:
            totals[key] += int(payload.get(key) or 0)
    totals["committed_batch_count"] = len(rows)
    totals["duplicate_receipt_count"] = int(c.execute(
        """SELECT COUNT(*) FROM sync_upload_receipts_v2
            WHERE status='DUPLICATE'""").fetchone()[0])
    c.close()
    return totals


def main():
    tmp = tempfile.mkdtemp(prefix="jrb_multi_client_sync_")
    data_dir = os.path.join(tmp, "data")
    os.makedirs(data_dir, exist_ok=True)
    clients_json = json.dumps({
        CLIENT_A: {
            "client_name": "FAYMEG_MAC",
            "operator_name": "Operator A",
            "secret": SECRET_A,
        },
        CLIENT_B: {
            "client_name": "PARTNER_MAC",
            "operator_name": "Operator B",
            "secret": SECRET_B,
        },
    })
    env = dict(os.environ)
    env.update({
        "DATABASE_BACKEND": "sqlite",
        "DATABASE_URL": "",
        "SESSION_SECRET": "session-secret-multi-client-2026",
        "SIGN_SECRET": "sign-secret-multi-client-2026",
        "CSRF_SECRET": "csrf-secret-multi-client-2026",
        "SYNC_SECRET": "legacy-secret-multi-client-2026",
        "SYNC_CLIENT_SECRETS_JSON": clients_json,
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
        "PYTHONPATH": APP,
        "PYTHONPYCACHEPREFIX": os.path.join(tmp, "pycache"),
    })
    os.environ.update(env)
    import store
    import sync_client

    server = None
    upload_request_count = 0
    duplicate_responses = 0
    try:
        store.init_db()
        # Keep startup focused on this isolated fixture instead of importing
        # the repository's full baseline into the temporary database.
        preseed = _job(
            "multi-existing-seed", "td1", "seed-existing",
            "并发验收存量企业", "并发验收存量岗位", "上海",
            "原始字段", "https://multi.test/jobs/existing",
            "2026-07-25T08:00:00+08:00")
        store.upsert_job(preseed, source_records={"td1": preseed})
        server = _start_server(env, hybrid_enabled=True)
        registered, cookie = _register_user(store)
        seed, before_application, before_history = _seed_relationship(
            store, registered["user_id"], cookie, registered["csrf_token"])
        visible_before = _visible_count(store)
        c = store.conn()
        original_job_ids = {
            row["job_id"] for row in c.execute(
                "SELECT job_id FROM jobs").fetchall()}
        c.close()

        # Scenario 1: same source/key/content, different client and idempotency.
        same = _job(
            "same-source-a", "td1", "same-source-record",
            "并发验收同源企业", "并发验收同源岗位", "北京", "相同内容",
            "https://multi.test/jobs/same-source",
            "2026-07-25T09:00:00+08:00")
        spec_same = {"td1": {
            "status": "COMPLETE_SUCCESS", "jobs": [same]}}
        first_payload = _signed(
            sync_client, CLIENT_A, SECRET_A, spec_same, "same-source-a")
        status, first_response = _upload(first_payload)
        upload_request_count += 1
        assert status == 200 and first_response["status"] == "STAGED"
        _run_cron(env)
        second_payload = _signed(
            sync_client, CLIENT_B, SECRET_B, spec_same, "same-source-b")
        status, second_response = _upload(second_payload)
        upload_request_count += 1
        assert status == 200 and second_response.get("duplicateBatch") is True
        duplicate_responses += 1
        # Same idempotency request returns the existing receipt.
        status, replay = _upload(first_payload)
        upload_request_count += 1
        assert status == 200 and replay.get("replayed") is True
        duplicate_responses += 1

        same_with_newer_timestamp = dict(same)
        same_with_newer_timestamp[
            "source_updated_at"] = "2026-07-25T09:30:00+08:00"
        status, _ = _upload(_signed(
            sync_client, CLIENT_B, SECRET_B,
            {"td1": {
                "status": "COMPLETE_SUCCESS",
                "jobs": [same_with_newer_timestamp]}},
            "same-content-newer-timestamp"))
        upload_request_count += 1
        assert status == 200
        _run_cron(env)

        # Scenario 2: same source/key, newer content => one row, revision +1.
        revised = dict(same)
        revised.update({
            "job_id": "same-source-b-different-local-id",
            "requirements": "更新后的内容",
            "source_updated_at": "2026-07-25T10:00:00+08:00",
        })
        status, _ = _upload(_signed(
            sync_client, CLIENT_B, SECRET_B,
            {"td1": {"status": "COMPLETE_SUCCESS", "jobs": [revised]}},
            "same-source-revision"))
        upload_request_count += 1
        assert status == 200
        _run_cron(env)
        conflicting = dict(revised)
        conflicting["requirements"] = "同一来源更新时间的冲突内容"
        status, _ = _upload(_signed(
            sync_client, CLIENT_A, SECRET_A,
            {"td1": {
                "status": "COMPLETE_SUCCESS", "jobs": [conflicting]}},
            "same-source-equal-time-conflict"))
        upload_request_count += 1
        assert status == 200
        _run_cron(env)

        # Scenario 3: different source, same official application URL.
        cross_a = _job(
            "cross-source-a", "td_spring26", "cross-a",
            "并发验收跨源企业", "并发验收跨源工程师", "深圳",
            "Python SQL", "https://multi.test/jobs/cross-source",
            "2026-07-25T10:10:00+08:00")
        status, _ = _upload(_signed(
            sync_client, CLIENT_A, SECRET_A,
            {"td_spring26": {
                "status": "COMPLETE_SUCCESS", "jobs": [cross_a]}},
            "cross-source-a"))
        upload_request_count += 1
        assert status == 200
        _run_cron(env)
        cross_b = _job(
            "cross-source-b", "td4", "cross-b",
            "并发验收跨源企业", "并发验收跨源工程师", "深圳",
            "Python、SQL", "https://multi.test/jobs/cross-source",
            "2026-07-25T10:20:00+08:00")
        status, _ = _upload(_signed(
            sync_client, CLIENT_B, SECRET_B,
            {"td4": {"status": "COMPLETE_SUCCESS", "jobs": [cross_b]}},
            "cross-source-b"))
        upload_request_count += 1
        assert status == 200
        _run_cron(env)

        # Scenario 4: similar but unconfirmed records stay separate.
        possible_a = _job(
            "possible-a", "wps_foreign_june", "possible-a",
            "并发验收相似企业", "并发验收产品专员", "广州",
            "负责产品数据", "https://multi.test/jobs/possible-a",
            "2026-07-25T10:30:00+08:00")
        possible_b = _job(
            "possible-b", "wps_foreign_july", "possible-b",
            "并发验收相似企业", "并发验收产品专员", "广州",
            "负责用户反馈", "https://multi.test/jobs/possible-b",
            "2026-07-25T10:40:00+08:00")
        for client_id, secret, source_id, job, idem in (
            (CLIENT_A, SECRET_A, "wps_foreign_june", possible_a, "possible-a"),
            (CLIENT_B, SECRET_B, "wps_foreign_july", possible_b, "possible-b"),
        ):
            status, _ = _upload(_signed(
                sync_client, client_id, secret,
                {source_id: {
                    "status": "COMPLETE_SUCCESS", "jobs": [job]}}, idem))
            upload_request_count += 1
            assert status == 200
            _run_cron(env)

        # Scenario 5: verified manual JD survives a later empty spreadsheet JD.
        manual = _job(
            "manual-job-a", "fs24", "manual-record",
            "并发验收人工企业", "并发验收人工核实岗位", "杭州",
            "人工核实 JD：Python 与数据建模",
            "https://multi.test/jobs/manual",
            "2026-07-25T11:00:00+08:00",
            enrichment_type="MANUAL_VERIFIED_ENRICHMENT")
        status, _ = _upload(_signed(
            sync_client, CLIENT_A, SECRET_A,
            {"fs24": {"status": "COMPLETE_SUCCESS", "jobs": [manual]}},
            "manual-verified"))
        upload_request_count += 1
        assert status == 200
        _run_cron(env)
        empty = dict(manual)
        empty.update({
            "job_id": "manual-job-b-local-id",
            "requirements": "",
            "source_updated_at": "2026-07-25T12:00:00+08:00",
        })
        empty.pop("enrichment_type", None)
        status, _ = _upload(_signed(
            sync_client, CLIENT_B, SECRET_B,
            {"fs24": {"status": "COMPLETE_SUCCESS", "jobs": [empty]}},
            "manual-empty-later"))
        upload_request_count += 1
        assert status == 200
        _run_cron(env)

        # Scenario 6: both clients concurrently submit the same full snapshot.
        concurrent_job = _job(
            "concurrent-full", "fs27_early", "concurrent-full",
            "并发验收快照企业", "并发验收完整快照岗位", "成都",
            "完整快照", "https://multi.test/jobs/concurrent-full",
            "2026-07-25T12:10:00+08:00")
        concurrent_spec = {"fs27_early": {
            "status": "COMPLETE_SUCCESS", "jobs": [concurrent_job]}}
        payload_a = _signed(
            sync_client, CLIENT_A, SECRET_A, concurrent_spec,
            "concurrent-full-a", sync_mode="FULL_SNAPSHOT")
        payload_b = _signed(
            sync_client, CLIENT_B, SECRET_B, concurrent_spec,
            "concurrent-full-b", sync_mode="FULL_SNAPSHOT")
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(_upload, (payload_a, payload_b)))
        upload_request_count += 2
        assert all(status == 200 for status, _ in results), results
        staged_count = sum(
            response.get("status") == "STAGED" for _, response in results)
        assert staged_count == 1, results
        duplicate_responses += 1
        _run_cron(env)

        # Scenarios 7 and 9: one invalid transaction rolls back while another
        # adds an incomplete job that must be immediately visible.
        incomplete = _job(
            "incomplete-visible", "wps_summary", "incomplete-visible",
            "并发验收信息不完整企业", "并发验收信息不完整岗位",
            "", "", "", "2026-07-25T12:20:00+08:00")
        status, _ = _upload(_signed(
            sync_client, CLIENT_A, SECRET_A,
            {"wps_summary": {
                "status": "COMPLETE_SUCCESS", "jobs": [incomplete]}},
            "successful-incomplete"))
        upload_request_count += 1
        assert status == 200
        valid_before_failure = _job(
            "must-rollback", "xiaolin", "must-rollback",
            "并发验收失败企业", "并发验收应回滚岗位", "武汉",
            "should rollback", "https://multi.test/jobs/rollback",
            "2026-07-25T12:30:00+08:00")
        invalid = _job(
            "invalid-row", "xiaolin", "invalid-row",
            "并发验收失败企业", "临时", "武汉", "bad")
        invalid["position"] = ["not", "a", "string"]
        status, _ = _upload(_signed(
            sync_client, CLIENT_B, SECRET_B,
            {"xiaolin": {
                "status": "COMPLETE_SUCCESS",
                "jobs": [valid_before_failure, invalid]}},
            "failed-atomic-batch"))
        upload_request_count += 1
        assert status == 200
        _run_cron(env, expect_success=False)
        _run_cron(env, expect_success=True)

        # Scenario 8 and 10: ordinary user sees current data immediately,
        # without restarting the running server.
        same_item, _ = _find_job(cookie, "same-source-a")
        cross_item, cross_payload = _find_job(cookie, "cross-source-a")
        possible_a_item, _ = _find_job(cookie, "possible-a")
        possible_b_item, _ = _find_job(cookie, "possible-b")
        incomplete_item, _ = _find_job(cookie, "incomplete-visible")
        manual_item, _ = _find_job(cookie, "manual-job-a")
        assert all((
            same_item, cross_item, possible_a_item, possible_b_item,
            incomplete_item, manual_item))
        assert incomplete_item["information_status"] == "partially_public"
        assert manual_item["requirements"] == "人工核实 JD：Python 与数据建模"
        assert len([
            row for row in cross_payload["items"]
            if row.get("job_id") in ("cross-source-a", "cross-source-b")
        ]) == 1
        detail_status, detail, _ = _request(
            "GET", "/api/v2/jobs/cross-source-a", cookie=cookie)
        assert detail_status == 200 and detail["job"]["job_id"] == "cross-source-a"

        # Hybrid is reversible. Immediate visibility above was verified before
        # either restart; these restarts only exercise the environment-backed
        # feature flag fallback.
        _stop_server(server)
        server = _start_server(env, hybrid_enabled=False)
        hybrid_off_item, hybrid_off_payload = _find_job(
            cookie, "incomplete-visible")
        assert hybrid_off_item is not None
        _stop_server(server)
        server = _start_server(env, hybrid_enabled=True)
        hybrid_on_item, hybrid_on_payload = _find_job(
            cookie, "incomplete-visible")
        assert hybrid_on_item is not None

        c = store.conn()
        same_records = int(c.execute(
            """SELECT COUNT(*) FROM job_source_records
                WHERE source_id='td1'
                  AND source_record_key='source_record_key:same-source-record'"""
        ).fetchone()[0])
        same_revision = int(c.execute(
            """SELECT revision_number FROM job_source_records
                WHERE source_id='td1'
                  AND source_record_key='source_record_key:same-source-record'"""
        ).fetchone()[0])
        same_requirements = c.execute(
            "SELECT requirements FROM jobs WHERE job_id='same-source-a'"
        ).fetchone()["requirements"]
        cross_records = int(c.execute(
            """SELECT COUNT(*) FROM job_source_records
                WHERE job_id='cross-source-a'
                  AND source_id IN ('td_spring26','td4')"""
        ).fetchone()[0])
        cross_b_job = int(c.execute(
            "SELECT COUNT(*) FROM jobs WHERE job_id='cross-source-b'"
        ).fetchone()[0])
        possible_rows = int(c.execute(
            """SELECT COUNT(*) FROM jobs
                WHERE job_id IN ('possible-a','possible-b')"""
        ).fetchone()[0])
        possible_review = int(c.execute(
            """SELECT COUNT(*) FROM sync_job_match_audit
                WHERE incoming_job_id='possible-b'
                  AND match_type='POSSIBLE_MATCH'"""
        ).fetchone()[0])
        failed_job = int(c.execute(
            "SELECT COUNT(*) FROM jobs WHERE job_id='must-rollback'"
        ).fetchone()[0])
        failed_batch = int(c.execute(
            """SELECT COUNT(*) FROM source_import_batches
                WHERE import_batch_id LIKE '%:xiaolin'"""
        ).fetchone()[0])
        manual_db = c.execute(
            "SELECT requirements FROM jobs WHERE job_id='manual-job-a'"
        ).fetchone()["requirements"]
        override_count = int(c.execute(
            """SELECT COUNT(*) FROM field_overrides
                WHERE target_id='manual-job-a'
                  AND field_name='requirements'
                  AND source_type='VERIFIED_MANUAL'"""
        ).fetchone()[0])
        clients = [
            dict(row) for row in c.execute(
                "SELECT * FROM sync_clients ORDER BY client_id").fetchall()]
        after_application = dict(c.execute(
            """SELECT * FROM applications
                WHERE user_id=? AND job_id=?""",
            (registered["user_id"], seed["job_id"]),
        ).fetchone())
        after_history = [
            dict(row) for row in c.execute(
                "SELECT * FROM job_diff_log WHERE job_id=? ORDER BY id",
                (seed["job_id"],),
            ).fetchall()]
        after_job_ids = {
            row["job_id"] for row in c.execute(
                "SELECT job_id FROM jobs").fetchall()}
        backend = store.db.database_backend(store.DB_PATH)
        if backend == "sqlite":
            concurrency_mode = c.execute("PRAGMA journal_mode").fetchone()[0]
        else:
            concurrency_mode = c.execute(
                "SELECT current_setting('transaction_isolation')"
            ).fetchone()[0]
        c.close()
        assert same_records == 1 and same_revision == 2
        assert same_requirements == "更新后的内容"
        assert cross_records == 2 and cross_b_job == 0
        assert possible_rows == 2 and possible_review == 1
        assert failed_job == 0 and failed_batch == 0
        assert manual_db == "人工核实 JD：Python 与数据建模"
        assert override_count >= 1
        assert len(clients) == 2
        assert all(client["secret_hash"] not in (
            SECRET_A, SECRET_B) for client in clients)
        assert before_application == after_application
        assert before_history == after_history
        assert original_job_ids.issubset(after_job_ids)
        assert (
            concurrency_mode.lower() == "wal"
            if backend == "sqlite"
            else concurrency_mode.lower() in ("read committed", "repeatable read")
        )

        # Task lease and management API: another operator cannot take an
        # actively claimed task, and superadmins can filter by operator.
        c = store.conn()
        c.execute(
            "UPDATE users SET role='superadmin' WHERE user_id=?",
            (registered["user_id"],))
        c.commit()
        c.close()
        status, claim_payload, _ = _request(
            "POST", "/api/v2/admin/data-tasks/claim", {
                "taskTypes": ["JOB_DEDUPLICATION"],
                "leaseSeconds": 900,
            }, cookie=cookie, csrf=registered["csrf_token"])
        assert status == 200
        claimed = claim_payload["task"]
        assert claimed and claimed["target_id"] == "possible-b"
        claimed_by_b = store.claim_data_enrichment_task(
            "Operator B", task_types=["JOB_DEDUPLICATION"])
        assert claimed_by_b is None
        status, tasks_payload, _ = _request(
            "GET", "/api/v2/admin/data-tasks?"
            + urllib.parse.urlencode({"operator": registered["user_id"]}),
            cookie=cookie)
        assert status == 200
        assert any(
            task["task_id"] == claimed["task_id"]
            for task in tasks_payload["items"])
        status, complete_payload, _ = _request(
            "POST",
            f"/api/v2/admin/data-tasks/{claimed['task_id']}/complete",
            {"status": "COMPLETED"},
            cookie=cookie, csrf=registered["csrf_token"])
        assert status == 200 and complete_payload["ok"] is True

        assert store.ensure_sync_client(
            "CLIENT_SHARED_SECRET", "Shared", "Operator Shared",
            store.sync_client_secret_hash(SECRET_A),
            allow_shared_secret=False) is None

        # Per-client revocation is independent.
        assert store.revoke_sync_client(CLIENT_B)
        revoked = _signed(
            sync_client, CLIENT_B, SECRET_B,
            {"td1": {"status": "COMPLETE_SUCCESS", "jobs": [same]}},
            "revoked-client-attempt")
        status, revoked_response = _upload(revoked)
        upload_request_count += 1
        assert status == 403
        assert revoked_response["error"] == "client_not_active"

        visible_after = _visible_count(store)
        metrics = _receipt_metrics(store)
        report = {
            "result": "PASS",
            "upload_request_count": upload_request_count,
            "committed_batch_count": metrics["committed_batch_count"],
            "duplicate_batch_count": duplicate_responses,
            "inserted_source_record_count":
                metrics["inserted_source_record_count"],
            "updated_source_record_count":
                metrics["updated_source_record_count"],
            "skipped_source_record_count":
                metrics["skipped_source_record_count"],
            "canonical_job_created_count":
                metrics["canonical_job_created_count"],
            "canonical_job_linked_count":
                metrics["canonical_job_linked_count"],
            "possible_match_count": metrics["possible_match_count"],
            "conflict_count": metrics["conflict_count"],
            "visible_job_count_before": visible_before,
            "visible_job_count_after": visible_after,
            "assertions": {
                "sameSourceRecordUnique": True,
                "sourceRevisionPreserved": True,
                "crossSourceCanonicalLinked": True,
                "possibleMatchSeparate": True,
                "manualVerifiedFieldProtected": True,
                "concurrentSnapshotSingleCommit": True,
                "failedTransactionRolledBack": True,
                "ordinaryUserImmediateVisibility": True,
                "hybridReadReversible": (
                    hybrid_off_payload["total"] == hybrid_on_payload["total"]),
                "existingRelationshipsPreserved": True,
                "clientSecretsIndependentlyRevocable": True,
                "sharedClientSecretRejected": True,
                "operatorTaskApiAudited": True,
                "databaseConcurrencyProtection": {
                    "backend": backend,
                    "mode": concurrency_mode,
                },
            },
        }
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        print(json.dumps({
            "result": "FAIL",
            "error": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc(),
        }, ensure_ascii=False, indent=2))
        return 1
    finally:
        _stop_server(server)
        if os.environ.get("KEEP_E2E_DATA") != "1":
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
