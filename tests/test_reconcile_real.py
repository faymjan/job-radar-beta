# -*- coding: utf-8 -*-
"""job-radar-beta v4.2 · 真实快照首次并入 reconcile 回归(验收 #一.5)。

必须使用当前完整的 reports/nondemo_snapshot_evidence.json 做真实回归(不用 baseline 复制品)。
序列:
  ① 导入 baseline 13,732 → 上传真实快照 → reconcile 建立 live baseline:
     push_new=0 / push_changed=0; 不 deactivate 基线轨迹(修 1226 inactive); 分类审计。
  ② 再传完全相同真实快照 → new=0 / changed=0 / gone=0; occurrence 不翻倍。
  ③ 第三次传相同快照 → 仍全部为 0。
  ④ 加入 1 条人为已知岗位 → new=1 真实新增, push 开启(push_new>=1)。

运行: python tests/test_reconcile_real.py
退出码非 0 = 验收未通过。
"""
import os, sys, json, shutil, subprocess, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
APP = os.path.join(ROOT, "app")
SNAPSHOT = os.path.join(ROOT, "reports", "nondemo_snapshot_evidence.json")

fails = []
def check(cond, msg):
    if cond: print(f"[OK] {msg}")
    else:
        print(f"[FAIL] {msg}")
        fails.append(msg)


def run(*a, env, cwd=APP):
    return subprocess.run([sys.executable, "job_radar.py", *a], cwd=cwd, env=env,
                          capture_output=True, text=True)


def active_occ(data_dir, sid=None):
    import sqlite3
    db = sqlite3.connect(os.path.join(data_dir, "job-radar-beta.sqlite3"))
    if sid:
        n = db.execute("SELECT COUNT(*) FROM job_source_occurrences WHERE source_id=? AND active=1", (sid,)).fetchone()[0]
    else:
        n = db.execute("SELECT COUNT(*) FROM job_source_occurrences WHERE active=1").fetchone()[0]
    db.close()
    return n


def total_occ(data_dir, sid=None):
    import sqlite3
    db = sqlite3.connect(os.path.join(data_dir, "job-radar-beta.sqlite3"))
    if sid:
        n = db.execute(
            "SELECT COUNT(*) FROM job_source_occurrences WHERE source_id=?",
            (sid,)).fetchone()[0]
    else:
        n = db.execute("SELECT COUNT(*) FROM job_source_occurrences").fetchone()[0]
    db.close()
    return n


def total_jobs(data_dir):
    import sqlite3
    db = sqlite3.connect(os.path.join(data_dir, "job-radar-beta.sqlite3"))
    n = db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    db.close()
    return n


