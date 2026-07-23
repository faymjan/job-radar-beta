# -*- coding: utf-8 -*-
"""job-radar-beta v4.1 · 基线导入 + 每日采集 / 差异 / 评分 / shadow 推送任务。

纪律(对应验收要求 #3/#4/#5/#6/#8):
- import_baseline: 一次性导入已验收的真实四来源合并去重池; 只建立基线, 不计入今日新增。
- collect(每日): 尝试读取四来源; 任一来源不可读(无登录态)→ 记录 unavailable 状态,
  绝不以合成数据回填, 绝不因此关闭已有岗位; 仅对成功读到的来源做差异与重评。
- 评分: 对所有已注册且有画像的用户重评(受版本缓存约束)。
- 推送: 保持 shadow —— 仅写审计日志, 不发送真实邮件/微信/短信。

入口:
  python job_radar.py import-baseline [--path POOL.json]   # 首次导入真实池
  python job_radar.py collect                              # 每日监控
"""
import json, os, hashlib, datetime

import config, store, scoring
from collectors import get_adapter, SourceUnavailable
from canonical import canonical_job_key, canonical_key_repr, source_job_key

TZ = datetime.timezone(datetime.timedelta(hours=8))

def pool_job_to_v4(j):
    """将真实池(pool_cleaned.json)的单条记录映射为 v4 jobs 表结构。

    去重键: 统一调用 canonical_job_key()(验收 #二), 与四个实时采集器共用同一套
    标准化与优先级, 保证「基线导入」与「实时快照」对同一个真实岗位得到完全一致
    的 job_id。source_job_key 不参与 job_id(仅用于出现轨迹)。
    """
    company = (j.get("company") or "").strip()
    position = (j.get("position") or "").strip()
    location = (j.get("location") or "").strip()
    batch = (j.get("batch") or "").strip()
    apply_url = (j.get("apply_url") or "").strip()
    jiebie = j.get("jiebie_years") or []
    deadline_raw = (j.get("deadline_raw") or "").strip()
    deadline_evidence = (j.get("deadline_evidence") or "").strip() or store.detect_rolling_evidence(deadline_raw)
    job_id = canonical_job_key(company=company, position=position, location=location,
                               jiebie_years=jiebie, batch=batch, apply_url=apply_url,
                               official_job_id=j.get("official_job_id", ""),
                               ats_id=j.get("ats_id", ""))
    return {
        "job_id": job_id,
        "job_key": canonical_key_repr(company=company, position=position, location=location,
                                      jiebie_years=jiebie, batch=batch, apply_url=apply_url,
                                      official_job_id=j.get("official_job_id", ""),
                                      ats_id=j.get("ats_id", "")),
        "company": company,
        "position": position,
        "location": location,
        "industry": (j.get("industry") or "").strip(),
        "company_nature": (j.get("company_nature") or j.get("nature") or "").strip(),
        "batch": batch,
        "jiebie_years": jiebie,
        "requirements": (j.get("requirements") or "").strip(),
        "apply_url": apply_url,
        # 截止字段: 交由 store.upsert_job 统一按 deadline_at/raw/evidence 重算, 不盲从上游 status
        "deadline_at": j.get("deadline_at") or "",
        "deadline_raw": deadline_raw,
        "deadline_evidence": deadline_evidence,
        "sources": j.get("src_list") or [],
    }

def load_baseline(path=None):
    """加载真实基线池文件, 过滤已移除(关闭/历史)岗位, 返回 v4 岗位字典列表。

    兼容两种输入:
    - 已映射的 baseline_jobs.json(自带 job_id/job_key/sources) → 直接采用, 不再重算去重键;
    - 原始池 pool_cleaned.json(含 key_str/key/src_list) → 经 pool_job_to_v4 映射。
    """
    path = path or config.BASELINE_PATH
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    raw = data.get("jobs", []) if isinstance(data, dict) else data
    out = []
    skipped = 0
    for j in raw:
        # 移除/历史岗位(因截止状态从推荐池移除)不进入活跃岗位表
        if j.get("removed_from_pool") is True:
            skipped += 1
            continue
        if j.get("job_id"):
            # 已是 v4 映射格式(baseline_jobs.json): 直接使用, 保留稳定去重键
            out.append(j)
        else:
            # 原始池格式: 需映射
            out.append(pool_job_to_v4(j))
    return out, skipped

