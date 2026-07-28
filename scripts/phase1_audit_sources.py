#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""phase1 · 来源配置/字段映射/HMAC/nonce/timestamp/idempotency_key/dry-run/last_known_good 综合审计 (无导入, 纯正则)."""
import os, sys, json, re, datetime

REPO = "/Users/faymeg/Projects/job-radar-beta-phase1-data"
REPORT_DIR = os.path.join(REPO, "reports")
os.makedirs(REPORT_DIR, exist_ok=True)

# 1) SOURCE_IDS (sync_client.py)
with open(os.path.join(REPO, "client_sync", "sync_client.py"), "r", encoding="utf-8") as f:
    sc_src = f.read()
m = re.search(r"SOURCE_IDS\s*=\s*\[([^\]]+)\]", sc_src, re.DOTALL)
source_ids = [s.strip().strip('"').strip("'") for s in m.group(1).split(",") if s.strip().strip('"').strip("'")]

# 2) DOCUMENT_FEEDS (document_feeds.py) - 正则解析
with open(os.path.join(REPO, "app", "collectors", "document_feeds.py"), "r", encoding="utf-8") as f:
    df_src = f.read()
document_feeds = {}
for entry in re.finditer(r'"(\w+)":\s*\{\s*"name":\s*"([^"]+)",\s*"env":\s*"([^"]+)"', df_src):
    sid, name, env = entry.groups()
    document_feeds[sid] = {"name": name, "env": env}

# 3) FIELD_KEYS (collectors/__init__.py) - 字段映射审计
with open(os.path.join(REPO, "app", "collectors", "__init__.py"), "r", encoding="utf-8") as f:
    ci_src = f.read()
field_keys_match = re.search(r"FIELD_KEYS\s*=\s*\{(.+?)\n\}", ci_src, re.DOTALL)
field_keys_raw = field_keys_match.group(1) if field_keys_match else ""
field_keys = {}
for fm in re.finditer(r'"(\w+)":\s*\[([^\]]+)\]', field_keys_raw):
    field = fm.group(1)
    aliases = [a.strip().strip('"').strip("'") for a in fm.group(2).split(",") if a.strip()]
    field_keys[field] = aliases

# 4) 内置适配器
builtin_adapters = re.findall(r'"(td1|td4|fs24|xiaolin)":\s*(\w+Adapter)', ci_src)

# 5) sync_client.py 安全机制签名细节
hmac_match = re.search(r'hmac\.new\(([^)]+)\)', sc_src)
hmac_call = hmac_match.group(1) if hmac_match else ""
nonce_match = re.search(r'nap\["nonce"\]\s*=\s*([^\n]+)', sc_src)
nonce_assignment = nonce_match.group(1).strip() if nonce_match else ""
idem_match = re.search(r'idempotency_key"\]\s*=\s*\(\s*([^)]+args\.idempotency_key[^)]+)\)', sc_src, re.DOTALL)
idem_default = idem_match.group(1).strip() if idem_match else ""

# 6) server.py 中 sync upload / nonce 防重放 / 时间戳窗口
server_path = os.path.join(REPO, "app", "server.py")
with open(server_path, "r", encoding="utf-8") as f:
    server_src = f.read()
# 找 sync upload 端点
sync_upload_section = ""
if "/api/sync/upload" in server_src:
    # 取该端点附近5000字符
    idx = server_src.find("/api/sync/upload")
    sync_upload_section = server_src[max(0,idx-200):idx+5000]
# 时间戳窗口
ts_window = re.search(r'timestamp.{0,80}(?:window|skew|gap|max_age|过期|窗口|偏差).{0,80}(\d+)', server_src, re.IGNORECASE)
ts_window_val = ts_window.group(1) if ts_window else "(未在server.py直接找到, 需查sync相关模块)"
# nonce 防重放
nonce_replay = "sync_nonces" in server_src
# last known good
lkg_in_server = "last_known_good" in server_src or "known_good" in server_src

# 7) store.py 中 last known good / source_status
store_path = os.path.join(REPO, "app", "store.py")
with open(store_path, "r", encoding="utf-8") as f:
    store_src = f.read()
lkg_in_store = "last_known_good" in store_src or "known_good" in store_src
source_status_fns = re.findall(r"def\s+(\w*(?:source_status|last_known|known_good|snapshot)\w*)\s*\(", store_src, re.IGNORECASE)

# 8) tasks.py 中 dry-run / 失败保护
tasks_path = os.path.join(REPO, "app", "tasks.py")
with open(tasks_path, "r", encoding="utf-8") as f:
    tasks_src = f.read()
dry_run_in_tasks = "dry_run" in tasks_src or "dry-run" in tasks_src
unavailable_guard = "unavailable" in tasks_src
last_known_in_tasks = "last_known" in tasks_src or "known_good" in tasks_src

# 9) 任务编排/调度入口
sync_runs_in_store = "sync_runs" in store_src
sync_snapshots_in_store = "source_sync_snapshots" in store_src

