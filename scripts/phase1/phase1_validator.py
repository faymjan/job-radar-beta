#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Phase1 · 边到边 schema validator (两层: 顶层文档 + 内部 Sheet)

口径修正 (WorkBuddy-B 2026-07-29):
  - 验证单位从固定 source_id 改为两层: 顶层文档 × 内部 Sheet
  - 稳定子来源键 = source_id + provider_document_id + sheet_id
  - 同文档不同 Sheet 不互相覆盖
  - 同 Sheet 重复导入幂等
  - 空 Sheet 不生成清空操作
  - 抓取失败不使 LKG 失活
  - 同文档不同 tab 链接不重复计算顶层文档

对 WorkBuddy-A fresh manifest 的每个 Sheet 做 8 项验证:
1. SHA-256 是否与 manifest 一致
2. 行数是否与 manifest 一致
3. schema_fingerprint 是否与 manifest 一致
4. source_sheet_key 稳定性 (source_id + provider_document_id + sheet_id)
5. 同文档不同 Sheet 不互相覆盖 (source_sheet_key 唯一)
6. 是否存在整列空值 (company/position 任意为空 → 无效岗位)
7. 空 Sheet 处理 (row_count=0 跳过清空)
8. 抓取失败保护 (fetch_status != ok 不删除已有)

用法:
  python3 phase1_validator.py --manifest <fresh_manifest.json> --inputs <dir> [--strict]