def import_baseline(path=None):
    """导入真实基线池(只建基线, 不写今日新增)。返回 (new, unchanged, skipped)。
    来源状态置 baseline_loaded(绝不填充 last_success_at, 不显示「今日采集成功」)。
    """
    jobs, skipped = load_baseline(path)
    new_n, unchanged_n = store.import_baseline_jobs(jobs)
    # 数据质量标记 + 截止日期重算
    store.flag_web_clue_jobs()
    store.recompute_deadlines()
    # 记录各来源基线计数(诚实四态: baseline_loaded)
    for s in config.SOURCES:
        n = sum(1 for j in jobs if s["id"] in (j.get("sources") or []))
        store.set_source_baseline(s["id"], n, capability="client_sync")
        # 基线出现轨迹(active=1): 与实时快照共用同一稳定 key f"{source_id}:{job_id}"(验收 #四)
        for j in jobs:
            if s["id"] in (j.get("sources") or []):
                store.upsert_source_occurrence(s["id"], source_job_key(s["id"], j["job_id"]), j["job_id"])
    return new_n, unchanged_n, skipped

def collect(snapshot_tag=None):
    """每日采集监控: 读取全部登记来源 → 差异 → 全量重评 → shadow 推送。
    诚实状态机(验收 #一.2/#一.3/#一.5):
      - 来源可直读(客户端已同步真实快照) → live_ok + 记录出现轨迹
      - 来源不可读(无登录态/无导入文件) → unavailable, 绝不关岗
      - 解析异常 → error
    单一来源失败/消失不得关闭岗位; 仅在多来源联合证据下才可标记关闭。
    """
    snapshot_tag = snapshot_tag or ("snapshot_" + datetime.datetime.now(TZ).strftime("%Y%m%dT%H%M%S"))
    new_n = changed_n = 0
    mode = "deepseek" if config.DEEPSEEK_API_KEY else "rule"
    for s in config.SOURCES:
        try:
            adapter = get_adapter(s["id"])
            jobs = adapter.collect()   # 真实读取; 失败抛 SourceUnavailable/异常
        except SourceUnavailable as e:
            # 关键: 来源不可读 → 记录 unavailable, 不关闭岗位, 不回填合成数据
            store.set_source_status(s["id"], "unavailable", e.detail, job_count=None,
                                    success=False, capability="client_sync")
            store.audit(None, "system", "source_unavailable",
                        detail=f"source={s['id']} :: {e.detail}")
            continue
        except Exception as e:
            store.set_source_status(s["id"], "error", f"采集异常: {e}", success=False,
                                    capability="client_sync")
            store.audit(None, "system", "source_error",
                        detail=f"source={s['id']} :: {e}")
            continue
        # 成功读取 → 差异写入 + 出现轨迹(仅新/变更计为今日更新)
        seen_keys = set()
        for j in jobs:
            r = store.upsert_job(j)
            if r == "new": new_n += 1
            elif r == "changed": changed_n += 1
            # 统一出现轨迹 key(验收 #四): f"{source_id}:{job_id}", 与基线导入一致
            sk = source_job_key(s["id"], j["job_id"])
            store.upsert_source_occurrence(s["id"], sk, j["job_id"], snapshot_at=snapshot_tag)
            seen_keys.add(sk)
        # 本轮快照未出现的该来源岗位 → 标记出现轨迹 active=0(消失但不关岗)
        gone = store.deactivate_source_occurrences(s["id"], seen_keys)
        if gone:
            store.audit(None, "system", "source_job_gone",
                        detail=f"source={s['id']} 本轮快照消失 {len(gone)} 条(仅记录, 不关岗)")
        store.set_source_status(s["id"], "live_ok", f"实时快照采集 {len(jobs)} 条",
                                job_count=len(jobs), success=True, capability="client_sync",
                                snapshot_tag=snapshot_tag)

    # 数据质量标记 + 截止日期重算(每日)
    store.flag_web_clue_jobs()
    store.recompute_deadlines()

    # 评分所有已注册且有画像的用户(多用户重评)
    c = store.conn()
    users = c.execute("SELECT user_id FROM users WHERE account_status='active'").fetchall()
    c.close()
    scored_users = 0
    for u in users:
        uid = u["user_id"]
        if store.get_profile(uid) is None:
            continue
        _, _, m = scoring.rescore_user(uid)
        mode = m if m == "deepseek" else mode
        scored_users += 1
        store.audit(uid, "user", "shadow_push_daily", target_user_id=uid,
                    detail=f"今日新增{new_n}/变更{changed_n}岗位已生成推荐(影子推送,未真实发送)")

    store.record_daily_run(new_n, changed_n, scored_users, mode,
                           detail={"total_jobs": store.count_jobs(),
                                   "active_jobs": store.count_active_jobs(),
                                   "snapshot_tag": snapshot_tag})
    return {"new": new_n, "changed": changed_n, "scored_users": scored_users, "mode": mode}