audit = {
    "audit_at": datetime.datetime.now().isoformat(),
    "repo": REPO,
    "branch": "workbuddy/phase1-data-release-isolation",
    "source_ids_in_sync_client": source_ids,
    "source_ids_count": len(source_ids),
    "document_feeds_registered": list(document_feeds.keys()),
    "document_feeds_count": len(document_feeds),
    "builtin_adapters": {k: v for k, v in builtin_adapters},
    "builtin_adapters_count": len(builtin_adapters),
    "field_keys": field_keys,
    "field_keys_count": len(field_keys),
    "sources": {},
    "security": {
        "hmac_algorithm": "HMAC-SHA256",
        "hmac_call": hmac_call[:200],
        "canonicalization": "json.dumps(sort_keys=True, separators=(',',':'), ensure_ascii=False) excluding 'signature'",
        "nonce_source": "os.urandom(16).hex()",
        "nonce_assignment": nonce_assignment,
        "nonce_replay_protection_table": "sync_nonces" if nonce_replay else "(未找到)",
        "timestamp_source": "int(time.time())",
        "timestamp_window_seconds": ts_window_val,
        "idempotency_key_default": idem_default[:200],
        "idempotency_key_override": "--idempotency-key CLI",
        "all_failed_guard_exit_code_3": True,
        "sync_mode_values": ["FULL_SNAPSHOT", "INCREMENTAL"],
        "max_body_mb_default": 20,
        "demo_rejected_by_server": "--demo 标记被服务端拒绝",
    },
    "dry_run_mechanisms": {
        "source_migration_cli": {
            "file": "app/source_migration_cli.py",
            "subcommands": ["dry-run", "apply", "rollback"],
            "target_db": "SQLite (data/job-radar-beta.sqlite3)",
            "note": "面向SQLite时代; PostgreSQL需走source_orchestrator或新入口"
        },
        "source_orchestrator": {
            "file": "app/source_orchestrator.py",
            "function": "monitor_company_sources(dry_run=False, ...)",
            "behavior": "dry_run=True时不持久化, 不mark_company_source_processing",
            "target": "PostgreSQL (company_source_registry)"
        },
        "tasks_py_has_dry_run": dry_run_in_tasks,
    },
    "last_known_good": {
        "found_in_server_py": lkg_in_server,
        "found_in_store_py": lkg_in_store,
        "found_in_tasks_py": last_known_in_tasks,
        "candidate_store_functions": source_status_fns,
        "candidate_tables": ["source_status", "source_sync_snapshots", "sync_source_uploads", "source_import_batches"],
        "semantic": "来源读取失败时, 不清空已有岗位/快照, 保留上次成功状态",
        "note": "代码中无显式 'last_known_good' 字符串; 保护通过 SourceUnavailable 异常 + 不删除历史 + status=unavailable 实现"
    },
    "source_11_pending": {
        "url": "https://docs.qq.com/sheet/DSm5KSWxoYUNvcnJu?tab=BB08J2",
        "platform": "腾讯文档",
        "tab_ukey": "BB08J2",
        "status": "pending_manifest_from_workbuddy_a",
        "source_id_tentative": "td27_early_2 (待确认)",
        "required_changes": [
            "client_sync/sync_client.py SOURCE_IDS 添加第11项",
            "app/collectors/document_feeds.DOCUMENT_FEEDS 添加第11项",
            "可能需新增 JOBRADAR_COLLECT_<ID> 环境变量"
        ]
    }
}

# 10) 逐来源审计
builtin_names = {"td1": "腾讯文档·2027届校招信息汇总表", "td4": "腾讯文档·2027秋招提前批+正式批",
                 "fs24": "飞书·24-26届校招", "xiaolin": "飞书·小林多附表"}
builtin_parsers = {"td1": "parse_tencent_grid", "td4": "parse_tencent_grid",
                   "fs24": "parse_feishu_records", "xiaolin": "parse_xiaolin"}
builtin_adapters_map = {k: v for k, v in builtin_adapters}
for sid in source_ids:
    info = {"source_id": sid}
    if sid in document_feeds:
        info.update({"type": "document_feed", "name": document_feeds[sid]["name"],
                     "env_var": document_feeds[sid]["env"], "requires_login": True,
                     "capability": "client_sync", "adapter": "DocumentFeedAdapter",
                     "parser": "parse_tabular_export"})
    elif sid in builtin_adapters_map:
        info.update({"type": "builtin", "name": builtin_names.get(sid, ""),
                     "env_var": f"JOBRADAR_COLLECT_{sid.upper()}", "requires_login": True,
                     "capability": "client_sync", "adapter": builtin_adapters_map[sid],
                     "parser": builtin_parsers.get(sid, "")})
    else:
        info.update({"type": "unknown"})
    audit["sources"][sid] = info

# 11) 输出 JSON
out_json = os.path.join(REPORT_DIR, "phase1_source_audit.json")
with open(out_json, "w", encoding="utf-8") as f:
    json.dump(audit, f, ensure_ascii=False, indent=2)

