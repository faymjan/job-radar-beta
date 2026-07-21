# -*- coding: utf-8 -*-
"""job-radar-beta v4.2 · 四来源解析有效性验证(验收 #一)。

对每个来源的真实导出运行【已修复的】采集器解析, 输出:
  1) 顶/中/尾各 20 条人工可读抽样;
  2) 统计: 输入行数 / 有效岗位数 / 唯一 job_id / company·position·location·apply_url 完整率。
严禁用「读取行数」冒充「有效岗位数」—— 有效岗位须通过 _is_valid_job 准入(company/position
必填且非分类值/提示文字)。

运行:
  export JOBRADAR_COLLECT_TD1=.../td1_records.json
  export JOBRADAR_COLLECT_TD4=.../td4_records.json
  export JOBRADAR_COLLECT_FS24=.../fs24_normalized.json
  export JOBRADAR_COLLECT_XIAOLIN=.../xiaolin_normalized.json
  python tests/validate_sources.py [--out reports/source_parse_validation.html]
"""
import os, sys, json, argparse

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
APP = os.path.join(ROOT, "app")
sys.path.insert(0, APP)

from collectors import get_adapter, SourceUnavailable, SourceParseError, _is_valid_job

SOURCES = [
    ("td1", "腾讯文档①", "JOBRADAR_COLLECT_TD1"),
    ("td4", "腾讯文档④", "JOBRADAR_COLLECT_TD4"),
    ("fs24", "飞书·24-26届", "JOBRADAR_COLLECT_FS24"),
    ("xiaolin", "飞书·小林多附表", "JOBRADAR_COLLECT_XIAOLIN"),
]


def _input_row_count(sid, path):
    """统计导出文件原始行数(不等于有效岗位数, 仅作分母参考)。"""
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return 0
    if isinstance(data, list):
        return len(data)
    if isinstance(data, dict):
        for k in ("all_rows", "inpool", "rows", "jobs", "records"):
            v = data.get(k)
            if isinstance(v, list):
                return len(v)
        if "records" in data and isinstance(data["records"], list):
            return len(data["records"])
        return 0
    return 0


def _sample(jobs, n=20):
    out = []
    L = len(jobs)
    if L == 0:
        return out
    idxs = []
    # 顶 n
    idxs += list(range(0, min(n, L)))
    # 中 n
    mid = L // 2
    idxs += list(range(mid, min(mid + n, L)))
    # 尾 n
    idxs += list(range(max(0, L - n), L))
    seen = set()
    for i in idxs:
        if i in seen:
            continue
        seen.add(i)
        j = jobs[i]
        out.append({
            "idx": i,
            "company": j.get("company", ""),
            "position": j.get("position", "")[:40],
            "location": (j.get("location", "") or "")[:30],
            "apply_url": (j.get("apply_url", "") or "")[:60],
            "apply_instruction": (j.get("apply_instruction", "") or "")[:40],
            "deadline": (j.get("deadline_raw", "") or "")[:20],
            "job_id": j.get("job_id", "")[:20],
            "job_collection": j.get("job_collection", 0),
        })
    return out


def validate_one(sid, label, env_var):
    path = os.environ.get(env_var, "")
    if not path or not os.path.isfile(path):
        return {"sid": sid, "label": label, "status": "unavailable",
                "error": f"无导出文件({env_var})", "input_rows": 0, "valid_jobs": 0}
    input_rows = _input_row_count(sid, path)
    try:
        adapter = get_adapter(sid)
        jobs = adapter.collect()
    except SourceUnavailable as e:
        return {"sid": sid, "label": label, "status": "unavailable",
                "error": e.detail, "input_rows": input_rows, "valid_jobs": 0}
    except SourceParseError as e:
        return {"sid": sid, "label": label, "status": "error",
                "error": str(e), "input_rows": input_rows, "valid_jobs": 0}
    # 统计(基于有效岗位, 非读取行数; 严格区分可点击链接 vs 投递说明, 验收 #一.1)
    n = len(jobs)
    uniq = len({j.get("job_id") for j in jobs})
    co = sum(1 for j in jobs if (j.get("company") or "").strip())
    po = sum(1 for j in jobs if (j.get("position") or "").strip())
    lo = sum(1 for j in jobs if (j.get("location") or "").strip())
    jb = sum(1 for j in jobs if (j.get("jiebie_years") or []))
    dl = sum(1 for j in jobs if (j.get("deadline_raw") or "").strip())
    req = sum(1 for j in jobs if (j.get("requirements") or "").strip())
    au_http = sum(1 for j in jobs if (j.get("apply_url") or "").lower().startswith("http"))
    au_instr = sum(1 for j in jobs if (j.get("apply_instruction") or "").strip())
    nu_http = sum(1 for j in jobs if (j.get("notice_url") or "").lower().startswith("http"))
    coll = sum(1 for j in jobs if j.get("job_collection"))
    base = n or 1
    return {
        "sid": sid, "label": label, "status": "ok",
        "input_rows": input_rows, "valid_jobs": n, "unique_job_id": uniq,
        "specific_jobs": n - coll, "job_collections": coll,
        "completeness": {
            "company": f"{co}/{n}={co/base:.1%}",
            "position": f"{po}/{n}={po/base:.1%}",
            "location": f"{lo}/{n}={lo/base:.1%}",
            "jiebie": f"{jb}/{n}={jb/base:.1%}",
            "deadline": f"{dl}/{n}={dl/base:.1%}",
            "requirements_JD": f"{req}/{n}={req/base:.1%}",
            "apply_url_http": f"{au_http}/{n}={au_http/base:.1%}",
            "apply_instruction_nonempty": f"{au_instr}/{n}={au_instr/base:.1%}",
            "notice_url_http": f"{nu_http}/{n}={nu_http/base:.1%}",
        },
        "samples": _sample(jobs),
    }