# ============ 客户端同步处理(验收 #一.7 / #三 / #四) ============
# 允许的来源集合只来自服务端静态登记，不接受客户端自报的新来源。
ALLOWED_SOURCES = tuple(source["id"] for source in config.SOURCES)

# demo 标记(仅 TEST_MODE 闭环验证用; 生产环境禁止进入, 验收 #六)。
_DEMO_MARKERS = ("示例科技", "example.com/job/")

def _snapshot_has_demo(sources):
    """扫描快照判断是否含 demo 标记(内置样本公司名 / 占位 URL)。"""
    for spec in sources.values():
        if not isinstance(spec, dict):
            continue
        for j in (spec.get("jobs") or []):
            if not isinstance(j, dict):
                continue
            blob = (str(j.get("company", "")) + str(j.get("apply_url", ""))
                    + str(j.get("position", "")))
            if any(m in blob for m in _DEMO_MARKERS):
                return True
    return False

def _process_source_snapshot(sid, spec, snapshot_tag, suppress_deactivate=False, state_on_ok="live_ok"):
    """处理单个来源的快照条目。spec 为状态承载结构:
        {"status": "ok"|"unavailable"|"error", "error_code": str, "jobs": [...]}
    返回该来源本轮的 (new, changed, gone_count, action)。

    v4.2 reconcile(验收 #一.2): suppress_deactivate=True 时(首次对齐/稳定确认期)不调用
    deactivate_source_occurrences, 避免把基线/已建立轨迹错误标 gone(修 1226 inactive 问题)。
    诚实状态机(验收 #三):
      - status=="ok": jobs 非空 → 导入 + 出现轨迹; 空(基线曾有)→ empty_suspicious; 骤降 → quarantine
      - status in ("unavailable","error"): 仅记录状态, 绝不触碰 occurrence/active/live_ok
    """
    if sid not in ALLOWED_SOURCES:
        store.audit(None, "system", "source_rejected",
                    detail=f"未知来源被拒绝: {sid} (仅允许 {ALLOWED_SOURCES})")
        return 0, 0, 0, "rejected"
    if not isinstance(spec, dict):
        store.set_source_status(sid, "error", "快照条目格式错误(应为状态承载结构)",
                                success=False, capability="client_sync")
        return 0, 0, 0, "malformed"

    status = (spec.get("status") or "").strip().lower()
    jobs = spec.get("jobs") if isinstance(spec.get("jobs"), list) else []
    err_code = spec.get("error_code") or ""

    if status in ("unavailable", "error"):
        store.set_source_status(sid, status, f"{err_code}", success=False, capability="client_sync",
                                snapshot_tag=snapshot_tag)
        store.audit(None, "system", "source_" + status,
                    detail=f"source={sid} :: {err_code} (失败来源不更新出现轨迹/不标记 live_ok)")
        return 0, 0, 0, status

    if status != "ok":
        store.set_source_status(sid, "error", f"未知快照状态: {status!r}", success=False,
                                capability="client_sync")
        return 0, 0, 0, "unknown_status"

    baseline_cnt = store.count_source_occurrences(sid, active=True)
    new_n = changed_n = 0
    seen_keys = set()
    valid_jobs = 0
    for j in jobs:
        if not isinstance(j, dict) or not j.get("job_id"):
            continue
        valid_jobs += 1
        r = store.upsert_job(j, record_diff=True)
        if r == "new": new_n += 1
        elif r == "changed": changed_n += 1
        sk = source_job_key(sid, j["job_id"])
        store.upsert_source_occurrence(sid, sk, j["job_id"], snapshot_at=snapshot_tag)
        seen_keys.add(sk)

    if valid_jobs == 0 and baseline_cnt > 0:
        store.set_source_status(sid, "empty_suspicious",
                                f"状态 ok 但岗位为空(基线曾有 {baseline_cnt} 条); 已隔离, 未当作消失",
                                job_count=0, success=False, capability="client_sync",
                                snapshot_tag=snapshot_tag)
        store.audit(None, "system", "source_empty_suspicious",
                    detail=f"source={sid} status=ok 但 0 条(基线 {baseline_cnt}); 隔离, 未 deactivate")
        return new_n, changed_n, 0, "empty_suspicious"
    if baseline_cnt >= 10 and 0 < valid_jobs < baseline_cnt * 0.5:
        store.set_source_status(sid, "quarantine",
                                f"岗位数骤降 {valid_jobs}/{baseline_cnt}(<50%); 已隔离, 未当作消失",
                                job_count=valid_jobs, success=False, capability="client_sync",
                                snapshot_tag=snapshot_tag)
        store.audit(None, "system", "source_quarantine",
                    detail=f"source={sid} 骤降 {valid_jobs}/{baseline_cnt}; 隔离, 未 deactivate")
        return new_n, changed_n, 0, "quarantine"

    if suppress_deactivate:
        # reconcile/稳定确认期: 不 deactivate(不把基线/已建立轨迹标 gone), 不声称今日 live 成功
        store.set_source_status(sid, state_on_ok,
                                f"客户端快照 {valid_jobs} 条(对齐/稳定确认期, 未 deactivate, 不通知)",
                                job_count=valid_jobs, success=True, capability="client_sync",
                                snapshot_tag=snapshot_tag)
        return new_n, changed_n, 0, state_on_ok

    gone = store.deactivate_source_occurrences(sid, seen_keys)
    if gone:
        store.audit(None, "system", "source_job_gone",
                    detail=f"source={sid} 本轮快照消失 {len(gone)} 条(仅记录, 不关岗)")
    store.set_source_status(sid, "live_ok", f"客户端快照 {valid_jobs} 条",
                            job_count=valid_jobs, success=True, capability="client_sync",
                            snapshot_tag=snapshot_tag)
    return new_n, changed_n, len(gone), "live_ok"


