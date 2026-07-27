#!/usr/bin/env python3
"""Focused reconcile identity, occurrence and transaction acceptance tests."""

from __future__ import annotations

import concurrent.futures
import json
import os
import shutil
import subprocess
import sys
import tempfile


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
TMP = tempfile.mkdtemp(prefix="jrb_reconcile_identity_")
DATA = os.path.join(TMP, "data")
os.makedirs(DATA, exist_ok=True)
os.environ.update({
    "DATABASE_BACKEND": "sqlite",
    "DATABASE_URL": "",
    "SESSION_SECRET": "reconcile-identity-session-secret",
    "SIGN_SECRET": "reconcile-identity-sign-secret",
    "CSRF_SECRET": "reconcile-identity-csrf-secret",
    "SYNC_SECRET": "reconcile-identity-sync-secret",
    "JOBRADAR_DATA_DIR": DATA,
    "JOBRADAR_RECONCILE_MODE": "1",
    "SECURE_COOKIE": "0",
    "PYTHONPATH": APP,
})
sys.path.insert(0, APP)

import store
import tasks


passed = []


def check(condition, message):
    if not condition:
        raise AssertionError(message)
    passed.append(message)
    print("[OK] " + message)


def job(job_id, source_key, company, position, location="上海",
        requirements="", apply_url="", batch="", updated="2026-07-26T08:00:00+08:00",
        **extra):
    return {
        "job_id": job_id,
        "job_key": job_id,
        "source_record_key": source_key,
        "company": company,
        "position": position,
        "location": location,
        "industry": "",
        "batch": batch,
        "jiebie_years": [2027, 2026],
        "requirements": requirements,
        "apply_url": apply_url,
        "deadline_at": "",
        "deadline_raw": "",
        "sources": [],
        "source_updated_at": updated,
        **extra,
    }


def snapshot(path, client_id, batch_id, generated_at, sources):
    payload = {
        "client_id": client_id,
        "operator_name": client_id,
        "batch_id": batch_id,
        "generated_at": generated_at,
        "sync_mode": "INCREMENTAL",
        "sources": {
            source_id: {"status": "complete_success", "jobs": rows}
            for source_id, rows in sources.items()
        },
    }
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False)
    return path


def counts():
    connection = store.conn()
    try:
        return {
            "jobs": int(connection.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]),
            "identities": int(connection.execute(
                "SELECT COUNT(*) FROM source_record_current_identities").fetchone()[0]),
            "occurrences": int(connection.execute(
                "SELECT COUNT(*) FROM job_source_occurrences").fetchone()[0]),
            "active_occurrences": int(connection.execute(
                "SELECT COUNT(*) FROM job_source_occurrences WHERE active=1").fetchone()[0]),
        }
    finally:
        connection.close()


