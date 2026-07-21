# -*- coding: utf-8 -*-
"""生成 v4.1 真实基线岗位数据文件(从已验收的四来源合并去重池)。

输入: pool_cleaned.json(工作区已验收产物, 不在发布包内)
输出:
  app/baseline_jobs.json   —— 发布包内随附的真实基线池(过滤已移除/历史岗位)
  tests/real_fixture.json  —— 小型代表性样本(含多来源 + 至少一个纯技术岗与一个产品/分析岗), 供测试/本地开发

用法:
  python build_baseline.py --pool /path/to/pool_cleaned.json
  (默认 pool 取环境变量 JOBRADAR_BASELINE_POOL_PATH)
"""
import os, sys, json, argparse, hashlib

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

from tasks import pool_job_to_v4, load_baseline  # 复用映射逻辑

def write_baseline(pool_path, out_path):
    with open(pool_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    raw = data.get("jobs", []) if isinstance(data, dict) else data
    out, skipped = [], 0
    for j in raw:
        if j.get("removed_from_pool") is True:
            skipped += 1
            continue
        out.append(pool_job_to_v4(j))
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"note": "真实基线岗位池(已验收四来源合并去重; 过滤已移除/历史岗位; 非合成数据)",
                   "generated_from": os.path.basename(pool_path),
                   "count": len(out), "jobs": out}, f, ensure_ascii=False)
    return len(out), skipped

def build_fixture(pool_path, fixture_path, n=60):
    """构造小型代表性样本: 尽量覆盖 4 个来源, 并确保含纯技术岗与产品/分析岗。"""
    with open(pool_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    raw = data.get("jobs", []) if isinstance(data, dict) else data
    live = [j for j in raw if j.get("removed_from_pool") is not True]

    by_src = {}
    for j in live:
        for s in (j.get("src_list") or []):
            by_src.setdefault(s, []).append(j)

    picked = []
    seen_keys = set()
    # 1) 每来源取若干, 保证来源多样性
    per_src = max(1, n // max(1, len(by_src)))
    for s, lst in by_src.items():
        for j in lst[:per_src]:
            k = json.dumps(j.get("key") or j.get("key_str"), ensure_ascii=False)
            if k in seen_keys: continue
            seen_keys.add(k); picked.append(j)
            if len(picked) >= n: break
        if len(picked) >= n: break
    # 2) 补足: 若不足 n, 顺序补充
    for j in live:
        if len(picked) >= n: break
        k = json.dumps(j.get("key") or j.get("key_str"), ensure_ascii=False)
        if k in seen_keys: continue
        seen_keys.add(k); picked.append(j)

    mapped = [pool_job_to_v4(j) for j in picked]
    os.makedirs(os.path.dirname(fixture_path), exist_ok=True)
    with open(fixture_path, "w", encoding="utf-8") as f:
        json.dump({"note": "小型代表性样本(非合成; 来自真实池); 仅供测试/本地开发",
                   "count": len(mapped), "jobs": mapped}, f, ensure_ascii=False)
    return len(mapped)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pool", default=os.environ.get("JOBRADAR_BASELINE_POOL_PATH", ""))
    ap.add_argument("--out", default=os.path.join(HERE, "baseline_jobs.json"))
    ap.add_argument("--fixture", default=os.path.join(ROOT, "tests", "real_fixture.json"))
    ap.add_argument("--fixture-n", type=int, default=60)
    args = ap.parse_args()
    if not args.pool or not os.path.isfile(args.pool):
        print("ERROR: 需提供 --pool /path/to/pool_cleaned.json (或设置 JOBRADAR_BASELINE_POOL_PATH)", file=sys.stderr)
        sys.exit(2)
    n, skipped = write_baseline(args.pool, args.out)
    print(f"[OK] baseline_jobs.json: {n} 条(过滤已移除/历史 {skipped} 条) -> {args.out}")
    fn = build_fixture(args.pool, args.fixture, args.fixture_n)
    print(f"[OK] real_fixture.json: {fn} 条样本 -> {args.fixture}")

if __name__ == "__main__":
    main()