def _classify_new_jobs(new_jobs, baseline_index):
    """分类首次对齐的新增岗位(验收 #一.2): 真正新增/字段解析改善/canonical ID漂移/历史岗位/重复岗位。
    baseline_index: store.get_jobs_index() 的输出。"""
    from canonical import norm_company, norm_position
    from store import classify_deadline, detect_rolling_evidence
    cats = {"truly_new": [], "field_parse_improvement": [], "canonical_id_drift": [],
            "historical": [], "duplicate": []}
    for j in new_jobs:
        jid = j.get("job_id")
        # 已截止 → 历史(不得因首次对齐成今日新增); 重算 deadline_status(snapshot 原始无此字段)
        dl_raw = (j.get("deadline_raw") or j.get("deadline_at") or "").strip()
        dl_ev = (j.get("deadline_evidence") or "").strip() or detect_rolling_evidence(dl_raw)
        st, _ = classify_deadline(j.get("deadline_at", ""), dl_raw, dl_ev)
        if st == "EXPIRED":
            cats["historical"].append(j); continue
        au = (j.get("apply_url") or "").strip().lower()
        if au and au in baseline_index["by_apply_url"]:
            cats["duplicate"].append(j); continue
        cp = norm_company(j.get("company", "")) + "|" + norm_position(j.get("position", ""))
        matches = baseline_index["by_cp"].get(cp, [])
        if matches:
            b = store.get_job_minimal(matches[0]) or {}
            if (j.get("apply_url") or "").strip() and not (b.get("apply_url") or "").strip():
                cats["field_parse_improvement"].append(j)
            else:
                cats["canonical_id_drift"].append(j)
            continue
        cats["truly_new"].append(j)
    return cats