def render_html(results, out_path):
    rows = []
    for r in results:
        if r["status"] != "ok":
            rows.append(f"<tr><td>{r['sid']}</td><td>{r['label']}</td><td>{r['status']}</td>"
                        f"<td>{r['input_rows']}</td><td>0</td><td>-</td><td colspan='9'>{r.get('error','')}</td></tr>")
            continue
        c = r["completeness"]
        rows.append(f"<tr><td>{r['sid']}</td><td>{r['label']}</td><td>ok</td>"
                    f"<td>{r['input_rows']}</td><td>{r['valid_jobs']}</td><td>{r['unique_job_id']}</td>"
                    f"<td>{r['specific_jobs']}</td><td>{r['job_collections']}</td>"
                    f"<td>{c['company']}</td><td>{c['position']}</td><td>{c['location']}</td>"
                    f"<td>{c['jiebie']}</td><td>{c['deadline']}</td><td>{c['requirements_JD']}</td>"
                    f"<td>{c['apply_url_http']}</td><td>{c['apply_instruction_nonempty']}</td><td>{c['notice_url_http']}</td></tr>")
    sample_html = []
    for r in results:
        if r["status"] != "ok":
            continue
        sample_html.append(f"<h3>{r['sid']} · {r['label']} (顶/中/尾抽样; 共{r['valid_jobs']}有效岗位, 其中岗位合集{r['job_collections']})</h3><table class='sm'>")
        sample_html.append("<tr><th>#</th><th>company</th><th>position</th><th>location</th><th>apply_url(http)</th><th>apply_instruction</th><th>deadline</th><th>合集</th></tr>")
        for s in r["samples"]:
            sample_html.append(f"<tr><td>{s['idx']}</td><td>{s['company']}</td><td>{s['position']}</td>"
                               f"<td>{s['location']}</td><td>{s['apply_url']}</td><td>{s.get('apply_instruction','')[:30]}</td><td>{s['deadline']}</td><td>{s.get('job_collection',0)}</td></tr>")
        sample_html.append("</table>")
    html = f"""<!doctype html><html lang='zh'><meta charset='utf-8'><title>四来源解析有效性验证 v4.2</title>
<style>body{{font-family:system-ui;padding:24px;color:#222}}h2{{border-bottom:2px solid #4a6cf7;padding-bottom:6px}}
table{{border-collapse:collapse;margin:8px 0 24px;width:100%}}td,th{{border:1px solid #ddd;padding:6px 8px;font-size:13px}}
th{{background:#f3f5ff}}.sm td,.sm th{{font-size:12px}}.note{{background:#fff8e6;padding:10px;border-left:4px solid #f0ad4e;margin:12px 0}}</style>
<h2>四来源解析有效性验证(v4.2 P0 修复后 · 严格口径)</h2>
<div class='note'>口径(验收 #一.1): <b>apply_url_http</b>=真正以 http/https 开头的可点击链接; <b>apply_instruction_nonempty</b>=「文末扫码/邮箱投递」等非链接投递说明;
<b>notice_url_http</b>=公告链接; <b>requirements_JD</b>=JD 非空率。缺可点击链接的记录保留为「网页线索｜待核验」, <b>不</b>统计为完整投递链接。
「有效岗位数」经 _is_valid_job 准入(company/position 必填且非分类值/提示文字), 非「读取行数」。岗位合集(宽泛职位)单独计数。</div>
<h3>统计总表</h3><table>
<tr><th>来源</th><th>名称</th><th>状态</th><th>输入行数</th><th>有效岗位</th><th>唯一job_id</th>
<th>具体岗位</th><th>岗位合集</th>
<th>company</th><th>position</th><th>location</th><th>jiebie</th><th>deadline</th><th>requirements/JD</th>
<th>apply_url_http</th><th>apply_instruction</th><th>notice_url_http</th></tr>
{''.join(rows)}</table>
{''.join(sample_html)}
</html>"""
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(ROOT, "reports", "source_parse_validation.html"))
    args = ap.parse_args()
    results = [validate_one(sid, label, env) for sid, label, env in SOURCES]
    # 控制台摘要
    print("=== 四来源解析有效性验证(v4.2 严格口径) ===")
    print(f"{'来源':<8}{'状态':<6}{'输入行':>7}{'有效岗位':>8}{'唯一id':>8}{'合集':>6}  apply_url_http / apply_instr / notice_http | req/JD loc jiebie dead")
    for r in results:
        if r["status"] != "ok":
            print(f"{r['sid']:<8}{r['status']:<6}{r['input_rows']:>7}{0:>8}{'-':>8}{'-':>6}  {r.get('error','')}")
            continue
        c = r["completeness"]
        print(f"{r['sid']:<8}{r['status']:<6}{r['input_rows']:>7}{r['valid_jobs']:>8}{r['unique_job_id']:>8}{r['job_collections']:>6}  "
              f"{c['apply_url_http']} / {c['apply_instruction_nonempty']} / {c['notice_url_http']} | {c['requirements_JD']} {c['location']} {c['jiebie']} {c['deadline']}")
    render_html(results, args.out)
    print(f"\n抽样+统计报告已写出: {args.out}")
    # 退出码: 任一来源非 ok → 1
    bad = [r for r in results if r["status"] != "ok"]
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
