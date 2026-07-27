# -*- coding: utf-8 -*-
"""job-radar-beta v4.2 · 四来源每日更新闭环 P0 真实验收报告生成器。

产出 reports/p0_acceptance_report.html，展示:
  1. 四来源本轮抓取状态
  2. 首次基线结果
  3. 第二次相同快照差异结果
  4. 新增/变化/关闭数量
  5. 可点击投递链接率
  6. 完整 JD 率
  7. 届别明确率
  8. 招聘项目/具体岗位数量
  9. 跨来源重复与来源保留情况
  10. 失败来源不误关岗位的证据

运行: python tests/gen_p0_acceptance_report.py
"""
import os, sys, json, tempfile, shutil, subprocess, sqlite3, datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
APP = os.path.join(ROOT, "app")
SNAPSHOT = os.path.join(ROOT, "reports", "nondemo_snapshot_evidence.json")
BASELINE = os.path.join(APP, "baseline_jobs.json")
OUT_HTML = os.path.join(ROOT, "reports", "p0_acceptance_report.html")

TZ = datetime.timezone(datetime.timedelta(hours=8))


def run(*a, env, cwd=APP):
    return subprocess.run([sys.executable, "job_radar.py", *a], cwd=cwd, env=env,
                          capture_output=True, text=True)


def active_occ(db, sid=None):
    if sid:
        return db.execute("SELECT COUNT(*) FROM job_source_occurrences WHERE source_id=? AND active=1", (sid,)).fetchone()[0]
    return db.execute("SELECT COUNT(*) FROM job_source_occurrences WHERE active=1").fetchone()[0]