def _build_reconcile_report(new_n, changed_n, cats, seen_sources, snapshot_tag):
    """构造首次真实快照对齐报告(验收 #一.2 交付 1/2)。"""
    def _sample(lst, n=3):
        out = []
        for j in lst[:n]:
            out.append({"job_id": j.get("job_id", "")[:24], "company": j.get("company", ""),
                        "position": (j.get("position", "") or "")[:30],
                        "apply_url": (j.get("apply_url", "") or "")[:60]})
        return out
    return {
        "snapshot_tag": snapshot_tag,
        "event": "live_baseline_established",
        "actual_new": new_n, "actual_changed": changed_n,
        "push_new": 0, "push_changed": 0,
        "classification": {k: {"count": len(v), "samples": _sample(v)} for k, v in cats.items()},
        "sources_seen": seen_sources,
        "note": "首次真实快照只对齐+审计, 不写今日新增/不通知用户; 连续稳定后才开启新增推送",
    }


SOURCE_PRIORITY = {
    "td1": 1, "td4": 2, "fs24": 3, "xiaolin": 4,
    "wps_summary": 5, "td_spring26": 6,
    "wps_foreign_june": 7, "wps_foreign_july": 8,
}
_MERGE_FIELDS = ("company", "position", "location", "industry", "batch", "jiebie_years",
                 "requirements", "apply_url", "apply_instruction", "notice_url",
                 "deadline_at", "deadline_raw", "deadline_evidence", "recruit_status")


def _merge_jobs_by_priority(source_jobs):
    """合并同 job_id 的多来源岗位(验收 #一.3): sources 集合并; 字段按来源优先级
    (td1>td4>fs24>xiaolin)取首个非空, 避免「最后写入者覆盖」与相同快照反复 changed 振荡。"""
    merged = {}
    for sid in sorted(source_jobs.keys(), key=lambda s: SOURCE_PRIORITY.get(s, 99)):
        for j in source_jobs[sid]:
            jid = j.get("job_id")
            if not jid:
                continue
            if jid not in merged:
                m = dict(j); m["sources"] = sorted(set(j.get("sources") or [sid]))
                merged[jid] = m
            else:
                m = merged[jid]
                m["sources"] = sorted(set(m.get("sources") or []) | set(j.get("sources") or [sid]))
                for f in _MERGE_FIELDS:
                    cur = m.get(f)
                    empty = (not cur) if not isinstance(cur, list) else (not cur)
                    if empty:
                        val = j.get(f)
                        if val and (not isinstance(val, str) or val.strip()):
                            m[f] = val
    return merged


def _finalize_ok_source(sid, valid_count, seen_keys, snapshot_tag, suppress_deactivate, state_on_ok):
    """ok 来源状态机: empty_suspicious / quarantine / (suppress→不 deactivate) / live_ok。返回 action。"""
    baseline_cnt = store.count_source_occurrences(sid, active=True)
    if valid_count == 0 and baseline_cnt > 0:
        store.set_source_status(sid, "empty_suspicious",
                                f"状态 ok 但岗位为空(基线曾有 {baseline_cnt} 条); 已隔离, 未当作消失",
                                job_count=0, success=False, capability="client_sync", snapshot_tag=snapshot_tag)
        store.audit(None, "system", "source_empty_suspicious",
                    detail=f"source={sid} status=ok 但 0 条(基线 {baseline_cnt}); 隔离, 未 deactivate")
        return "empty_suspicious"
    if baseline_cnt >= 10 and 0 < valid_count < baseline_cnt * 0.5:
        store.set_source_status(sid, "quarantine",
                                f"岗位数骤降 {valid_count}/{baseline_cnt}(<50%); 已隔离, 未当作消失",
                                job_count=valid_count, success=False, capability="client_sync", snapshot_tag=snapshot_tag)
        store.audit(None, "system", "source_quarantine",
                    detail=f"source={sid} 骤降 {valid_count}/{baseline_cnt}; 隔离, 未 deactivate")
        return "quarantine"
    if suppress_deactivate:
        store.set_source_status(sid, state_on_ok,
                                f"客户端快照 {valid_count} 条(对齐/稳定确认期, 未 deactivate, 不通知)",
                                job_count=valid_count, success=True, capability="client_sync", snapshot_tag=snapshot_tag)
        return state_on_ok
    gone = store.deactivate_source_occurrences(sid, seen_keys)
    if gone:
        store.audit(None, "system", "source_job_gone",
                    detail=f"source={sid} 本轮快照消失 {len(gone)} 条(仅记录, 不关岗)")
    store.set_source_status(sid, "live_ok", f"客户端快照 {valid_count} 条",
                            job_count=valid_count, success=True, capability="client_sync", snapshot_tag=snapshot_tag)
    return "live_ok"