def main():
    try:
        store.init_db()
        canonical_a = job(
            "reconcile-canonical-a", "record-a", "测试公司Ａ", "数据 工程师",
            requirements="构建数据平台",
            apply_url="http://www.example.test/jobs/42?utm_source=first",
            batch="2027 校园招聘")
        same_cross_source = job(
            "reconcile-cross-source", "record-cross", "测试公司A", "数据　工程师",
            requirements="构建数据平台",
            apply_url="https://example.test/jobs/42",
            batch="2027校园招聘")
        possible_a = job(
            "reconcile-possible-a", "possible-a", "相似岗位公司", "产品经理",
            requirements="负责企业产品", batch="春招")
        possible_b = job(
            "reconcile-possible-b", "possible-b", "相似岗位公司", "产品经理",
            requirements="负责消费产品", batch="秋招")
        incomplete = job(
            "reconcile-incomplete", "incomplete", "信息不完整公司", "运营助理",
            location="", requirements="", apply_url="", batch="")
        store.upsert_job(possible_a, source_records={"td4": possible_a})
        first_path = snapshot(
            os.path.join(TMP, "first.json"), "CLIENT_A", "batch-first",
            "2026-07-26T08:00:00+08:00", {
                "td1": [canonical_a, incomplete],
                "fs24": [same_cross_source, possible_b],
            })
        first = tasks.process_client_snapshot(first_path)
        first_counts = counts()
        check(first[0] >= 3, "first snapshot creates expected business jobs")
        check(first_counts["identities"] == 4,
              "every source record has one stable current identity")
        check(first_counts["jobs"] == 4,
              "confirmed cross-source duplicate has one canonical job")
        check(first_counts["active_occurrences"] == 4,
              "confirmed duplicate has one public occurrence per source/canonical key")

        connection = store.conn()
        possible_matches = int(connection.execute(
            """SELECT COUNT(*) FROM sync_job_match_audit
                 WHERE match_type='POSSIBLE_MATCH'""").fetchone()[0])
        connection.close()
        check(possible_matches == 1, "POSSIBLE_MATCH remains in review")
        check(store.get_job("reconcile-possible-a") is not None
              and store.get_job("reconcile-possible-b") is not None,
              "POSSIBLE_MATCH jobs remain separate")
        check(store.get_job("reconcile-incomplete") is not None,
              "incomplete job remains stored and visible to legacy read")

        # Equivalent Unicode, whitespace, URL and JSON set order from CLIENT_B.
        equivalent_a = dict(
            canonical_a, company="测试公司A", position="数据　工程师",
            jiebie_years=[2026, 2027],
            apply_url="https://example.test/jobs/42")
        second_path = snapshot(
            os.path.join(TMP, "second.json"), "CLIENT_B", "batch-second",
            "2026-07-26T09:00:00+08:00", {
                "td1": [equivalent_a, incomplete],
                "fs24": [same_cross_source, possible_b],
            })
        version_before = store.get_job("reconcile-canonical-a")["job_version"]
        second = tasks.process_client_snapshot(second_path)
        second_counts = counts()
        check(second[0] == 0, "second equivalent snapshot creates no job")
        check(second[1] == 0, "second equivalent snapshot creates no business change")
        check(second_counts == first_counts, "second snapshot creates no occurrence or identity")
        check(store.get_job("reconcile-canonical-a")["job_version"] == version_before,
              "technical last-seen refresh creates no business version")

        third_path = snapshot(
            os.path.join(TMP, "third.json"), "CLIENT_A", "batch-third",
            "2026-07-26T10:00:00+08:00", {
                "td1": [equivalent_a, incomplete],
                "fs24": [same_cross_source, possible_b],
            })
        third = tasks.process_client_snapshot(third_path)
        check(third[0] == 0 and third[1] == 0,
              "third equivalent snapshot remains business-idempotent")
        check(counts() == first_counts, "third snapshot occurrence delta is zero")

        hash_left = store.source_record_content_hash({
            "company": None, "requirements": "", "jiebie_years": [2027, 2026],
            "source_metadata": {"b": 2, "a": 1}})
        hash_right = store.source_record_content_hash({
            "company": "", "requirements": None, "jiebie_years": [2026, 2027],
            "source_metadata": {"a": 1, "b": 2}})
        check(hash_left == hash_right, "NULL, blank, JSON keys and set order normalize equally")
        check(store.canonical_high_confidence_keys(canonical_a)
              == store.canonical_high_confidence_keys(equivalent_a),
              "company/title Unicode, whitespace and apply URL normalize equally")

        code = (
            "import json,sys;sys.path.insert(0,sys.argv[1]);import store;"
            "print(store.source_record_content_hash(json.loads(sys.argv[2])))")
        payload = json.dumps({"company": "跨进程公司", "tags": ["B", "A"]},
                             ensure_ascii=False)
        process_hashes = [subprocess.check_output(
            [sys.executable, "-c", code, APP, payload],
            env=dict(os.environ), text=True).strip() for _ in range(2)]
        check(process_hashes[0] == process_hashes[1],
              "fingerprint is stable across independent Python processes")

        # A real business update changes one current job, not its identity.
        changed_a = dict(
            equivalent_a, requirements="构建数据平台并负责实时计算",
            source_updated_at="2026-07-26T11:00:00+08:00")
        changed_path = snapshot(
            os.path.join(TMP, "changed.json"), "CLIENT_B", "batch-changed",
            "2026-07-26T11:00:00+08:00", {"td1": [changed_a]})
        changed = tasks.process_client_snapshot(changed_path)
        check(changed[0] == 0 and changed[1] == 1,
              "real source business change updates exactly one canonical job")
        check(counts()["identities"] == first_counts["identities"],
              "business update reuses the source identity")

        # Similar rows from one source are separate business opportunities.
        # A cross-source grouping signal must not bridge them into one job.
        sibling_a = job(
            "reconcile-sibling-a", "sibling-a", "同源相似岗位公司", "产品运营专员",
            requirements="负责产品运营", apply_url="https://example.test/sibling-a",
            batch="秋季招聘")
        sibling_b = job(
            "reconcile-sibling-b", "sibling-b", "同源相似岗位公司", "产品运营专员",
            requirements="负责产品运营及用户反馈",
            apply_url="https://example.test/sibling-b", batch="秋季招聘")
        siblings_path = snapshot(
            os.path.join(TMP, "siblings.json"), "CLIENT_A", "batch-siblings",
            "2026-07-26T11:30:00+08:00", {"td4": [sibling_a, sibling_b]})
        sibling_before = counts()
        sibling_first = tasks.process_client_snapshot(siblings_path)
        sibling_after = counts()
        check(sibling_first[0] == 2
              and store.get_job("reconcile-sibling-a") is not None
              and store.get_job("reconcile-sibling-b") is not None,
              "same-source similar jobs remain separate")
        check(sibling_after["occurrences"] == sibling_before["occurrences"] + 2,
              "same-source similar jobs keep separate occurrences")
        sibling_second = tasks.process_client_snapshot(siblings_path)
        check(sibling_second[0] == 0 and sibling_second[1] == 0
              and counts() == sibling_after,
              "same-source sibling identities remain idempotent")

        # Explicit reopening creates a new stable occurrence; repeating it does not.
        connection = store.conn()
        connection.execute(
            """UPDATE job_source_occurrences SET active=0
                 WHERE source_id='td1' AND job_id='reconcile-incomplete'""")
        connection.commit()
        connection.close()
        reopen = dict(
            incomplete, reopening_id="2026-autumn-reopen",
            source_updated_at="2026-07-26T12:00:00+08:00")
        reopen_path = snapshot(
            os.path.join(TMP, "reopen.json"), "CLIENT_A", "batch-reopen",
            "2026-07-26T12:00:00+08:00", {"td1": [reopen]})
        occurrences_before_reopen = counts()["occurrences"]
        tasks.process_client_snapshot(reopen_path)
        occurrences_after_reopen = counts()["occurrences"]
        check(occurrences_after_reopen == occurrences_before_reopen + 1,
              "explicit source reopening creates a new occurrence")
        tasks.process_client_snapshot(reopen_path)
        check(counts()["occurrences"] == occurrences_after_reopen,
              "repeated reopening fact reuses its occurrence")

        # Manual verified content survives an empty lower-priority upload.
        manual = job(
            "reconcile-manual", "manual", "人工核实公司", "算法工程师",
            requirements="人工核实岗位职责",
            enrichment_type="MANUAL_VERIFIED_ENRICHMENT")
        store.upsert_job(manual, source_records={"td1": manual})
        low = dict(manual, requirements="", enrichment_type="SINGLE_SPREADSHEET")
        store.upsert_job(low, source_records={"td1": low})
        check(store.get_job("reconcile-manual")["requirements"] == "人工核实岗位职责",
              "VERIFIED_MANUAL is not overwritten by empty spreadsheet data")

        # A forced error after one identity write rolls back the complete batch.
        before_failure = counts()
        failure_path = snapshot(
            os.path.join(TMP, "failure.json"), "CLIENT_A", "batch-failure",
            "2026-07-26T13:00:00+08:00", {"td4": [
                job("failure-one", "failure-one", "回滚公司", "回滚岗位一"),
                job("failure-two", "failure-two", "回滚公司", "回滚岗位二"),
            ]})
        original_identity_upsert = store.upsert_source_record_identity
        calls = {"count": 0}

        def fail_second(*args, **kwargs):
            calls["count"] += 1
            if calls["count"] == 2:
                raise RuntimeError("forced reconcile rollback")
            return original_identity_upsert(*args, **kwargs)

        store.upsert_source_record_identity = fail_second
        try:
            try:
                tasks.process_client_snapshot(failure_path)
                raise AssertionError("forced failure was not raised")
            except RuntimeError as exc:
                check(str(exc) == "forced reconcile rollback",
                      "forced reconcile failure is observable")
        finally:
            store.upsert_source_record_identity = original_identity_upsert
        check(counts() == before_failure, "failed reconcile leaves no half-batch data")

        # Two clients reconcile one source concurrently; SQLite serializes writes.
        concurrent_row = job(
            "reconcile-concurrent", "concurrent-record", "并发公司", "并发工程师")
        paths = [snapshot(
            os.path.join(TMP, f"concurrent-{client}.json"), client,
            f"batch-{client}", "2026-07-26T14:00:00+08:00",
            {"td4": [concurrent_row]}) for client in ("CLIENT_A", "CLIENT_B")]
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(tasks.process_client_snapshot, paths))
        connection = store.conn()
        concurrent_identities = int(connection.execute(
            """SELECT COUNT(*) FROM source_record_current_identities
                 WHERE source_id='td4' AND source_record_key='source_record_key:concurrent-record'"""
        ).fetchone()[0])
        concurrent_jobs = int(connection.execute(
            "SELECT COUNT(*) FROM jobs WHERE job_id='reconcile-concurrent'"
        ).fetchone()[0])
        connection.close()
        check(concurrent_identities == 1 and concurrent_jobs == 1,
              "concurrent CLIENT_A/CLIENT_B reconcile has one source identity and job")
        check(sum(result[0] for result in results) == 1,
              "concurrent reconcile reports one business insert")

        check(len(passed) >= 20, "focused suite covers at least twenty assertions")
        print(f"reconcile idempotency focused tests: ok ({len(passed)} assertions)")
        return 0
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