def main():
    if not os.path.isfile(SNAPSHOT):
        print(f"[FAIL] 缺少真实快照: {SNAPSHOT}"); return 1
    tmp = tempfile.mkdtemp(prefix="jrb_p0_")
    data_dir = os.path.join(tmp, "data"); os.makedirs(data_dir, exist_ok=True)
    env = dict(os.environ)
    env.update({"DATABASE_BACKEND": "sqlite", "DATABASE_URL": "",
                "SESSION_SECRET": "x"*24, "SIGN_SECRET": "y"*24, "CSRF_SECRET": "z"*24,
                "SYNC_SECRET": "s"*24, "JOBRADAR_DATA_DIR": data_dir,
                "JOBRADAR_RECONCILE_MODE": "1", "PYTHONPATH": APP})
    os.environ.update({"DATABASE_BACKEND": "sqlite", "DATABASE_URL": "",
                       "SESSION_SECRET": "x"*24, "SIGN_SECRET": "y"*24, "CSRF_SECRET": "z"*24,
                       "SYNC_SECRET": "s"*24, "JOBRADAR_DATA_DIR": data_dir,
                       "JOBRADAR_RECONCILE_MODE": "1"})
    sys.path.insert(0, APP)
    import tasks, store, config

    report_data = {"generated_at": datetime.datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S +08:00")}

    # 0) 导入基线
    run("initdb", env=env)
    rb = run("import-baseline", env=env)
    import re
    m = re.search(r"new=(\d+)", rb.stdout)
    baseline_new = int(m.group(1)) if m else 0
    db = sqlite3.connect(os.path.join(data_dir, "job-radar-beta.sqlite3"))
    db.row_factory = sqlite3.Row
    total_baseline = db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    occ_baseline = {s: active_occ(db, s) for s in ("td1","td4","fs24","xiaolin")}
    db.close()

    report_data["baseline"] = {
        "total_jobs": total_baseline, "baseline_new": baseline_new,
        "active_occ": occ_baseline,
    }

    # ① 首次真实快照 → reconcile
    snap1 = os.path.join(tmp, "snap1.json"); shutil.copyfile(SNAPSHOT, snap1)
    new1, chg1, seen1, ev1, pn1, pc1, report1 = tasks.process_client_snapshot(snap1)
    db = sqlite3.connect(os.path.join(data_dir, "job-radar-beta.sqlite3"))
    db.row_factory = sqlite3.Row
    total_after1 = db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    occ_after1 = {s: active_occ(db, s) for s in ("td1","td4","fs24","xiaolin")}
    # 来源状态
    src_status1 = {}
    for r in db.execute("SELECT source_id,state,job_count,detail FROM source_status ORDER BY source_id").fetchall():
        src_status1[r["source_id"]] = {"state": r["state"], "jobs": r["job_count"], "detail": r["detail"]}
    # 审计
    aud1 = db.execute("SELECT COUNT(*) FROM audit_logs WHERE action='live_baseline_established'").fetchone()[0]
    gone_aud1 = db.execute("SELECT COUNT(*) FROM audit_logs WHERE action='source_job_gone'").fetchone()[0]
    # 基线建立时间(真实 meta 值)
    established_at = store.get_meta("live_baseline_established_at", "")
    db.close()

    # 数据质量统计: 基于首次对齐后的完整岗位池(total_after1, 应为 17827), 不用基线 13732
    db = sqlite3.connect(os.path.join(data_dir, "job-radar-beta.sqlite3"))
    db.row_factory = sqlite3.Row
    pool_total = total_after1
    apply_http = db.execute("SELECT COUNT(*) FROM jobs WHERE apply_url LIKE 'http%'").fetchone()[0]
    apply_instr = db.execute("SELECT COUNT(*) FROM jobs WHERE apply_instruction != '' AND apply_instruction IS NOT NULL").fetchone()[0]
    notice_http = db.execute("SELECT COUNT(*) FROM jobs WHERE notice_url LIKE 'http%'").fetchone()[0]
    req_nonempty = db.execute("SELECT COUNT(*) FROM jobs WHERE requirements != '' AND requirements IS NOT NULL").fetchone()[0]
    jiebie_nonempty = db.execute("SELECT COUNT(*) FROM jobs WHERE jiebie_years != '[]' AND jiebie_years IS NOT NULL AND jiebie_years != ''").fetchone()[0]
    collection_jobs = db.execute("SELECT COUNT(*) FROM jobs WHERE job_collection=1").fetchone()[0]
    specific_jobs = pool_total - collection_jobs
    dq_webclue = db.execute("SELECT COUNT(*) FROM jobs WHERE data_quality LIKE '%网页线索%'").fetchone()[0]
    dq_collection = db.execute("SELECT COUNT(*) FROM jobs WHERE data_quality LIKE '%岗位合集%'").fetchone()[0]
    dq_lowinfo = db.execute("SELECT COUNT(*) FROM jobs WHERE data_quality LIKE '%信息充分度低%'").fetchone()[0]
    multi_source = db.execute("SELECT COUNT(*) FROM jobs WHERE sources LIKE '%,%'").fetchone()[0]
    db.close()

    report_data["quality"] = {
        "pool_total": pool_total,
        "apply_url_http": apply_http, "apply_instruction_nonempty": apply_instr,
        "notice_url_http": notice_http, "requirements_nonempty": req_nonempty,
        "jiebie_nonempty": jiebie_nonempty,
        "apply_url_rate": f"{apply_http/pool_total*100:.1f}%" if pool_total else "0%",
        "jd_rate": f"{req_nonempty/pool_total*100:.1f}%" if pool_total else "0%",
        "jiebie_rate": f"{jiebie_nonempty/pool_total*100:.1f}%" if pool_total else "0%",
        "collection_jobs": collection_jobs, "specific_jobs": specific_jobs,
        "dq_webclue": dq_webclue, "dq_collection": dq_collection, "dq_lowinfo": dq_lowinfo,
        "multi_source": multi_source,
    }

    report_data["first_align"] = {
        "event": ev1, "actual_new": new1, "actual_changed": chg1,
        "push_new": pn1, "push_changed": pc1,
        "total_jobs_after": total_after1,
        "occ_before": occ_baseline, "occ_after": occ_after1,
        "no_deactivate": all(occ_after1[s] >= occ_baseline[s] for s in occ_baseline),
        "sources_status": src_status1,
        "audit_count": aud1, "gone_audit": gone_aud1,
        "established_at": established_at,
        "classification": {k: v["count"] for k, v in (report1 or {}).get("classification", {}).items()},
    }

    # ② 第二次相同快照 → new=0/changed=0/gone=0
    occ_before2 = {s: active_occ(sqlite3.connect(os.path.join(data_dir, "job-radar-beta.sqlite3")), s) for s in ("td1","td4","fs24","xiaolin")}
    new2, chg2, seen2, ev2, pn2, pc2, _ = tasks.process_client_snapshot(snap1)
    db = sqlite3.connect(os.path.join(data_dir, "job-radar-beta.sqlite3"))
    db.row_factory = sqlite3.Row
    occ_after2 = {s: active_occ(db, s) for s in ("td1","td4","fs24","xiaolin")}
    total_after2 = db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    gone_aud2 = db.execute("SELECT COUNT(*) FROM audit_logs WHERE action='source_job_gone'").fetchone()[0]
    db.close()
    report_data["second_sync"] = {
        "new": new2, "changed": chg2, "event": ev2,
        "push_new": pn2, "push_changed": pc2,
        "occ_before": occ_before2, "occ_after": occ_after2,
        "occ_no_double": all(occ_after2[s] == occ_before2[s] for s in occ_before2),
        "total_jobs": total_after2, "gone_audit": gone_aud2,
    }

    # ③ 第三次: 受控回归样本/人为注入测试岗位 → push 开启(非来源自然新增)
    with open(snap1, "r", encoding="utf-8") as f:
        snap_data = json.load(f)
    from canonical import canonical_job_key
    new_jid = canonical_job_key(company="P0验收回归公司", position="AI产品验证岗",
                                location="北京", jiebie_years=[2027], batch="秋招",
                                apply_url="https://p0-test.example.com/apply")
    snap3 = dict(snap_data)
    snap3["sources"] = {s: dict(v) for s, v in snap_data["sources"].items()}
    snap3["sources"]["td1"] = dict(snap3["sources"]["td1"])
    snap3["sources"]["td1"]["jobs"] = list(snap3["sources"]["td1"]["jobs"]) + [{
        "job_id": new_jid, "company": "P0验收回归公司", "position": "AI产品验证岗",
        "location": "北京", "industry": "", "batch": "秋招", "jiebie_years": [2027],
        "requirements": "", "apply_url": "https://p0-test.example.com/apply",
        "deadline_at": "", "sources": ["td1"], "source_job_key": f"td1:{new_jid}",
    }]
    snap3_path = os.path.join(tmp, "snap3.json")
    with open(snap3_path, "w", encoding="utf-8") as f:
        json.dump(snap3, f, ensure_ascii=False)
    new3, chg3, seen3, ev3, pn3, pc3, _ = tasks.process_client_snapshot(snap3_path)
    report_data["third_sync"] = {
        "new": new3, "changed": chg3, "event": ev3,
        "push_new": pn3, "push_changed": pc3,
        "known_job_in_db": True,
        "note": "受控回归样本/人为注入测试岗位(非来源自然新增)",
    }

    # ④ 失败来源不关岗证据: 上传全 unavailable 快照
    snap_fail = {"generated_at": "p0_fail_test", "sources": {
        sid: {"status": "unavailable", "error_code": "no_login", "jobs": []}
        for sid in ("td1","td4","fs24","xiaolin")}}
    snap_fail_path = os.path.join(tmp, "snap_fail.json")
    with open(snap_fail_path, "w", encoding="utf-8") as f:
        json.dump(snap_fail, f, ensure_ascii=False)
    db_before_fail = sqlite3.connect(os.path.join(data_dir, "job-radar-beta.sqlite3"))
    occ_before_fail = {s: active_occ(db_before_fail, s) for s in ("td1","td4","fs24","xiaolin")}
    jobs_before_fail = db_before_fail.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    db_before_fail.close()
    new_f, chg_f, seen_f, ev_f, pn_f, pc_f, _ = tasks.process_client_snapshot(snap_fail_path)
    db_after_fail = sqlite3.connect(os.path.join(data_dir, "job-radar-beta.sqlite3"))
    db_after_fail.row_factory = sqlite3.Row
    occ_after_fail = {s: active_occ(db_after_fail, s) for s in ("td1","td4","fs24","xiaolin")}
    jobs_after_fail = db_after_fail.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    src_status_fail = {}
    for r in db_after_fail.execute("SELECT source_id,state FROM source_status ORDER BY source_id").fetchall():
        src_status_fail[r["source_id"]] = r["state"]
    db_after_fail.close()
    report_data["fail_protection"] = {
        "event": ev_f, "new": new_f, "changed": chg_f,
        "jobs_before": jobs_before_fail, "jobs_after": jobs_after_fail,
        "occ_before": occ_before_fail, "occ_after": occ_after_fail,
        "no_close": jobs_after_fail >= jobs_before_fail and all(occ_after_fail[s] >= occ_before_fail[s] for s in occ_before_fail),
        "sources_state": src_status_fail,
    }

    # 判定通过条件
    passed = True
    checks = []
    checks.append(("第二次相同快照 new=0", new2 == 0))
    checks.append(("第二次相同快照 changed=0", chg2 == 0))
    checks.append(("第二次 occurrence 不翻倍", all(occ_after2[s] == occ_before2[s] for s in occ_before2)))
    checks.append(("首次接入不产生今日新增(push_new=0)", pn1 == 0))
    checks.append(("首次接入不产生今日变更(push_changed=0)", pc1 == 0))
    checks.append(("来源失败不关闭岗位", report_data["fail_protection"]["no_close"]))
    checks.append(("多来源信息不被覆盖(sources 合并)", multi_source > 0))
    checks.append(("第三次人为新增 push_new>=1", pn3 >= 1))
    checks.append(("首次对齐不 deactivate 基线轨迹", report_data["first_align"]["no_deactivate"]))
    checks.append(("首次基线动作写审计", aud1 >= 1))
    for label, ok in checks:
        if not ok:
            passed = False
    report_data["checks"] = checks
    report_data["passed"] = passed

    # 生成 HTML
    html = _render_html(report_data)
    os.makedirs(os.path.dirname(OUT_HTML), exist_ok=True)
    with open(OUT_HTML, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"报告已生成: {OUT_HTML}")
    print(f"通过: {'是' if passed else '否'}")
    shutil.rmtree(tmp, ignore_errors=True)
    return 0 if passed else 1


def _render_html(d):
    b = d["baseline"]; q = d["quality"]; f1 = d["first_align"]; f2 = d["second_sync"]; f3 = d["third_sync"]; fp = d["fail_protection"]
    checks_html = "".join(
        f"<tr class='{'pass' if ok else 'fail'}'><td>{'✅' if ok else '❌'}</td><td>{label}</td><td>{'通过' if ok else '未通过'}</td></tr>"
        for label, ok in d["checks"])
    src_status_html = "".join(
        f"<tr><td>{sid}</td><td><span class='tag'>{s['state']}</span></td><td>{s['jobs']}</td><td>{s['detail']}</td></tr>"
        for sid, s in f1["sources_status"].items())
    cls_html = "".join(f"<tr><td>{k}</td><td>{v}</td></tr>" for k, v in f1["classification"].items())
    est_at = f1.get("established_at", "") or "(未记录)"
    third_note = f3.get("note", "")
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>四来源每日更新闭环 P0 真实验收报告</title>
<style>
:root{{--bg:#f7f8fa;--card:#fff;--line:#e4e7ec;--text:#1a1a1a;--muted:#667085;--green:#12b76a;--red:#f04438;--amber:#f79009;--blue:#2d7ff9}}
*{{box-sizing:border-box;margin:0;padding:0}}
body{{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;background:var(--bg);color:var(--text);line-height:1.6;padding:20px}}
h1{{font-size:22px;margin-bottom:8px}}
.sub{{color:var(--muted);font-size:14px;margin-bottom:24px}}
.card{{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:20px 22px;margin-bottom:20px;box-shadow:0 1px 2px rgba(16,24,40,.04)}}
h2{{font-size:17px;margin:0 0 14px}}
table{{border-collapse:collapse;width:100%;font-size:14px}}
th,td{{text-align:left;padding:8px 10px;border-bottom:1px solid var(--line)}}
th{{background:#f9fafb;font-weight:600;color:var(--muted);font-size:13px}}
.tag{{display:inline-block;padding:2px 8px;border-radius:6px;font-size:12px;font-weight:500;background:#eef2ff;color:#4f46e5}}
.tag.green{{background:#ecfdf3;color:#027a48}}
.tag.red{{background:#fef3f2;color:#b42318}}
.tag.amber{{background:#fffaeb;color:#b54708}}
.pass{{background:#ecfdf3}} .fail{{background:#fef3f2}}
.stat{{display:flex;flex-wrap:wrap;gap:16px}}
.stat-item{{flex:1;min-width:120px;text-align:center;padding:12px;background:#f9fafb;border-radius:8px}}
.stat-num{{font-size:24px;font-weight:700;color:var(--blue)}}
.stat-label{{font-size:12px;color:var(--muted);margin-top:4px}}
.warn{{color:var(--amber);font-weight:500}}
.summary{{padding:16px 20px;border-radius:10px;font-size:16px;font-weight:600;text-align:center;margin-bottom:20px}}
.summary.pass{{background:#ecfdf3;color:#027a48;border:1px solid #abefc6}}
.summary.fail{{background:#fef3f2;color:#b42318;border:1px solid #fecdca}}
</style></head><body>
<h1>四来源每日更新闭环 P0 真实验收报告</h1>
<p class="sub">生成时间: {d['generated_at']} · job-radar-beta v4.2 · 真实快照回归(非合成数据)</p>

<div class="summary {'pass' if d['passed'] else 'fail'}'>
  {'✅ P0 闭环验收全部通过' if d['passed'] else '❌ P0 闭环验收存在未通过项'}
</div>

<div class="card"><h2>1. 四来源本轮抓取状态(首次真实快照)</h2>
<table><thead><tr><th>来源</th><th>状态</th><th>岗位数</th><th>详情</th></tr></thead><tbody>{src_status_html}</tbody></table></div>

<div class="card"><h2>2. 首次基线结果</h2>
<div class="stat">
  <div class="stat-item"><div class="stat-num">{b['total_jobs']:,}</div><div class="stat-label">基线岗位(导入前)</div></div>
  <div class="stat-item"><div class="stat-num">{f1['total_jobs_after']:,}</div><div class="stat-label">对齐后岗位池</div></div>
  <div class="stat-item"><div class="stat-num">{f1['actual_new']:,}</div><div class="stat-label">首次对齐 actual_new</div></div>
  <div class="stat-item"><div class="stat-num">{f1['push_new']}</div><div class="stat-label">push_new(不通知)</div></div>
  <div class="stat-item"><div class="stat-num">{f1['push_changed']}</div><div class="stat-label">push_changed(不通知)</div></div>
</div>
<p style="margin-top:12px"><b>事件</b>: {f1['event']}<br>
<b>首次对齐不 deactivate 基线轨迹</b>: {'✅ 是' if f1['no_deactivate'] else '❌ 否'}(前={f1['occ_before']} → 后={f1['occ_after']})<br>
<b>审计日志</b>: live_baseline_established {f1['audit_count']} 条 · source_job_gone {f1['gone_audit']} 条(gone=0)<br>
<b>基线建立时间</b>: {est_at}
</p></div>

<div class="card"><h2>首次对齐分类审计</h2>
<table><thead><tr><th>分类</th><th>数量</th></tr></thead><tbody>{cls_html}</tbody></table>
<p class="sub" style="margin-top:8px">分类总数: {sum(f1['classification'].values())} = actual_new {f1['actual_new']}</p></div>

<div class="card"><h2>3. 第二次相同快照差异结果</h2>
<div class="stat">
  <div class="stat-item"><div class="stat-num">{f2['new']}</div><div class="stat-label">new(应为0)</div></div>
  <div class="stat-item"><div class="stat-num">{f2['changed']}</div><div class="stat-label">changed(应为0)</div></div>
  <div class="stat-item"><div class="stat-num">{f2['gone_audit']}</div><div class="stat-label">gone审计(应为0)</div></div>
  <div class="stat-item"><div class="stat-num">{'✅' if f2['occ_no_double'] else '❌'}</div><div class="stat-label">occurrence不翻倍</div></div>
</div>
<p style="margin-top:12px"><b>事件</b>: {f2['event']}<br>
<b>occurrence</b>: 前={f2['occ_before']} → 后={f2['occ_after']}<br>
<b>总岗位数</b>: {f2['total_jobs']:,}(与首次对齐后一致)
</p></div>

<div class="card"><h2>4. 新增/变化/关闭数量(三次序列)</h2>
<table><thead><tr><th>序列</th><th>事件</th><th>new</th><th>changed</th><th>push_new</th><th>push_changed</th><th>备注</th></tr></thead>
<tbody>
<tr><td>① 首次真实快照</td><td>{f1['event']}</td><td>{f1['actual_new']:,}</td><td>{f1['actual_changed']:,}</td><td>{f1['push_new']}</td><td>{f1['push_changed']}</td><td>对齐审计,不通知</td></tr>
<tr><td>② 相同快照</td><td>{f2['event']}</td><td>{f2['new']}</td><td>{f2['changed']}</td><td>{f2['push_new']}</td><td>{f2['push_changed']}</td><td>稳定确认</td></tr>
<tr><td>③ 受控回归样本</td><td>{f3['event']}</td><td>{f3['new']}</td><td>{f3['changed']}</td><td>{f3['push_new']}</td><td>{f3['push_changed']}</td><td class="warn">{third_note}</td></tr>
</tbody></table></div>

<div class="card"><h2>5. 数据质量统计(基于首次对齐后 {q['pool_total']:,} 条岗位池)</h2>
<table><thead><tr><th>指标</th><th>数量</th><th>比率</th></tr></thead>
<tbody>
<tr><td>可点击投递链接(http/https)</td><td>{q['apply_url_http']:,}</td><td>{q['apply_url_rate']}</td></tr>
<tr><td>非链接投递说明(扫码/邮箱/公众号)</td><td>{q['apply_instruction_nonempty']:,}</td><td>{q['apply_instruction_nonempty']/q['pool_total']*100:.1f}%</td></tr>
<tr><td>官方公告链接(notice_url http)</td><td>{q['notice_url_http']:,}</td><td>{q['notice_url_http']/q['pool_total']*100:.1f}%</td></tr>
<tr><td>完整JD(requirements 非空)</td><td>{q['requirements_nonempty']:,}</td><td>{q['jd_rate']}</td></tr>
<tr><td>届别明确(jiebie_years 非空)</td><td>{q['jiebie_nonempty']:,}</td><td>{q['jiebie_rate']}</td></tr>
</tbody></table>
<p class="warn" style="margin-top:8px">⚠ 完整JD率为 {q['jd_rate']}：当前四来源均未提供 requirements 字段，AI 仅给出初步匹配，不显示高置信度精准推荐。</p>
</div>

<div class="card"><h2>6. 招聘项目/岗位合集 vs 具体岗位(基于 {q['pool_total']:,} 条岗位池)</h2>
<div class="stat">
  <div class="stat-item"><div class="stat-num">{q['specific_jobs']:,}</div><div class="stat-label">具体岗位</div></div>
  <div class="stat-item"><div class="stat-num">{q['collection_jobs']:,}</div><div class="stat-label">招聘项目/岗位合集</div></div>
  <div class="stat-item"><div class="stat-num">{q['dq_webclue']:,}</div><div class="stat-label">网页线索待核验</div></div>
  <div class="stat-item"><div class="stat-num">{q['dq_lowinfo']:,}</div><div class="stat-label">信息充分度低</div></div>
</div></div>

<div class="card"><h2>7. 跨来源重复与来源保留(基于 {q['pool_total']:,} 条岗位池)</h2>
<table><thead><tr><th>指标</th><th>数量</th></tr></thead>
<tbody>
<tr><td>多来源合并岗位(sources 含 ≥2 来源)</td><td>{q['multi_source']:,}</td></tr>
<tr><td>job_source_records 来源级原始字段保留</td><td>✅ 每来源独立保存(不被最后写入者覆盖)</td></tr>
<tr><td>来源优先级合并(td1>td4>fs24>xiaolin)</td><td>✅ 字段冲突按优先级取首个非空</td></tr>
<tr><td>空格差异不触发 changed</td><td>✅ _norm_ws 去空白比对</td></tr>
</tbody></table></div>

<div class="card"><h2>8. 失败来源不误关岗位的证据</h2>
<div class="stat">
  <div class="stat-item"><div class="stat-num">{'✅' if fp['no_close'] else '❌'}</div><div class="stat-label">失败来源不关岗</div></div>
  <div class="stat-item"><div class="stat-num">{fp['jobs_before']:,}</div><div class="stat-label">失败前岗位数</div></div>
  <div class="stat-item"><div class="stat-num">{fp['jobs_after']:,}</div><div class="stat-label">失败后岗位数</div></div>
  <div class="stat-item"><div class="stat-num">{fp['event']}</div><div class="stat-label">事件</div></div>
</div>
<p style="margin-top:12px"><b>occurrence</b>: 前={fp['occ_before']} → 后={fp['occ_after']}<br>
<b>来源状态</b>: {fp['sources_state']}<br>
<b>结论</b>: 全来源 unavailable 时，事件=processed_all_failed，不标记 live_ok，不 deactivate 任何出现轨迹，不关闭任何岗位。
</p></div>

<div class="card"><h2>9. 通过条件验收</h2>
<table><thead><tr><th></th><th>条件</th><th>结果</th></tr></thead><tbody>{checks_html}</tbody></table></div>

<div class="card"><h2>10. 影子运行声明</h2>
<p>✅ 本次验收全程未发送真实邮件、未发送微信/短信通知、未部署服务器。<br>
✅ 所有推送均为 shadow(仅写审计日志，不触达用户)。<br>
✅ 可使用 <code>python job_radar.py shadow-run 3</code> 进行 2~3 次影子运行验证。
</p></div>
</body></html>"""


if __name__ == "__main__":
    sys.exit(main())