def process_client_snapshot(path):
    """处理一份已暂存(atomic-rename 完成)的客户端快照。

    v4.2(验收 #一.2/#一.3): 首次真实快照建立 live baseline, 只对齐+审计, push_new=0/push_changed=0,
    分类新增, 不 deactivate; 多来源同岗位先按优先级合并再 upsert(避免最后写入者覆盖与相同快照反复
    changed 振荡); 连续稳定后才开启新增推送。
    返回 (new, changed, seen, event, push_new, push_changed, report)。
    """
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    sources = data.get("sources", {})
    if not isinstance(sources, dict):
        raise ValueError("快照 sources 必须为对象(状态承载结构)")
    if not config.TEST_MODE and _snapshot_has_demo(sources):
        store.audit(None, "system", "sync_demo_rejected",
                    detail="生产环境拒绝携带 demo 标记的快照(示例科技/example.com/job/)")
        raise ValueError("demo 标记数据禁止进入生产服务器")
    snapshot_tag = data.get("generated_at") or datetime.datetime.now(TZ).strftime("%Y%m%dT%H%M%S")

    established = store.get_meta("live_baseline_status") == "established"
    stable = int(store.get_meta("stable_snapshot_count") or 0)
    push_enabled = config.RECONCILE_MODE and established and stable >= config.STABLE_SNAPSHOTS_BEFORE_PUSH
    suppress_deactivate = config.RECONCILE_MODE and not push_enabled
    is_reconcile = config.RECONCILE_MODE and not established
    baseline_index = store.get_jobs_index() if is_reconcile else None

    seen_sources = []
    any_ok = False
    ok_source_jobs = {}     # sid -> list[job]
    ok_seen_keys = {}       # sid -> set(source_job_key)
    # Phase 1: 逐来源收集 + 出现轨迹(失败来源仅记录状态)
    for sid, spec in sources.items():
        if sid not in ALLOWED_SOURCES:
            store.audit(None, "system", "source_rejected", detail=f"未知来源被拒绝: {sid}")
            continue
        if not isinstance(spec, dict):
            store.set_source_status(sid, "error", "快照条目格式错误", success=False, capability="client_sync")
            seen_sources.append(sid); continue
        status = (spec.get("status") or "").strip().lower()
        if status in ("unavailable", "error"):
            err_code = spec.get("error_code") or ""
            store.set_source_status(sid, status, err_code, success=False, capability="client_sync", snapshot_tag=snapshot_tag)
            store.audit(None, "system", "source_" + status, detail=f"source={sid} :: {err_code}")
            seen_sources.append(sid); continue
        if status != "ok":
            store.set_source_status(sid, "error", f"未知快照状态: {status!r}", success=False, capability="client_sync")
            seen_sources.append(sid); continue
        jobs = [j for j in (spec.get("jobs") or []) if isinstance(j, dict) and j.get("job_id")]
        ok_source_jobs[sid] = jobs
        ok_seen_keys[sid] = set()
        for j in jobs:
            sk = source_job_key(sid, j["job_id"])
            store.upsert_source_occurrence(sid, sk, j["job_id"], snapshot_at=snapshot_tag)
            ok_seen_keys[sid].add(sk)
        seen_sources.append(sid)
        any_ok = True

    # Phase 2: 多来源同岗位按优先级合并 → upsert 共享 jobs(避免最后写入者覆盖/振荡)
    merged = _merge_jobs_by_priority(ok_source_jobs)
    new_n = changed_n = 0
    new_jobs_for_classify = []
    for jid, j in merged.items():
        r = store.upsert_job(j, record_diff=True)
        if r == "new":
            new_n += 1
            if is_reconcile and jid not in baseline_index["ids"]:
                new_jobs_for_classify.append(j)
        elif r == "changed":
            changed_n += 1

    # Phase 3: ok 来源状态机(空/骤降/suppress/live_ok + deactivate)
    state_on_ok = "live_baseline" if is_reconcile else "live_ok"
    for sid, jobs in ok_source_jobs.items():
        _finalize_ok_source(sid, len(jobs), ok_seen_keys[sid], snapshot_tag, suppress_deactivate, state_on_ok)

    store.flag_web_clue_jobs()
    store.recompute_deadlines()

    # 首次真实快照 reconcile: 只对齐+审计, 不通知
    if is_reconcile:
        cats = _classify_new_jobs(new_jobs_for_classify, baseline_index)
        report = _build_reconcile_report(new_n, changed_n, cats, seen_sources, snapshot_tag)
        try:
            os.makedirs(config.REPORTS_DIR, exist_ok=True)
            with open(os.path.join(config.REPORTS_DIR, f"reconcile_{snapshot_tag}.json"), "w", encoding="utf-8") as rf:
                json.dump(report, rf, ensure_ascii=False, indent=2)
        except Exception:
            pass
        store.audit(None, "system", "live_baseline_established",
                    detail=f"首次真实快照对齐: new={new_n} changed={changed_n}; "
                           f"分类={ {k: len(v) for k, v in cats.items()} }; push_new=0 push_changed=0(不通知)")
        store.set_meta("live_baseline_status", "established")
        store.set_meta("live_baseline_established_at", store.now_iso())
        store.set_meta("stable_snapshot_count", 0)
        return new_n, changed_n, seen_sources, "live_baseline_established", 0, 0, report

    # established 模式: 更新稳定计数 + push 门禁
    if new_n == 0 and changed_n == 0:
        store.set_meta("stable_snapshot_count", stable + 1)
    else:
        store.set_meta("stable_snapshot_count", 0)
    push_new = new_n if push_enabled else 0
    push_changed = changed_n if push_enabled else 0
    event = "processed" if any_ok else "processed_all_failed"
    if not any_ok:
        store.audit(None, "system", "sync_all_failed",
                    detail="所有来源均失败; 未标记 live_ok, 未 deactivate 任何出现轨迹")
    if push_enabled and (push_new or push_changed):
        store.audit(None, "system", "sync_push_enabled",
                    detail=f"已开启新增推送: push_new={push_new} push_changed={push_changed}")
    return new_n, changed_n, seen_sources, event, push_new, push_changed, None