退出码: 0=全部通过, 1=有警告, 2=有失败, 3=manifest缺失
"""
import os, sys, json, hashlib, argparse, datetime
from collections import defaultdict

REPO = "/Users/faymeg/Projects/job-radar-beta-phase1-data"

# 旧 config.SOURCES 仅作历史参考 (不再作为本轮验证白名单)
LEGACY_CONFIG_SOURCES = [
    "wps_summary", "td1", "td_spring26", "wps_foreign_june", "td4", "fs24",
    "xiaolin", "wps_foreign_july", "fs27_early", "td27_delivery"
]

# FIELD_KEYS 语义字段 (来自 collectors/__init__.py)
REQUIRED_SEMANTIC_FIELDS = ["company", "position"]

def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()

def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()

def normalize_workbook_url(url):
    """规范化 workbook URL: 去除 tab 参数, 保留文档ID部分."""
    if not url:
        return ""
    # 去除 ?tab=... 和 #... 部分
    base = url.split("?")[0].split("#")[0]
    return base.rstrip("/")

def extract_document_id(url, provider):
    """从 URL 提取 provider_document_id."""
    if not url:
        return ""
    # 腾讯文档: https://docs.qq.com/sheet/DSm5KSWxoYUNvcnJu
    # WPS: https://www.kdocs.cn/l/cgwTrw5tEYiR
    # 飞书: https://xxx.feishu.cn/base/BascXXXXXXXX 或 /sheets/SSssXXXXXXXX
    import re
    if "docs.qq.com" in url or "tencent_docs" in (provider or ""):
        m = re.search(r"/sheet/([A-Za-z0-9]+)", url)
        return m.group(1) if m else ""
    if "kdocs.cn" in url or "wps" in (provider or ""):
        m = re.search(r"/l/([A-Za-z0-9]+)", url)
        return m.group(1) if m else ""
    if "feishu.cn" in url or "feishu" in (provider or ""):
        m = re.search(r"/(base|sheets)/([A-Za-z0-9]+)", url)
        return m.group(2) if m else ""
    # 兜底: 取路径最后一段
    m = re.search(r"/([A-Za-z0-9]{10,})(?:\?|$|#)", url)
    return m.group(1) if m else ""

def validate_workbook_level(manifest):
    """顶层文档级验证."""
    result = {
        "checks": {},
        "warnings": [],
        "failures": [],
    }
    workbooks = manifest.get("workbooks") or []
    result["checks"]["open_workbook_link_count"] = manifest.get("openWorkbookLinkCount", len(workbooks))
    result["checks"]["unique_workbook_count_claimed"] = manifest.get("uniqueWorkbookCount")
    result["checks"]["total_internal_sheet_count_claimed"] = manifest.get("totalInternalSheetCount")

    # 按 provider_document_id 去重
    doc_ids = []
    for wb in workbooks:
        did = wb.get("provider_document_id") or extract_document_id(wb.get("workbook_url",""), wb.get("provider",""))
        if not did:
            did = wb.get("provider_document_id", "")
        doc_ids.append(did)
    unique_doc_ids = set(doc_ids)
    result["checks"]["unique_workbook_count_actual"] = len(unique_doc_ids)

    # 1. openWorkbookLinkCount == 10
    if result["checks"]["open_workbook_link_count"] != 10:
        result["failures"].append(
            f"open_workbook_link_count != 10: actual={result['checks']['open_workbook_link_count']}")

    # 2. uniqueWorkbookCount 一致性
    if result["checks"]["unique_workbook_count_claimed"] is not None:
        if result["checks"]["unique_workbook_count_claimed"] != len(unique_doc_ids):
            result["failures"].append(
                f"unique_workbook_count mismatch: claimed={result['checks']['unique_workbook_count_claimed']} actual={len(unique_doc_ids)}")

    # 3. 同一文档不同 tab 链接不重复计算 (按 provider_document_id 去重)
    doc_id_to_workbooks = defaultdict(list)
    for wb in workbooks:
        did = wb.get("provider_document_id") or extract_document_id(wb.get("workbook_url",""), wb.get("provider",""))
        doc_id_to_workbooks[did].append(wb)
    duplicate_docs = {did: wbs for did, wbs in doc_id_to_workbooks.items() if len(wbs) > 1}
    if duplicate_docs:
        result["warnings"].append(
            f"duplicate_workbook_links: {len(duplicate_docs)} 个文档有多个链接指向 (按 provider_document_id 去重)")
        for did, wbs in duplicate_docs.items():
            result["warnings"].append(f"  doc_id={did}: {len(wbs)} links")

    # 4. 每个 workbook 必须有 provider, provider_document_id, workbook_url
    for wb in workbooks:
        if not wb.get("provider"):
            result["failures"].append(f"workbook_missing_provider: {wb.get('source_id','?')}")
        if not wb.get("provider_document_id"):
            result["failures"].append(f"workbook_missing_provider_document_id: {wb.get('source_id','?')}")
        if not wb.get("workbook_url"):
            result["warnings"].append(f"workbook_missing_url: {wb.get('source_id','?')}")

    # 5. totalInternalSheetCount 一致性
    actual_sheet_count = sum(len(wb.get("sheets") or []) for wb in workbooks)
    result["checks"]["total_internal_sheet_count_actual"] = actual_sheet_count
    if result["checks"]["total_internal_sheet_count_claimed"] is not None:
        if result["checks"]["total_internal_sheet_count_claimed"] != actual_sheet_count:
            result["failures"].append(
                f"total_internal_sheet_count mismatch: claimed={result['checks']['total_internal_sheet_count_claimed']} actual={actual_sheet_count}")

    return result

def validate_sheet_level(workbook, sheet, inputs_dir, baseline):
    """单个 Sheet 级验证. 返回 dict."""
    wb_source_id = workbook.get("source_id", "")
    wb_doc_id = workbook.get("provider_document_id", "")
    sheet_id = sheet.get("sheet_id") or sheet.get("tab_id") or ""
    sheet_name = sheet.get("sheet_name", "")
    source_sheet_key = sheet.get("source_sheet_key") or f"{wb_source_id}:{wb_doc_id}:{sheet_id}"
    fetch_status = (sheet.get("fetch_status") or "ok").strip().lower()
    row_count_claimed = sheet.get("row_count", 0)
    sha_claimed = sheet.get("sha256", "")
    schema_fp_claimed = sheet.get("schema_fingerprint") or sheet.get("schema_fingerprint_sha256", "")
    file_name = sheet.get("file_name") or f"{source_sheet_key}.json"

    result = {
        "source_sheet_key": source_sheet_key,
        "workbook_source_id": wb_source_id,
        "provider_document_id": wb_doc_id,
        "sheet_id": sheet_id,
        "sheet_name": sheet_name,
        "fetch_status": fetch_status,
        "checks": {},
        "warnings": [],
        "failures": [],
    }

    # 8. 抓取失败保护: fetch_status != ok 不删除已有, 不导入, 标记 unavailable
    if fetch_status in ("unavailable", "error", "blocked", "access_blocked", "timeout", "parser_failed"):
        result["warnings"].append(
            f"fetch_failed_skip_import: status={fetch_status} (last_known_good 保留, 不删除已有)")
        result["checks"]["fetch_status_ok"] = False
        return result
    result["checks"]["fetch_status_ok"] = True

    # 读取 Sheet 快照文件
    snap_path = os.path.join(inputs_dir, file_name) if not os.path.isabs(file_name) else file_name
    if not os.path.isfile(snap_path):
        # 空 Sheet 处理: row_count=0 不生成文件, 不算失败
        if row_count_claimed == 0:
            result["checks"]["empty_sheet_skipped"] = True
            result["warnings"].append("empty_sheet_no_file (row_count=0, 不生成清空操作)")
            return result
        result["failures"].append(f"sheet_file_missing: {snap_path}")
        return result

    # 1. SHA-256
    actual_sha = sha256_file(snap_path)
    sha_ok = (actual_sha == sha_claimed) if sha_claimed else None
    result["checks"]["sha256"] = {"expected": sha_claimed, "actual": actual_sha, "match": sha_ok}
    if sha_ok is False:
        result["failures"].append(f"sha256_mismatch: expected={sha_claimed[:16]} actual={actual_sha[:16]}")

    # 读取快照内容
    try:
        with open(snap_path, "r", encoding="utf-8") as f:
            content = f.read()
        data = json.loads(content)
    except Exception as e:
        result["failures"].append(f"sheet_json_parse_error: {e}")
        return result

    # 提取 jobs (兼容多种结构)
    if isinstance(data, dict):
        jobs = data.get("jobs") or []
        if not jobs and "sources" in data:
            # 状态承载结构: {sources: {sid: {status, jobs}}}
            for sid, spec in (data.get("sources") or {}).items():
                if isinstance(spec, dict):
                    jobs.extend(spec.get("jobs") or [])
    elif isinstance(data, list):
        jobs = data
    else:
        jobs = []

    result["checks"]["row_count"] = {"expected": row_count_claimed, "actual": len(jobs),
                                      "match": (len(jobs) == row_count_claimed) if row_count_claimed is not None else None}
    # 2. 行数
    if row_count_claimed is not None and len(jobs) != row_count_claimed:
        result["failures"].append(f"row_count_mismatch: expected={row_count_claimed} actual={len(jobs)}")

    # 3. schema_fingerprint (列名 SHA-256)
    if jobs:
        first = jobs[0] if isinstance(jobs[0], dict) else {}
        col_names = sorted(first.keys()) if isinstance(first, dict) else []
        actual_schema_fp = sha256_text(",".join(col_names))
        schema_ok = (actual_schema_fp == schema_fp_claimed) if schema_fp_claimed else None
        result["checks"]["schema_fingerprint"] = {
            "expected": schema_fp_claimed, "actual": actual_schema_fp, "match": schema_ok,
            "columns": col_names[:20]
        }
        if schema_ok is False:
            result["warnings"].append(f"schema_fingerprint_mismatch (可能字段漂移)")

    # 4. source_sheet_key 稳定性
    expected_key = f"{wb_source_id}:{wb_doc_id}:{sheet_id}"
    key_stable = (source_sheet_key == expected_key)
    result["checks"]["source_sheet_key_stable"] = {
        "expected": expected_key, "actual": source_sheet_key, "stable": key_stable
    }
    if not key_stable:
        result["failures"].append(f"source_sheet_key_unstable: expected={expected_key} actual={source_sheet_key}")

    # 7. 空 Sheet 不生成清空操作 (row_count=0 但有文件 → 警告)
    if len(jobs) == 0:
        result["warnings"].append("empty_sheet_with_file (row_count=0 但有文件, 不应生成清空操作)")

    # 6. 整列空值
    if jobs:
        empty_cols = []
        for field in ["company", "position", "location", "apply_url", "deadline_at"]:
            empty_count = sum(1 for j in jobs if isinstance(j, dict) and not str(j.get(field, "")).strip())
            if empty_count == len(jobs):
                empty_cols.append(field)
        result["checks"]["empty_columns"] = empty_cols
        if "company" in empty_cols or "position" in empty_cols:
            result["failures"].append(f"critical_empty_columns: {empty_cols}")
        elif empty_cols:
            result["warnings"].append(f"empty_columns: {empty_cols}")

    # 5. 同文档不同 Sheet 不互相覆盖 (在 workbook 级汇总检查, 这里记录 key)
    result["checks"]["source_sheet_key_for_uniqueness"] = source_sheet_key

    return result

def validate_workbook_uniqueness(all_sheet_results):
    """5. 同文档不同 Sheet 不互相覆盖: 检查 source_sheet_key 全局唯一."""
    key_counts = defaultdict(int)
    for r in all_sheet_results:
        k = r.get("checks", {}).get("source_sheet_key_for_uniqueness") or r.get("source_sheet_key")
        if k:
            key_counts[k] += 1
    duplicates = {k: c for k, c in key_counts.items() if c > 1}
    return duplicates

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True, help="WorkBuddy-A fresh manifest.json")
    ap.add_argument("--inputs", required=True, help="Sheet 快照文件目录")
    ap.add_argument("--strict", action="store_true", help="警告也视为失败")
    ap.add_argument("--baseline", default=os.path.join(REPO, "scripts/phase1/phase1_baseline.json"))
    args = ap.parse_args()

    if not os.path.isfile(args.manifest):
        print(f"FATAL: manifest not found: {args.manifest}")
        sys.exit(3)
    with open(args.manifest, "r", encoding="utf-8") as f:
        manifest = json.load(f)

    # 检查 batch_type
    batch_type = manifest.get("batch_type") or manifest.get("status") or ""
    if batch_type != "FRESH_10_WORKBOOK_ALL_SHEETS_BATCH_READY" and batch_type != "FRESH_10_WORKBOOK_ALL_SHEETS":
        print(f"WARN: batch_type={batch_type} (期望 FRESH_10_WORKBOOK_ALL_SHEETS_BATCH_READY)")

    baseline = {}
    if os.path.isfile(args.baseline):
        with open(args.baseline, "r", encoding="utf-8") as f:
            baseline = json.load(f).get("source_status", {})

    # 顶层文档级验证
    wb_result = validate_workbook_level(manifest)

    # Sheet 级验证
    workbooks = manifest.get("workbooks") or []
    all_sheet_results = []
    for wb in workbooks:
        for sheet in (wb.get("sheets") or []):
            sr = validate_sheet_level(wb, sheet, args.inputs, baseline)
            all_sheet_results.append(sr)

    # 5. 同文档不同 Sheet 不互相覆盖
    duplicate_keys = validate_workbook_uniqueness(all_sheet_results)

    # 汇总
    total_sheets = len(all_sheet_results)
    passed = sum(1 for r in all_sheet_results if not r["failures"] and not (args.strict and r["warnings"]))
    warned = sum(1 for r in all_sheet_results if r["warnings"] and not r["failures"])
    failed = sum(1 for r in all_sheet_results if r["failures"])

    report = {
        "validated_at": datetime.datetime.now().isoformat(),
        "manifest": args.manifest,
        "inputs_dir": args.inputs,
        "batch_type": batch_type,
        "workbook_level": wb_result,
        "sheet_level": {
            "total_sheets": total_sheets,
            "passed": passed,
            "warned": warned,
            "failed": failed,
        },
        "duplicate_source_sheet_keys": duplicate_keys,
        "results": all_sheet_results,
    }

    # 顶层文档级失败也算整体失败
    if wb_result["failures"]:
        report["sheet_level"]["failed"] += len(wb_result["failures"])

    out_json = os.path.join(REPO, "reports/phase1_validation_report.json")
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    out_md = os.path.join(REPO, "reports/phase1_validation_report.md")
    with open(out_md, "w", encoding="utf-8") as f:
        f.write("# Phase1 · 边到边两层验证报告 (顶层文档 × 内部 Sheet)\n\n")
        f.write(f"- 验证时间: {report['validated_at']}\n")
        f.write(f"- manifest: {report['manifest']}\n")
        f.write(f"- batch_type: `{batch_type}`\n\n")
        f.write("## 顶层文档级验证\n\n")
        wc = wb_result["checks"]
        f.write(f"- openWorkbookLinkCount: **{wc.get('open_workbook_link_count','—')}**\n")
        f.write(f"- uniqueWorkbookCount (claimed): {wc.get('unique_workbook_count_claimed','—')}\n")
        f.write(f"- uniqueWorkbookCount (actual): **{wc.get('unique_workbook_count_actual','—')}**\n")
        f.write(f"- totalInternalSheetCount (claimed): {wc.get('total_internal_sheet_count_claimed','—')}\n")
        f.write(f"- totalInternalSheetCount (actual): **{wc.get('total_internal_sheet_count_actual','—')}**\n\n")
        if wb_result["failures"]:
            f.write("### 顶层文档级失败\n\n")
            for fail in wb_result["failures"]:
                f.write(f"- ✗ {fail}\n")
            f.write("\n")
        if wb_result["warnings"]:
            f.write("### 顶层文档级警告\n\n")
            for w in wb_result["warnings"]:
                f.write(f"- ⚠ {w}\n")
            f.write("\n")
        f.write("## Sheet 级验证\n\n")
        f.write(f"- 总 Sheet 数: **{total_sheets}**\n")
        f.write(f"- 通过: **{passed}** | 警告: **{warned}** | 失败: **{failed}**\n\n")
        f.write("### 重复 source_sheet_key (必须=0, 同文档不同 Sheet 不互相覆盖)\n\n")
        if duplicate_keys:
            for k, c in duplicate_keys.items():
                f.write(f"- ✗ {k}: 出现 {c} 次\n")
        else:
            f.write("- ✓ 无重复 (所有 source_sheet_key 唯一)\n")
        f.write("\n### 逐 Sheet 结果\n\n")
        f.write("| source_sheet_key | fetch_status | SHA-256 | 行数 | schema | key稳定 | 空列 | 失败 | 警告 |\n")
        f.write("|---|---|---|---|---|---|---|---|---|\n")
        for r in all_sheet_results:
            c = r.get("checks", {})
            sha = c.get("sha256", {})
            sha_s = "✓" if sha.get("match") else ("✗" if sha.get("match") is False else ("—" if c.get("fetch_status_ok") is False else "—"))
            rc = c.get("row_count", {})
            rc_s = f"{rc.get('actual','—')}" + (f"/{rc.get('expected')}" if rc.get("expected") is not None else "")
            sf = c.get("schema_fingerprint", {})
            sf_s = "✗" if sf.get("match") is False else ("✓" if sf.get("match") else "—")
            ks = c.get("source_sheet_key_stable", {})
            ks_s = "✓" if ks.get("stable") else "✗"
            ec = c.get("empty_columns", [])
            ec_s = ",".join(ec) if ec else "✓"
            status = "✗FAIL" if r["failures"] else ("⚠WARN" if r["warnings"] else "✓PASS")
            f.write(f"| {r['source_sheet_key']} | {r['fetch_status']} | {sha_s} | {rc_s} | {sf_s} | {ks_s} | {ec_s} | {len(r['failures'])} | {len(r['warnings'])} |\n")
        f.write("\n### 失败详情\n\n")
        for r in all_sheet_results:
            if r["failures"]:
                f.write(f"#### {r['source_sheet_key']}\n")
                for fail in r["failures"]:
                    f.write(f"- ✗ {fail}\n")
        f.write("\n### 警告详情\n\n")
        for r in all_sheet_results:
            if r["warnings"]:
                f.write(f"#### {r['source_sheet_key']}\n")
                for w in r["warnings"]:
                    f.write(f"- ⚠ {w}\n")

    print(f"[validator] batch_type={batch_type}")
    print(f"[validator] workbooks: links={wc.get('open_workbook_link_count')} unique={wc.get('unique_workbook_count_actual')} sheets={wc.get('total_internal_sheet_count_actual')}")
    print(f"[validator] sheets: total={total_sheets} passed={passed} warned={warned} failed={failed}")
    print(f"[validator] duplicate_source_sheet_keys: {len(duplicate_keys)}")
    print(f"[validator] JSON: {out_json}")
    print(f"[validator] MD: {out_md}")
    if failed > 0 or wb_result["failures"]:
        sys.exit(2)
    if args.strict and (warned > 0 or wb_result["warnings"]):
        sys.exit(1)
    sys.exit(0)

if __name__ == "__main__":
    main()
