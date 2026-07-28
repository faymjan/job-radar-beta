#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Phase1 · 来源对账脚本 (收到 fresh manifest 后执行)

对当前10个顶层文档逐个分类:
- MATCHED_EXISTING: 与现有 source 配置匹配, 复用 source_id
- NEW_SOURCE: 新文档, 需正式登记稳定 source_id
- CONFIGURED_NOT_OPEN: 旧配置存在但不在当前10个打开文档中
- DUPLICATE_LINK: 不同链接指向同一文档
- ACCESS_BLOCKED: 当前登录态无法读取

不得提前认定新增来源一定是"第11来源"。

用法:
  python3 phase1_source_reconciliation.py --manifest <fresh_manifest.json>

输出: reports/phase1_source_reconciliation.json + .md
"""
import os, sys, json, argparse, datetime
from collections import defaultdict

REPO = "/Users/faymeg/Projects/job-radar-beta-phase1-data"

# 旧 config.SOURCES (历史配置参考)
LEGACY_CONFIG_SOURCES = {
    "wps_summary": {"provider": "wps", "name": "求职信息汇总表"},
    "td1": {"provider": "tencent_docs", "name": "2027届校招信息汇总表"},
    "td_spring26": {"provider": "tencent_docs", "name": "2026届春招汇总表"},
    "wps_foreign_june": {"provider": "wps", "name": "校招外企岗位六月指南"},
    "td4": {"provider": "tencent_docs", "name": "2027秋招提前批+正式批"},
    "fs24": {"provider": "feishu", "name": "24-26届校招"},
    "xiaolin": {"provider": "feishu", "name": "小林多附表"},
    "wps_foreign_july": {"provider": "wps", "name": "校招外企岗位7月指南"},
    "fs27_early": {"provider": "feishu", "name": "27届秋招提前批招聘信息汇总表"},
    "td27_delivery": {"provider": "tencent_docs", "name": "2027校招投递表"},
}

# 旧 document_sources.json 中的 URL 映射 (如有的话, 从项目读取)
def load_legacy_url_map():
    """从 app/document_sources.json 读取旧 URL 映射."""
    path = os.path.join(REPO, "app", "document_sources.json")
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        url_map = {}
        # document_sources.json 结构可能多样, 尝试提取 source_id → url
        sources = data.get("sources") or data.get("documents") or data
        if isinstance(sources, list):
            for s in sources:
                sid = s.get("id") or s.get("source_id")
                url = s.get("url") or s.get("workbook_url")
                if sid and url:
                    url_map[sid] = url
        elif isinstance(sources, dict):
            for sid, s in sources.items():
                if isinstance(s, dict):
                    url = s.get("url") or s.get("workbook_url")
                    if url:
                        url_map[sid] = url
        return url_map
    except Exception:
        return {}

def extract_document_id(url, provider=""):
    """从 URL 提取 provider_document_id."""
    if not url:
        return ""
    import re
    if "docs.qq.com" in url:
        m = re.search(r"/sheet/([A-Za-z0-9]+)", url)
        return m.group(1) if m else ""
    if "kdocs.cn" in url:
        m = re.search(r"/l/([A-Za-z0-9]+)", url)
        return m.group(1) if m else ""
    if "feishu.cn" in url:
        m = re.search(r"/(base|sheets)/([A-Za-z0-9]+)", url)
        return m.group(2) if m else ""
    m = re.search(r"/([A-Za-z0-9]{10,})(?:\?|$|#)", url)
    return m.group(1) if m else ""

def reconcile(manifest):
    """执行来源对账."""
    legacy_url_map = load_legacy_url_map()
    # 旧配置的 provider_document_id 集合
    legacy_doc_ids = {}
    for sid, info in LEGACY_CONFIG_SOURCES.items():
        url = legacy_url_map.get(sid, "")
        did = extract_document_id(url, info.get("provider",""))
        if did:
            legacy_doc_ids[did] = sid

    workbooks = manifest.get("workbooks") or []
    # 按去重后的 provider_document_id 分组 (处理 DUPLICATE_LINK)
    doc_id_to_workbooks = defaultdict(list)
    for wb in workbooks:
        did = wb.get("provider_document_id") or extract_document_id(wb.get("workbook_url",""), wb.get("provider",""))
        doc_id_to_workbooks[did].append(wb)

    results = []
    legacy_matched = set()
    for doc_id, wbs in doc_id_to_workbooks.items():
        wb = wbs[0]  # 取第一个作为代表
        provider = wb.get("provider", "")
        source_id = wb.get("source_id", "")
        workbook_url = wb.get("workbook_url", "")
        sheets = wb.get("sheets") or []

        # 判断 fetch_status
        all_blocked = all(
            (s.get("fetch_status") or "ok").strip().lower() in
            ("unavailable", "error", "blocked", "access_blocked", "timeout", "parser_failed")
            for s in sheets
        ) if sheets else False

        # 判断分类
        classification = ""
        if len(wbs) > 1:
            classification = "DUPLICATE_LINK"
        elif all_blocked:
            classification = "ACCESS_BLOCKED"
        elif doc_id in legacy_doc_ids:
            legacy_sid = legacy_doc_ids[doc_id]
            classification = "MATCHED_EXISTING"
            legacy_matched.add(legacy_sid)
            if not source_id:
                source_id = legacy_sid  # 复用旧 source_id
        else:
            classification = "NEW_SOURCE"

        results.append({
            "classification": classification,
            "provider": provider,
            "provider_document_id": doc_id,
            "source_id": source_id,
            "workbook_url": workbook_url,
            "sheet_count": len(sheets),
            "duplicate_link_count": len(wbs),
            "all_sheets_blocked": all_blocked,
            "sheets_summary": [
                {
                    "sheet_id": s.get("sheet_id") or s.get("tab_id",""),
                    "sheet_name": s.get("sheet_name",""),
                    "row_count": s.get("row_count",0),
                    "fetch_status": s.get("fetch_status","ok"),
                } for s in sheets
            ],
        })

    # CONFIGURED_NOT_OPEN: 旧配置中存在但不在当前10个打开文档中
    configured_not_open = []
    for sid in LEGACY_CONFIG_SOURCES:
        if sid not in legacy_matched:
            configured_not_open.append({
                "source_id": sid,
                "provider": LEGACY_CONFIG_SOURCES[sid]["provider"],
                "name": LEGACY_CONFIG_SOURCES[sid]["name"],
                "note": "旧配置存在但不在当前10个打开文档中, 本轮不得伪装成已更新",
            })

    # 统计
    stats = {
        "open_workbook_link_count": len(workbooks),
        "unique_workbook_count": len(doc_id_to_workbooks),
        "matched_existing": sum(1 for r in results if r["classification"] == "MATCHED_EXISTING"),
        "new_source": sum(1 for r in results if r["classification"] == "NEW_SOURCE"),
        "duplicate_link": sum(1 for r in results if r["classification"] == "DUPLICATE_LINK"),
        "access_blocked": sum(1 for r in results if r["classification"] == "ACCESS_BLOCKED"),
        "configured_not_open": len(configured_not_open),
    }
    stats["total_internal_sheet_count"] = sum(r["sheet_count"] for r in results)

    return {
        "reconciled_at": datetime.datetime.now().isoformat(),
        "stats": stats,
        "workbook_classifications": results,
        "configured_not_open": configured_not_open,
        "note": "不得提前认定新增来源一定是第11来源; 10个当前文档里可能是新增+替换, 也可能有重复链接",
    }

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True, help="WorkBuddy-A fresh manifest.json")
    args = ap.parse_args()

    if not os.path.isfile(args.manifest):
        print(f"FATAL: manifest not found: {args.manifest}")
        sys.exit(3)
    with open(args.manifest, "r", encoding="utf-8") as f:
        manifest = json.load(f)

    result = reconcile(manifest)

    out_json = os.path.join(REPO, "reports/phase1_source_reconciliation.json")
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    out_md = os.path.join(REPO, "reports/phase1_source_reconciliation.md")
    with open(out_md, "w", encoding="utf-8") as f:
        f.write("# Phase1 · 来源对账报告\n\n")
        f.write(f"- 对账时间: {result['reconciled_at']}\n")
        f.write(f"- {result['note']}\n\n")
        s = result["stats"]
        f.write("## 统计\n\n")
        f.write(f"- openWorkbookLinkCount: **{s['open_workbook_link_count']}**\n")
        f.write(f"- uniqueWorkbookCount: **{s['unique_workbook_count']}**\n")
        f.write(f"- totalInternalSheetCount: **{s['total_internal_sheet_count']}**\n")
        f.write(f"- MATCHED_EXISTING: **{s['matched_existing']}**\n")
        f.write(f"- NEW_SOURCE: **{s['new_source']}**\n")
        f.write(f"- DUPLICATE_LINK: **{s['duplicate_link']}**\n")
        f.write(f"- ACCESS_BLOCKED: **{s['access_blocked']}**\n")
        f.write(f"- CONFIGURED_NOT_OPEN: **{s['configured_not_open']}**\n\n")

        f.write("## 顶层文档分类\n\n")
        f.write("| 分类 | provider | provider_document_id | source_id | sheet数 | 重复链接 | 全blocked |\n")
        f.write("|---|---|---|---|---|---|---|\n")
        for r in result["workbook_classifications"]:
            f.write(f"| {r['classification']} | {r['provider']} | {r['provider_document_id']} | {r['source_id']} | {r['sheet_count']} | {r['duplicate_link_count']} | {r['all_sheets_blocked']} |\n")

        f.write("\n## CONFIGURED_NOT_OPEN (旧配置存在但不在当前10个打开文档中)\n\n")
        if result["configured_not_open"]:
            f.write("| source_id | provider | 名称 | 说明 |\n|---|---|---|---|\n")
            for c in result["configured_not_open"]:
                f.write(f"| {c['source_id']} | {c['provider']} | {c['name']} | {c['note']} |\n")
        else:
            f.write("- (无, 所有旧配置来源都在当前10个打开文档中)\n")

        f.write("\n## 各文档 Sheet 明细\n\n")
        for r in result["workbook_classifications"]:
            f.write(f"### {r['classification']}: {r['provider_document_id']} (source_id={r['source_id']})\n\n")
            if r["sheets_summary"]:
                f.write("| sheet_id | sheet_name | row_count | fetch_status |\n|---|---|---|---|\n")
                for s in r["sheets_summary"]:
                    f.write(f"| {s['sheet_id']} | {s['sheet_name']} | {s['row_count']} | {s['fetch_status']} |\n")
            else:
                f.write("- (无 Sheet)\n")
            f.write("\n")

        if s["new_source"] > 0:
            f.write("## NEW_SOURCE 处理建议\n\n")
            f.write("对每个 NEW_SOURCE, 在独立 worktree 准备 source registration 小提交:\n")
            f.write("- 稳定 source_id (如 td_<语义> / wps_<语义> / fs_<语义>)\n")
            f.write("- provider / provider_document_id / 文档名称\n")
            f.write("- 子 Sheet 映射规则\n")
            f.write("- 配置一致性测试\n")
            f.write("- **不得**修改公司治理/推荐/页面/Codex 收口逻辑\n\n")

    print(f"[reconcile] stats: {s}")
    print(f"[reconcile] JSON: {out_json}")
    print(f"[reconcile] MD: {out_md}")

if __name__ == "__main__":
    main()