def sync_cron():
    """服务端定时处理客户端快照(验收 #一.7 / v4.2 #一.2 reconcile)。

    - 有最近一次成功上传的快照 → 处理它(导入/差异/重算/reconcile), 处理后移入 processed/。
    - 无新快照 → 仅记录「无新客户端快照」事件, 绝不把旧快照当作今日实时成功重放。
    返回 dict(event, new, changed, push_new, push_changed, sources)。
    """
    path = store.latest_staged_snapshot()
    if not path:
        store.record_sync_run("no_new_snapshot", snapshot="", new_jobs=0, changed_jobs=0,
                              detail="无新客户端快照(服务器不会独立读取登录型来源, 也不重放旧快照)")
        store.audit(None, "system", "sync_cron_no_snapshot", detail="无新客户端快照")
        return {"event": "no_new_snapshot", "new": 0, "changed": 0, "push_new": 0, "push_changed": 0}
    new_n, changed_n, seen, event, push_new, push_changed, report = process_client_snapshot(path)
    fname = os.path.basename(path)
    store.mark_snapshot_processed(path)
    store.record_sync_run(event, snapshot=fname, new_jobs=new_n, changed_jobs=changed_n,
                          detail=f"处理客户端快照 {fname}; 来源={seen}; 事件={event}; push_new={push_new} push_changed={push_changed}")
    store.audit(None, "system", "sync_cron_processed",
                detail=f"snapshot={fname} new={new_n} changed={changed_n} push_new={push_new} push_changed={push_changed} sources={seen} event={event}")
    out = {"event": event, "new": new_n, "changed": changed_n,
           "push_new": push_new, "push_changed": push_changed, "sources": seen}
    if report is not None:
        out["classification"] = {k: v["count"] for k, v in report["classification"].items()}
    return out