def main():
    if not os.path.isfile(SNAPSHOT):
        print(f"[FAIL] 缺少真实快照: {SNAPSHOT}"); return 1
    tmp = tempfile.mkdtemp(prefix="jrb_reconcile_")
    data_dir = os.path.join(tmp, "data"); os.makedirs(data_dir, exist_ok=True)
    env = dict(os.environ)
    env.update({"DATABASE_BACKEND": "sqlite", "DATABASE_URL": "",
                "SESSION_SECRET": "x"*24, "SIGN_SECRET": "y"*24, "CSRF_SECRET": "z"*24,
                "SYNC_SECRET": "s"*24, "JOBRADAR_DATA_DIR": data_dir, "SECURE_COOKIE": "0",
                "PYTHONPATH": APP, "JOBRADAR_RECONCILE_MODE": "1"})   # 开启 reconcile
    # 本进程也要设置(供 import tasks/store/config 时 DB_PATH 指向 tmp)
    os.environ.update({"DATABASE_BACKEND": "sqlite", "DATABASE_URL": "",
                       "SESSION_SECRET": "x"*24, "SIGN_SECRET": "y"*24, "CSRF_SECRET": "z"*24,
                       "SYNC_SECRET": "s"*24, "JOBRADAR_DATA_DIR": data_dir,
                       "JOBRADAR_RECONCILE_MODE": "1"})
    sys.path.insert(0, APP)
    import tasks  # 在 env 设置后导入, 使 config.DB_PATH 指向 tmp
    try:
        # 0) 导入真实基线 13,732
        run("initdb", env=env)
        rb = run("import-baseline", env=env)
        import re
        m = re.search(r"new=(\d+)", rb.stdout); base_new = int(m.group(1)) if m else 0
        check(base_new > 1000, f"基线导入真实岗位 {base_new} 条(应 >1000)")
        occ_before = {s: active_occ(data_dir, s) for s in ("td1","td4","fs24","xiaolin")}
        jobs_before = total_jobs(data_dir)
        print(f"  基线: jobs={jobs_before} active_occ={occ_before}")

        # 复制真实快照到 tmp(供 process_client_snapshot 读取)
        snap1 = os.path.join(tmp, "snap1.json"); shutil.copyfile(SNAPSHOT, snap1)

        # ① 首次真实快照 → reconcile
        new1, chg1, seen1, ev1, pn1, pc1, report1 = tasks.process_client_snapshot(snap1)
        check(ev1 == "live_baseline_established", f"① 事件=live_baseline_established(实际 {ev1})")
        check(pn1 == 0, f"① push_new=0(不通知, 实际 {pn1})")
        check(pc1 == 0, f"① push_changed=0(不通知, 实际 {pc1})")
        check(new1 > 0, f"① 真实新增 actual_new={new1}(对齐审计, 但不推送)")
        # 不 deactivate 基线轨迹: 首次对齐后各来源 active 计数不下降(修 1226 inactive)
        occ_after1 = {s: active_occ(data_dir, s) for s in ("td1","td4","fs24","xiaolin")}
        no_deact = all(occ_after1[s] >= occ_before[s] for s in occ_before)
        check(no_deact, f"① 首次对齐不 deactivate 基线轨迹(前={occ_before} 后={occ_after1}; 修 1226 inactive)")
        # 分类审计
        if report1 and "classification" in report1:
            cls = report1["classification"]
            print(f"  ① 分类: { {k: v['count'] for k, v in cls.items()} }")
            check(sum(v["count"] for v in cls.values()) == new1,
                  f"① 分类总数 == actual_new({new1})")
            check(all(v["count"] >= 0 and v.get("samples") is not None for v in cls.values()),
                  "① 分类含样本证据")
        else:
            check(False, "① 缺少分类审计报告")
        # 审计日志写了 live_baseline_established
        import sqlite3
        db = sqlite3.connect(os.path.join(data_dir, "job-radar-beta.sqlite3"))
        aud = db.execute("SELECT COUNT(*) FROM audit_logs WHERE action='live_baseline_established'").fetchone()[0]
        db.close()
        check(aud >= 1, f"① 首次基线动作写审计(live_baseline_established, {aud} 条)")

        # ② 第二次完全相同真实快照 → new=0/changed=0/gone=0, occurrence 不翻倍
        occ_before2 = {s: active_occ(data_dir, s) for s in ("td1","td4","fs24","xiaolin")}
        new2, chg2, seen2, ev2, pn2, pc2, _ = tasks.process_client_snapshot(snap1)
        check(new2 == 0, f"② 相同快照 new=0(实际 {new2})")
        check(chg2 == 0, f"② 相同快照 changed=0(实际 {chg2})")
        occ_after2 = {s: active_occ(data_dir, s) for s in ("td1","td4","fs24","xiaolin")}
        no_dbl = all(occ_after2[s] == occ_before2[s] for s in occ_before2)
        check(no_dbl, f"② occurrence 不翻倍(前={occ_before2} 后={occ_after2})")
        # gone=0: 第二次稳定确认期 suppress_deactivate, 无 deactivate
        # (gone 不在返回值, 用 occurrence 不下降 + 无 source_job_gone 审计间接验证)
        db = sqlite3.connect(os.path.join(data_dir, "job-radar-beta.sqlite3"))
        gone_aud = db.execute("SELECT COUNT(*) FROM audit_logs WHERE action='source_job_gone'").fetchone()[0]
        db.close()
        check(gone_aud == 0, f"② 稳定确认期无 source_job_gone 审计(gone=0, 实际审计 {gone_aud} 条)")

        # ③ 第三次完全相同真实快照仍保持业务幂等
        occ_before3 = {
            s: total_occ(data_dir, s)
            for s in ("td1", "td4", "fs24", "xiaolin")}
        new3_same, chg3_same, _, _, _, _, _ = tasks.process_client_snapshot(snap1)
        occ_after3 = {
            s: total_occ(data_dir, s)
            for s in ("td1", "td4", "fs24", "xiaolin")}
        check(new3_same == 0, f"③ 第三次相同快照 new=0(实际 {new3_same})")
        check(chg3_same == 0, f"③ 第三次相同快照 changed=0(实际 {chg3_same})")
        check(occ_after3 == occ_before3,
              f"③ 第三次 occurrence 增量=0(前={occ_before3} 后={occ_after3})")

        # ④ 加入 1 条人为已知岗位 → 真实新增, push 开启
        with open(snap1, "r", encoding="utf-8") as f:
            snap_data = json.load(f)
        # 在 td1 加 1 条全新岗位(唯一 company+position → 新 job_id)
        import hashlib
        from canonical import canonical_job_key
        new_company = "唯一回归测试公司XYZ"
        new_position = "AI产品验证岗"
        new_jid = canonical_job_key(company=new_company, position=new_position,
                                    location="北京", jiebie_years=[2027], batch="秋招",
                                    apply_url="https://regression-test.example.com/apply")
        snap3 = dict(snap_data)
        snap3["sources"] = {s: dict(v) for s, v in snap_data["sources"].items()}
        snap3["sources"]["td1"] = dict(snap3["sources"]["td1"])
        snap3["sources"]["td1"]["jobs"] = list(snap3["sources"]["td1"]["jobs"]) + [{
            "job_id": new_jid, "company": new_company, "position": new_position,
            "location": "北京", "industry": "", "batch": "秋招", "jiebie_years": [2027],
            "requirements": "", "apply_url": "https://regression-test.example.com/apply",
            "deadline_at": "", "sources": ["td1"], "source_job_key": f"td1:{new_jid}",
        }]
        snap3_path = os.path.join(tmp, "snap3.json")
        with open(snap3_path, "w", encoding="utf-8") as f:
            json.dump(snap3, f, ensure_ascii=False)
        new3, chg3, seen3, ev3, pn3, pc3, _ = tasks.process_client_snapshot(snap3_path)
        check(new3 >= 1, f"④ 人为加入已知岗位 new>=1(实际 {new3})")
        check(pn3 >= 1, f"④ push 已开启 push_new>=1(实际 {pn3})")
        # 验证该已知岗位确实入库
        db = sqlite3.connect(os.path.join(data_dir, "job-radar-beta.sqlite3"))
        in_db = db.execute("SELECT COUNT(*) FROM jobs WHERE job_id=?", (new_jid,)).fetchone()[0]
        db.close()
        check(in_db == 1, f"④ 已知岗位 {new_jid[:20]}.. 已入库")

        print()
        if fails:
            print(f"== 验收存在 {len(fails)} 项未通过 ==")
            for f in fails: print("  - " + f)
            return 1
        print("== 真实快照 reconcile 回归全部通过 ==")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
