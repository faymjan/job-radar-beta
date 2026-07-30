# -*- coding: utf-8 -*-
"""job-radar-beta v4.2 · sources 合并与字段变更回归(验收 #一.3 / #一.5 交付 5)。

验证:
  1) 同一岗位依次从 td1、fs24、xiaolin 出现后 sources 包含三者;
  2) 单来源 apply_url 更新能被检测(changed_fields 含 old+new);
  3) 另一失败来源不会删除已有来源(来源证据不被最后写入者覆盖);
  4) 来源字段冲突不会无审计「最后写入者覆盖」(merge 按优先级 + diff 审计);
  5) changed 不会仅因空格差异触发。
"""
import os, sys, json, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
APP = os.path.join(ROOT, "app")

fails = []
def check(cond, msg):
    if cond: print(f"[OK] {msg}")
    else:
        print(f"[FAIL] {msg}"); fails.append(msg)


def main():
    tmp = tempfile.mkdtemp(prefix="jrb_srcmerge_")
    data_dir = os.path.join(tmp, "data"); os.makedirs(data_dir, exist_ok=True)
    os.environ.update({"DATABASE_BACKEND": "sqlite", "DATABASE_URL": "",
                       "SESSION_SECRET": "x"*24, "SIGN_SECRET": "y"*24, "CSRF_SECRET": "z"*24,
                       "SYNC_SECRET": "s"*24, "JOBRADAR_DATA_DIR": data_dir,
                       "JOBRADAR_RECONCILE_MODE": "0"})
    sys.path.insert(0, APP)
    import store, sqlite3
    import subprocess
    subprocess.run([sys.executable, "job_radar.py", "initdb"], cwd=APP,
                   env={**os.environ, "PYTHONPATH": APP}, capture_output=True)
    db = sqlite3.connect(os.path.join(data_dir, "job-radar-beta.sqlite3")); db.row_factory = sqlite3.Row

    base_job = {"job_id": "j_srcmerge_1", "company": "来源合并测试公司", "position": "AI产品",
                "location": "北京", "industry": "互联网", "batch": "秋招", "jiebie_years": [2027],
                "requirements": "", "apply_url": "", "deadline_at": "", "sources": ["td1"]}

    # 0) 单元: _merge_jobs_by_priority — 同一岗位在单次快照中由 td1/fs24/xiaolin 提供不同字段
    import tasks
    source_jobs = {
        "xiaolin": [{**base_job, "sources": ["xiaolin"], "apply_url": "https://xl.example.com/a", "industry": "传统行业"}],
        "fs24":    [{**base_job, "sources": ["fs24"], "apply_url": "https://fs24.example.com/a", "industry": "快消行业"}],
        "td1":     [{**base_job, "sources": ["td1"], "apply_url": "https://td1.example.com/a", "industry": "AI行业"}],
    }
    merged = tasks._merge_jobs_by_priority(source_jobs)
    m = merged["j_srcmerge_1"]
    check(set(m["sources"]) == {"td1", "fs24", "xiaolin"}, f"0) merge sources 含三者(实际 {m['sources']})")
    check(m["apply_url"] == "https://td1.example.com/a", f"0) merge apply_url 取优先级 td1(实际 {m['apply_url']})")
    check(m["industry"] == "AI行业", f"0) merge industry 取优先级 td1(实际 {m['industry']})")

    # 1) 依次 td1 → fs24 → xiaolin upsert: sources 集合并(不被最后来源覆盖)
    store.upsert_job({**base_job, "sources": ["td1"], "apply_url": "https://td1.example.com/a"})
    store.upsert_job({**base_job, "sources": ["fs24"], "apply_url": "https://fs24.example.com/a"})
    store.upsert_job({**base_job, "sources": ["xiaolin"], "apply_url": "https://xl.example.com/a"})
    row = db.execute("SELECT sources FROM jobs WHERE job_id='j_srcmerge_1'").fetchone()
    srcs = json.loads(row["sources"])
    check(set(srcs) == {"td1", "fs24", "xiaolin"}, f"1) sources 含三者(实际 {srcs})")
    recs = db.execute("SELECT source_id FROM job_source_records WHERE job_id='j_srcmerge_1'").fetchall()
    check({r["source_id"] for r in recs} == {"td1", "fs24", "xiaolin"}, f"1) job_source_records 保留三来源(实际 {[r['source_id'] for r in recs]})")

    # 2) 单来源 apply_url 更新被检测(changed_fields old+new, 有审计)
    store.upsert_job({**base_job, "sources": ["td1"], "apply_url": "https://xl.example.com/a-v2"})
    dl = db.execute("SELECT changed_fields FROM job_diff_log WHERE job_id='j_srcmerge_1' AND change_type='changed' ORDER BY id DESC LIMIT 1").fetchone()
    cf = json.loads(dl["changed_fields"]) if dl else {}
    check("apply_url" in cf and "old" in cf["apply_url"] and "new" in cf["apply_url"],
          f"2) apply_url 更新被检测, changed_fields 含 old+new(有审计, 实际 {cf.get('apply_url')})")

    # 3) 单来源更新不删除已有来源(merge 不丢)
    before = set(json.loads(db.execute("SELECT sources FROM jobs WHERE job_id='j_srcmerge_1'").fetchone()["sources"]))
    store.upsert_job({**base_job, "sources": ["td1"], "apply_url": "https://xl.example.com/a-v2", "position": "AI产品"})
    after = set(json.loads(db.execute("SELECT sources FROM jobs WHERE job_id='j_srcmerge_1'").fetchone()["sources"]))
    check(after == before, f"3) 单来源更新不删除已有来源(前={before} 后={after})")

    # 4) 来源字段冲突: upsert 有审计(不「无审计」覆盖)—— changed_fields 记录 old+new
    store.upsert_job({**base_job, "sources": ["fs24"], "industry": "快消行业", "apply_url": "https://xl.example.com/a-v2"})
    dl4 = db.execute("SELECT changed_fields FROM job_diff_log WHERE job_id='j_srcmerge_1' AND change_type='changed' ORDER BY id DESC LIMIT 1").fetchone()
    cf4 = json.loads(dl4["changed_fields"]) if dl4 else {}
    check("industry" in cf4 and "old" in cf4["industry"] and "new" in cf4["industry"],
          f"4) 字段冲突有审计(changed_fields 含 industry old+new, 实际 {cf4.get('industry')})")

    # 5) changed 不因空格差异触发
    store.upsert_job({**base_job, "sources": ["td1", "fs24", "xiaolin"], "position": "AI 产品", "apply_url": "https://xl.example.com/a-v2", "industry": "快消行业"})
    dl5 = db.execute("SELECT changed_fields FROM job_diff_log WHERE job_id='j_srcmerge_1' AND change_type='changed' ORDER BY id DESC LIMIT 1").fetchone()
    cf5 = json.loads(dl5["changed_fields"]) if dl5 else {}
    check("position" not in cf5, f"5) 空格差不触发 changed(position 不在 diff, 实际 diff keys={list(cf5.keys())})")

    # 6) 同一 canonical job 的重复 source occurrence 采用确定性代表值。
    duplicate = {
        **base_job,
        "job_id": "j_srcmerge_duplicate",
        "company": "Adidas",
        "position": "GBS Trainee",
        "source_job_id": "wps:occ:z",
        "sources": ["wps"],
    }
    check(store.upsert_job(duplicate) == "new", "6) 首个 source occurrence 入库")
    check(store.upsert_job({
        **duplicate, "company": "adidas", "source_job_id": "wps:occ:a",
    }) == "changed", "6) 更小稳定 ID 成为 canonical 代表")
    check(store.upsert_job(duplicate) == "unchanged",
          "6) 较大 occurrence 重放不触发 changed")
    check(store.upsert_job({
        **duplicate, "company": "adidas", "source_job_id": "wps:occ:a",
    }) == "unchanged", "6) 完整重复批次保持幂等")
    duplicate_row = db.execute(
        "SELECT company,source_job_id FROM jobs WHERE job_id='j_srcmerge_duplicate'"
    ).fetchone()
    check(dict(duplicate_row) == {
        "company": "Adidas", "source_job_id": "wps:occ:a",
    }, f"6) canonical 代表稳定(实际 {dict(duplicate_row)})")

    print()
    if fails:
        print(f"== 验收存在 {len(fails)} 项未通过 ==")
        for f in fails: print("  - " + f)
        return 1
    print("== sources 合并与字段变更回归全部通过 ==")
    return 0


if __name__ == "__main__":
    sys.exit(main())
