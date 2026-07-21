# -*- coding: utf-8 -*-
"""job-radar-beta v4.1.3 · 基线去重碰撞审计(验收要求 #一)。

用途:
  1) 对当前 app/baseline_jobs.json 做碰撞审计, 同一 job_id 映射 >1 个不同标准化公司
     或明显不同岗位 → 审计 FAIL(退出码 2, 阻断打包)。
  2) 生成「前后对比」报告: 输入行数 / 唯一 job_id / 重复行数 / 跨公司误合并数 /
     最大碰撞组 / 修复前 vs 修复后。

用法:
  python collision_audit.py [--baseline app/baseline_jobs.json] [--before /path/old.json] [--out report.json]
"""
import os, sys, json, argparse
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import canonical  # noqa: E402


def load_jobs(path):
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    return data.get("jobs", []) if isinstance(data, dict) else data


def summarize(jobs):
    """输入行数 / 唯一 job_id / 重复行数 / 跨公司误合并数 / 最大碰撞组。"""
    g = defaultdict(list)
    for j in jobs:
        g[j["job_id"]].append(j)
    cross = 0
    max_group = 0
    max_key = None
    for jid, rows in g.items():
        if len(rows) > max_group:
            max_group = len(rows); max_key = jid
        if len(rows) <= 1:
            continue
        comps = set(canonical.norm_company(r.get("company", "")) for r in rows)
        if len(comps) > 1:
            cross += 1
    unique = len(g)
    total = len(jobs)
    return {
        "input_rows": total,
        "unique_job_id": unique,
        "duplicate_rows": total - unique,
        "cross_company_groups": cross,
        "max_collision_group": max_group,
        "max_collision_job_id": max_key,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline", default=os.path.join(HERE, "baseline_jobs.json"))
    ap.add_argument("--before", default="", help="修复前基线(用于前后对比)")
    ap.add_argument("--out", default=os.path.join(HERE, "collision_audit_report.json"))
    args = ap.parse_args()

    jobs = load_jobs(args.baseline)
    audit = canonical.collision_audit(jobs)
    after = summarize(jobs)

    report = {
        "baseline": os.path.basename(args.baseline),
        "audit_pass": (not audit["fail"]),
        "audit_problems": audit["problems"],
        "after": after,
        "before": None,
    }
    if args.before and os.path.isfile(args.before):
        bj = load_jobs(args.before)
        baudit = canonical.collision_audit(bj)
        report["before"] = summarize(bj)
        report["before"]["problems"] = len(baudit["problems"])
        report["before"]["fail"] = baudit["fail"]

    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print("=== 基线去重碰撞审计 ===")
    print("输入行数            :", after["input_rows"])
    print("唯一 job_id         :", after["unique_job_id"])
    print("重复行数            :", after["duplicate_rows"])
    print("跨公司误合并组数    :", after["cross_company_groups"])
    print("最大碰撞组          :", after["max_collision_group"])
    print("审计问题数          :", len(audit["problems"]))
    print("审计结果            :", "PASS" if not audit["fail"] else "FAIL")
    if report["before"]:
        b = report["before"]
        print("\n--- 前后对比(修复前 → 修复后) ---")
        print("唯一 job_id   : %d → %d" % (b["unique_job_id"], after["unique_job_id"]))
        print("重复行数      : %d → %d" % (b["duplicate_rows"], after["duplicate_rows"]))
        print("跨公司误合并  : %d → %d" % (b["cross_company_groups"], after["cross_company_groups"]))
        print("最大碰撞组    : %d → %d" % (b["max_collision_group"], after["max_collision_group"]))
        print("审计问题数    : %d → %d" % (b["problems"], len(audit["problems"])))
    print("\n报告已写出:", args.out)

    if audit["fail"]:
        print("\n[FAIL] 存在去重碰撞误合并, 禁止打包!", file=sys.stderr)
        sys.exit(2)
    print("\n[OK] 无跨公司 / 明显不同岗位误合并。")


if __name__ == "__main__":
    main()