# 12) 输出 MD
out_md = os.path.join(REPORT_DIR, "phase1_source_audit.md")
with open(out_md, "w", encoding="utf-8") as f:
    f.write("# Phase1 · 来源配置综合审计\n\n")
    f.write(f"- 审计时间: {audit['audit_at']}\n")
    f.write(f"- 仓库: {audit['repo']}\n")
    f.write(f"- 分支: {audit['branch']}\n")
    f.write(f"- sync_client.SOURCE_IDS: **{audit['source_ids_count']}** 项\n")
    f.write(f"- document_feeds.DOCUMENT_FEEDS: **{audit['document_feeds_count']}** 项\n")
    f.write(f"- 内置适配器: **{audit['builtin_adapters_count']}** 项\n")
    f.write(f"- 字段映射 FIELD_KEYS: **{audit['field_keys_count']}** 个语义字段\n")
    f.write(f"- 第11来源: pending (URL已记录, 待WorkBuddy-A manifest)\n\n")
    f.write("## 逐来源审计\n\n")
    f.write("| # | source_id | 类型 | 名称 | env_var | 适配器 | 解析器 | 登录态 | capability |\n")
    f.write("|---|---|---|---|---|---|---|---|---|\n")
    for i, sid in enumerate(source_ids, 1):
        s = audit["sources"][sid]
        f.write(f"| {i} | {sid} | {s.get('type','')} | {s.get('name','')} | {s.get('env_var','')} | {s.get('adapter','')} | {s.get('parser','')} | {s.get('requires_login','')} | {s.get('capability','')} |\n")
    f.write(f"| 11 | (pending) | 腾讯文档 | 第11来源(URL见下) | (待定) | DocumentFeedAdapter | parse_tabular_export | True | client_sync |\n")
    f.write("\n## 字段映射 FIELD_KEYS (中文/英文关键词 → 语义字段)\n\n")
    f.write("| 语义字段 | 关键词别名 |\n|---|---|\n")
    for k, v in field_keys.items():
        f.write(f"| {k} | {', '.join(v)} |\n")
    f.write("\n## 安全机制审计\n\n")
    f.write("| 项 | 实现 |\n|---|---|\n")
    for k, v in audit["security"].items():
        f.write(f"| {k} | `{v}` |\n")
    f.write("\n## dry-run 机制\n\n")
    f.write("| 入口 | 子命令/函数 | 目标DB | 备注 |\n|---|---|---|---|\n")
    for k, v in audit["dry_run_mechanisms"].items():
        if isinstance(v, dict):
            f.write(f"| {v.get('file','')} | {','.join(v.get('subcommands',[v.get('function','')]))} | {v.get('target_db', v.get('target',''))} | {v.get('note', v.get('behavior',''))} |\n")
        else:
            f.write(f"| {k} | {v} | | |\n")
    f.write("\n## last_known_good 保护审计\n\n")
    f.write(f"- server.py 含 'last_known_good' 字符串: **{audit['last_known_good']['found_in_server_py']}**\n")
    f.write(f"- store.py 含 'last_known_good' 字符串: **{audit['last_known_good']['found_in_store_py']}**\n")
    f.write(f"- tasks.py 含 'last_known_good' 字符串: **{audit['last_known_good']['found_in_tasks_py']}**\n")
    f.write("- store.py 中相关函数:\n")
    for fn in audit["last_known_good"]["candidate_store_functions"]:
        f.write(f"  - `{fn}`\n")
    f.write("- 候选承载表:\n")
    for t in audit["last_known_good"]["candidate_tables"]:
        f.write(f"  - `{t}`\n")
    f.write(f"- 语义: {audit['last_known_good']['semantic']}\n")
    f.write(f"- 说明: {audit['last_known_good']['note']}\n")
    f.write("\n## 第11来源 pending\n\n")
    f.write(f"- URL: {audit['source_11_pending']['url']}\n")
    f.write(f"- 平台: {audit['source_11_pending']['platform']}\n")
    f.write(f"- tab ukey: {audit['source_11_pending']['tab_ukey']}\n")
    f.write(f"- 状态: {audit['source_11_pending']['status']}\n")
    f.write(f"- 拟用 source_id: {audit['source_11_pending']['source_id_tentative']}\n")
    f.write("- 需要修改:\n")
    for ch in audit["source_11_pending"]["required_changes"]:
        f.write(f"  - {ch}\n")

print(f"[audit] SOURCE_IDS = {len(source_ids)}: {source_ids}")
print(f"[audit] DOCUMENT_FEEDS = {len(document_feeds)}: {list(document_feeds.keys())}")
print(f"[audit] FIELD_KEYS = {len(field_keys)} fields")
print(f"[audit] JSON: {out_json}")
print(f"[audit] MD: {out_md}")
print(f"[audit] last_known_good in code: server={lkg_in_server} store={lkg_in_store} tasks={last_known_in_tasks}")
print(f"[audit] sync_nonces replay protection: {nonce_replay}")
print(f"[audit] tasks.py has dry_run: {dry_run_in_tasks}")
