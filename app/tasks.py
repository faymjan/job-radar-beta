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
import csv, io, json, os, hashlib, datetime, threading

import config, store, scoring
from collectors import get_adapter, SourceParseError, SourceUnavailable
from canonical import canonical_job_key, canonical_key_repr, source_job_key

TZ = datetime.timezone(datetime.timedelta(hours=8))
_SNAPSHOT_FINALIZE_LOCK = threading.Lock()


def normalize_openings_after_ingest(actor_user_id=None):
    """Refresh the public opening index after a successful source snapshot.

    Deterministic candidates are published only when their title is an exact
    source span and the single-position boundary passes the second validator.
    Ambiguous or duplicate candidates remain internal for review.
    """
    generated = store.ensure_opening_candidates()
    released = store.verify_deterministic_openings()
    if generated.get("newCandidates") or released.get("verified") or released.get("structured"):
        store.audit(
            actor_user_id, "superadmin" if actor_user_id else "system",
            "source_openings_normalized",
            detail=(
                f"generated={generated.get('newCandidates', 0)} "
                f"verified={released.get('verified', 0)} "
                f"structured={released.get('structured', 0)} "
                f"held_duplicates={released.get('duplicateHeldForReview', 0)}"
            ),
        )
    return {"generated": generated, "released": released}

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
    # Build the static baseline with the same source-priority merge used by
    # live snapshots.  A legacy pool can contain one shared job id repeated
    # with richer fields from different sources; importing rows in file order
    # would make the first live sync look like hundreds of false changes.
    by_source = {sid: [] for sid in SOURCE_PRIORITY}
    unscoped = []
    for job in jobs:
        sources = [sid for sid in (job.get("sources") or []) if sid in by_source]
        if sources:
            for sid in sources:
                by_source[sid].append(dict(job))
        else:
            unscoped.append(dict(job))
    merged_jobs = list(_merge_jobs_by_priority(by_source).values()) + unscoped
    new_n, unchanged_n = store.import_baseline_jobs(merged_jobs)
    # 数据质量标记 + 截止日期重算
    store.flag_web_clue_jobs()
    store.recompute_deadlines()
    _import_baseline_source_occurrences(merged_jobs)
    return new_n, unchanged_n, skipped


def _import_baseline_source_occurrences(merged_jobs):
    """Atomically record source status and occurrence rows for a baseline."""
    occurrence_connection = store.conn()
    try:
        for s in config.SOURCES:
            n = sum(1 for j in merged_jobs if s["id"] in (j.get("sources") or []))
            store.set_source_baseline(
                s["id"], n, capability="client_sync",
                connection=occurrence_connection)
            # 基线出现轨迹(active=1): 与实时快照共用同一稳定 key f"{source_id}:{job_id}"(验收 #四)
            for j in merged_jobs:
                if s["id"] in (j.get("sources") or []):
                    store.upsert_source_occurrence(
                        s["id"], source_job_key(s["id"], j["job_id"]),
                        j["job_id"], connection=occurrence_connection)
        occurrence_connection.commit()
    except Exception:
        occurrence_connection.rollback()
        raise
    finally:
        occurrence_connection.close()

def parse_authorized_source_export(source_id, raw_bytes, filename=""):
    """Parse one superadmin-uploaded, user-authorized table export.

    The upload is an explicit replacement for a browser-only source snapshot,
    never a credential hand-off.  Only structured rows move into the database;
    the original export is not retained.  JSON/XLSX/CSV all route through the
    same vetted table parser used by the local snapshot client.
    """
    if source_id not in ALLOWED_SOURCES:
        raise ValueError("unknown_source")
    if not isinstance(raw_bytes, (bytes, bytearray)) or not raw_bytes:
        raise ValueError("empty_export")
    name = str(filename or "").lower()
    from collectors import parse_tabular_export, parse_xlsx_export, parse_xiaolin
    if name.endswith(".xlsx") or raw_bytes[:4] == b"PK\x03\x04":
        payload = parse_xlsx_export(raw_bytes)
    else:
        try:
            text = raw_bytes.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ValueError("unsupported_export_encoding") from exc
        if name.endswith(".csv"):
            payload = {"rows": list(csv.reader(io.StringIO(text)))}
        else:
            try:
                payload = json.loads(text)
            except ValueError as exc:
                raise ValueError("invalid_export_json") from exc
    # 小林历史导出有自己的多附表/IN_POOL envelope.  The generic parser
    # correctly handles all other source formats, including WPS/Tencent XLSX.
    if source_id == "xiaolin" and isinstance(payload, dict) and (
            isinstance(payload.get("inpool"), list) or isinstance(payload.get("all_rows"), list)):
        return parse_xiaolin(payload, source_id)
    return parse_tabular_export(payload, source_id)

def import_authorized_source_jobs(source_id, jobs, actor_user_id=None, origin="cloud",
                                  normalize_openings=True, source_filename="",
                                  raw_record_count=None, source_metadata=None,
                                  absence_eligible=False, import_batch_id=None,
                                  imported_at=None):
    """Import normalized jobs from one authorized source through the durable pipeline."""
    if source_id not in ALLOWED_SOURCES:
        raise ValueError("unknown_source")
    if not isinstance(jobs, list):
        raise ValueError("invalid_source_jobs")
    snapshot_tag = (
        str(origin or "cloud").replace(" ", "_")[:24] + "_"
        + datetime.datetime.now(TZ).strftime("%Y%m%dT%H%M%S%f")
    )
    import_batch_id = str(import_batch_id or f"{source_id}:{snapshot_tag}").strip()
    if not import_batch_id.startswith(f"{source_id}:"):
        raise ValueError("invalid_import_batch_id")
    imported_at = str(imported_at or store.now_iso()).strip()
    effective_filename = (
        str(source_filename or "").strip()
        or f"{source_id}-{str(origin or 'cloud').strip() or 'cloud'}")
    transaction = store.conn()
    new_n = changed_n = 0
    seen_keys = set()
    try:
        if transaction.backend == "sqlite":
            transaction.execute("BEGIN IMMEDIATE")
        else:
            transaction.advisory_xact_lock("source_monitor_publish", source_id)
        baseline_count = store.count_source_occurrences(
            source_id, active=True, connection=transaction)
        store.record_source_import_batch(
            source_id, import_batch_id, effective_filename, origin,
            len(jobs) if raw_record_count is None else raw_record_count, len(jobs),
            imported_at=imported_at,
            metadata={"actorUserId": actor_user_id or "", **(source_metadata or {})},
            connection=transaction,
        )
        for row_number, job in enumerate(jobs, start=1):
            source_record = {
                **job,
                "_import_batch_id": import_batch_id,
                "_source_filename": effective_filename,
                "_source_row_number": row_number,
                "_imported_at": imported_at,
                "_provenance_quality": "captured",
            }
            result = store.upsert_job(
                job, record_diff=True,
                source_records={source_id: source_record},
                connection=transaction)
            if result == "new":
                new_n += 1
            elif result == "changed":
                changed_n += 1
            stable_key = str(job.get("source_record_key") or "").strip()
            key = (f"{source_id}:{stable_key}" if stable_key
                   else source_job_key(source_id, job["job_id"]))
            store.upsert_source_occurrence(
                source_id, key, job["job_id"], snapshot_at=snapshot_tag,
                connection=transaction)
            seen_keys.add(key)
        state = _finalize_ok_source(
            source_id, len(jobs), seen_keys, snapshot_tag,
            suppress_deactivate=False, state_on_ok="live_ok",
            absence_eligible=absence_eligible,
            absence_reasons=(() if absence_eligible else
                             ("monitor_lkg_protection",)),
            baseline_count=baseline_count, connection=transaction)
        if new_n or changed_n:
            store.bump_catalog_data_generation(transaction)
        store.audit(
            actor_user_id, "superadmin", "source_export_import",
            detail=(f"source={source_id} origin={origin} rows={len(jobs)} "
                    f"new={new_n} changed={changed_n} state={state}"),
            connection=transaction)
        transaction.commit()
    except Exception:
        transaction.rollback()
        raise
    finally:
        transaction.close()

    # Derived global views run only after the serving batch commits. A failure
    # here cannot leave a partially published source batch.
    post_publish_errors = []
    for name, operation in (
        ("quality", store.flag_web_clue_jobs),
        ("deadlines", store.recompute_deadlines),
    ):
        try:
            operation()
        except Exception as exc:
            post_publish_errors.append(f"{name}:{type(exc).__name__}")
    openings = None
    if normalize_openings:
        try:
            openings = normalize_openings_after_ingest(actor_user_id)
        except Exception as exc:
            post_publish_errors.append(f"openings:{type(exc).__name__}")
    source_assets = None
    try:
        import source_registry
        source_assets = source_registry.discover_from_existing_jobs()
    except Exception as exc:
        post_publish_errors.append(f"source_assets:{type(exc).__name__}")
    return {
        "sourceId": source_id,
        "rows": len(jobs),
        "new": new_n,
        "changed": changed_n,
        "state": state,
        "snapshotTag": snapshot_tag,
        "importBatchId": import_batch_id,
        "openings": openings,
        "sourceAssets": source_assets.get("assets") if source_assets else None,
        "postPublishErrors": post_publish_errors,
    }


def import_authorized_source_payload(source_id, payload, actor_user_id=None, origin="cloud",
                                     normalize_openings=True):
    """Parse one in-memory authorized browser capture and import it."""
    from collectors import parse_company_leads, parse_tabular_export
    try:
        jobs = parse_tabular_export(payload, source_id)
    except SourceParseError:
        leads = parse_company_leads(payload, source_id)
        snapshot_tag = (
            str(origin or "cloud").replace(" ", "_")[:24] + "_"
            + datetime.datetime.now(TZ).strftime("%Y%m%dT%H%M%S")
        )
        result = store.upsert_source_company_leads(source_id, leads)
        store.set_source_status(
            source_id, "live_ok",
            f"结构化公司级招聘线索 {result['rows']} 条；未伪造岗位",
            job_count=0, success=True, capability=str(origin or "cloud"),
            snapshot_tag=snapshot_tag,
            last_successful_snapshot_at=store.now_iso(),
        )
        assets = store.refresh_company_source_assets()
        store.audit(
            actor_user_id, "superadmin" if actor_user_id else "system",
            "source_company_leads_import",
            detail=(
                f"source={source_id} origin={origin} rows={result['rows']} "
                f"new={result['new']} changed={result['changed']}"
            ),
        )
        return {
            "sourceId": source_id,
            **result,
            "state": "live_ok",
            "snapshotTag": snapshot_tag,
            "kind": "company_leads",
            "openings": None,
            "sourceAssets": assets,
        }
    return import_authorized_source_jobs(
        source_id, jobs, actor_user_id=actor_user_id, origin=origin,
        normalize_openings=normalize_openings,
        source_filename=f"{source_id}-{origin}")


def import_authorized_source_export(source_id, raw_bytes, filename="", actor_user_id=None,
                                    *, discovery_complete=False,
                                    sheet_id="manual-upload", sheet_name=""):
    """Import an explicit authorized export as a real source snapshot.

    The operation is source-scoped: it updates rows present in the export,
    records disappeared occurrences only after the normal empty/volume-drop
    safeguards, and never deletes historical jobs or evidence from another
    source.  It gives the four currently-empty registered sources a safe route
    into the same durable incremental monitoring pipeline.
    """
    jobs = parse_authorized_source_export(source_id, raw_bytes, filename)
    import source_monitor
    return source_monitor.monitor_manual_jobs(
        source_id, jobs, filename or f"{source_id}-manual-export",
        hashlib.sha256(raw_bytes).hexdigest(), actor_user_id=actor_user_id,
        discovery_complete=discovery_complete, sheet_id=sheet_id,
        sheet_name=sheet_name)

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
        import_batch_id = f"{s['id']}:{snapshot_tag}"
        imported_at = store.now_iso()
        source_filename = f"{s['id']}-collector"
        store.record_source_import_batch(
            s["id"], import_batch_id, source_filename, "server_collector",
            len(jobs), len(jobs), imported_at=imported_at)
        for row_number, j in enumerate(jobs, start=1):
            source_record = {
                **j,
                "_import_batch_id": import_batch_id,
                "_source_filename": source_filename,
                "_source_row_number": row_number,
                "_imported_at": imported_at,
                "_provenance_quality": "captured",
            }
            r = store.upsert_job(
                j, source_records={s["id"]: source_record})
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
    normalize_openings_after_ingest()
    import source_registry
    source_registry.discover_from_existing_jobs()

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
SOURCE_CONFIG = {source["id"]: source for source in config.SOURCES}


def source_snapshot_absence_eligibility(source_id, spec, sync_mode="FULL_SNAPSHOT"):
    """Return whether this signed source snapshot may advance absence streaks."""
    spec = spec if isinstance(spec, dict) else {}
    source = SOURCE_CONFIG.get(source_id) or {}
    reasons = []
    if str(sync_mode or "").upper() != "FULL_SNAPSHOT":
        reasons.append("NOT_FULL_SNAPSHOT")
    if str(spec.get("status") or "").strip().lower() != "complete_success":
        reasons.append("SYNC_NOT_COMPLETE_SUCCESS")
    if spec.get("is_complete") is not True:
        reasons.append("COMPLETENESS_NOT_PROVEN")
    if spec.get("schema_parse_success") is not True:
        reasons.append("SCHEMA_PARSE_NOT_PROVEN")
    if spec.get("row_count_valid") is not True:
        reasons.append("ROW_COUNT_NOT_VALIDATED")
    if source.get("requires_login") and spec.get("authorization_valid") is not True:
        reasons.append("AUTHORIZATION_NOT_PROVEN")
    if source_id not in config.SOURCE_ABSENCE_MEANS_INACTIVE:
        reasons.append("ABSENCE_SEMANTICS_NOT_ALLOWED")
    return not reasons, reasons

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

def _process_source_snapshot(sid, spec, snapshot_tag, suppress_deactivate=False,
                             state_on_ok="live_ok", sync_mode="FULL_SNAPSHOT"):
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

    if status not in ("ok", "complete_success"):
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
    minimum_count = baseline_cnt * (1.0 - config.SOURCE_DROP_REVIEW_RATIO)
    if baseline_cnt >= 10 and 0 < valid_jobs < minimum_count:
        store.set_source_status(sid, "quarantine",
                                f"岗位数骤降 {valid_jobs}/{baseline_cnt}; 已隔离, 未当作消失",
                                job_count=valid_jobs, success=False, capability="client_sync",
                                snapshot_tag=snapshot_tag)
        store.audit(None, "system", "source_quarantine",
                    detail=f"source={sid} 骤降 {valid_jobs}/{baseline_cnt}; 隔离, 未 deactivate")
        return new_n, changed_n, 0, "quarantine"

    absence_eligible, absence_reasons = source_snapshot_absence_eligibility(
        sid, spec, sync_mode)
    if suppress_deactivate or not absence_eligible:
        # reconcile/稳定确认期: 不 deactivate(不把基线/已建立轨迹标 gone), 不声称今日 live 成功
        store.set_source_status(sid, state_on_ok,
                                f"客户端快照 {valid_jobs} 条(缺失判断受保护: "
                                f"{','.join(absence_reasons) or '稳定确认期'}; 未 deactivate)",
                                job_count=valid_jobs, success=True, capability="client_sync",
                                snapshot_tag=snapshot_tag)
        return new_n, changed_n, 0, state_on_ok

    lifecycle = store.reconcile_source_occurrence_absences(
        sid, seen_keys, snapshot_id=snapshot_tag)
    gone = lifecycle["deactivated"]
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
    "fs27_early": 9, "td27_delivery": 10,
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


def _resolve_snapshot_canonical_groups(nodes, connection):
    """Resolve high-confidence duplicate groups before any occurrence is written.

    Database matches and previously persisted source identities are anchors.
    Unanchored records sharing an existing automatic-match signal use a
    deterministic representative. Conflicting anchors are never force-merged.
    """
    parent = list(range(len(nodes)))
    root_sources = [{node["source_id"]} for node in nodes]
    signals = {}

    def find(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(left, right):
        left_root, right_root = find(left), find(right)
        if left_root == right_root:
            return True
        # A source can legitimately contain two similar positions. Never let a
        # cross-source bridge force those records into one canonical identity.
        if root_sources[left_root] & root_sources[right_root]:
            return False
        parent[right_root] = left_root
        root_sources[left_root].update(root_sources[right_root])
        return True

    for index, node in enumerate(nodes):
        node["match_keys"] = store.canonical_high_confidence_keys(
            node["display_job"])
        for signal in node["match_keys"]:
            candidates_by_source = signals.setdefault(signal, {})
            for candidate_source, candidate in candidates_by_source.items():
                if candidate_source != node["source_id"]:
                    union(index, candidate)
            # One deterministic representative per source bounds matching by
            # the number of sources, not by the number of snapshot rows.
            candidates_by_source.setdefault(node["source_id"], index)

    groups = {}
    for index in range(len(nodes)):
        groups.setdefault(find(index), []).append(index)
    for members in groups.values():
        anchors = {
            nodes[index]["actual_job_id"] for index in members
            if nodes[index]["identity_anchor"]
        }
        if len(anchors) > 1:
            # Existing distinct canonical identities win over heuristic batch
            # grouping. This keeps POSSIBLE_MATCH records independently visible.
            continue
        if anchors:
            target = next(iter(anchors))
        else:
            representative = min(
                members,
                key=lambda index: (
                    SOURCE_PRIORITY.get(nodes[index]["source_id"], 99),
                    nodes[index]["row_number"],
                    nodes[index]["source_record_key"],
                ),
            )
            target = nodes[representative]["actual_job_id"]
        group_signals = sorted({
            signal for index in members for signal in nodes[index]["match_keys"]
        })
        signal = group_signals[0] if group_signals else ("BATCH_IDENTITY",)
        for index in members:
            node = nodes[index]
            if node["identity_anchor"] or node["actual_job_id"] == target:
                continue
            node["actual_job_id"] = target
            node["match_type"] = "HIGH_CONFIDENCE"
            node["match_confidence"] = 0.96
            store.record_batch_canonical_match(
                node["source_id"], node["source_record_key"],
                node["incoming_job_id"], target, signal,
                connection=connection)


def _finalize_ok_source(sid, valid_count, seen_keys, snapshot_tag,
                        suppress_deactivate, state_on_ok,
                        absence_eligible=False, absence_reasons=(),
                        baseline_count=None, connection=None):
    """ok 来源状态机: empty_suspicious / quarantine / (suppress→不 deactivate) / live_ok。返回 action。"""
    baseline_cnt = (
        store.count_source_occurrences(sid, active=True, connection=connection)
        if baseline_count is None else max(0, int(baseline_count))
    )
    if valid_count == 0 and baseline_cnt > 0:
        store.set_source_status(sid, "empty_suspicious",
                                f"状态 ok 但岗位为空(基线曾有 {baseline_cnt} 条); 已隔离, 未当作消失",
                                job_count=0, success=False, capability="client_sync",
                                snapshot_tag=snapshot_tag, connection=connection)
        store.audit(None, "system", "source_empty_suspicious",
                    detail=f"source={sid} status=ok 但 0 条(基线 {baseline_cnt}); 隔离, 未 deactivate",
                    connection=connection)
        return "empty_suspicious"
    minimum_count = baseline_cnt * (1.0 - config.SOURCE_DROP_REVIEW_RATIO)
    if baseline_cnt >= 10 and 0 < valid_count < minimum_count:
        store.set_source_status(sid, "quarantine",
                                f"岗位数骤降 {valid_count}/{baseline_cnt}; 已隔离, 未当作消失",
                                job_count=valid_count, success=False, capability="client_sync",
                                snapshot_tag=snapshot_tag, connection=connection)
        store.audit(None, "system", "source_quarantine",
                    detail=f"source={sid} 骤降 {valid_count}/{baseline_cnt}; 隔离, 未 deactivate",
                    connection=connection)
        return "quarantine"
    if suppress_deactivate or not absence_eligible:
        store.set_source_status(sid, state_on_ok,
                                f"客户端快照 {valid_count} 条(缺失判断受保护: "
                                f"{','.join(absence_reasons) or '稳定确认期'}; 未 deactivate)",
                                job_count=valid_count, success=True, capability="client_sync",
                                snapshot_tag=snapshot_tag, connection=connection)
        return state_on_ok
    lifecycle = store.reconcile_source_occurrence_absences(
        sid, seen_keys, snapshot_id=snapshot_tag, connection=connection)
    gone = lifecycle["deactivated"]
    if gone:
        store.audit(None, "system", "source_job_gone",
                    detail=f"source={sid} 本轮快照消失 {len(gone)} 条(仅记录, 不关岗)",
                    connection=connection)
    store.set_source_status(sid, "live_ok", f"客户端快照 {valid_count} 条",
                            job_count=valid_count, success=True, capability="client_sync",
                            snapshot_tag=snapshot_tag, connection=connection)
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
    sync_mode = str(data.get("sync_mode") or "FULL_SNAPSHOT").upper()
    if sync_mode not in ("FULL_SNAPSHOT", "INCREMENTAL"):
        raise ValueError("未知 sync_mode")
    client_id = str(data.get("client_id") or "legacy-client")
    operator_name = str(data.get("operator_name") or client_id)
    batch_id = str(data.get("batch_id") or f"legacy:{client_id}:{snapshot_tag}")

    established = store.get_meta("live_baseline_status") == "established"
    stable = int(store.get_meta("stable_snapshot_count") or 0)
    push_enabled = config.RECONCILE_MODE and established and stable >= config.STABLE_SNAPSHOTS_BEFORE_PUSH
    suppress_deactivate = config.RECONCILE_MODE and not push_enabled
    is_reconcile = config.RECONCILE_MODE and not established
    baseline_index = store.get_jobs_index() if is_reconcile else None

    seen_sources = []
    any_ok = False
    valid_sources = {}
    valid_source_specs = {}
    # Phase 1: validate source outcomes before opening the one write
    # transaction. Failed/partial sources never participate in absence logic.
    for sid, spec in sources.items():
        if sid not in ALLOWED_SOURCES:
            store.audit(None, "system", "source_rejected", detail=f"未知来源被拒绝: {sid}")
            continue
        if not isinstance(spec, dict):
            store.set_source_status(sid, "error", "快照条目格式错误", success=False, capability="client_sync")
            seen_sources.append(sid); continue
        status = (spec.get("status") or "").strip().lower()
        if status in (
                "unavailable", "error", "partial_result", "request_failed",
                "timeout", "blocked", "parser_failed", "schema_changed"):
            err_code = spec.get("error_code") or ""
            store.set_source_status(sid, status, err_code, success=False, capability="client_sync", snapshot_tag=snapshot_tag)
            store.audit(None, "system", "source_" + status, detail=f"source={sid} :: {err_code}")
            seen_sources.append(sid); continue
        if status not in ("ok", "complete_success"):
            store.set_source_status(sid, "error", f"未知快照状态: {status!r}", success=False, capability="client_sync")
            seen_sources.append(sid); continue
        jobs = [
            j for j in (spec.get("jobs") or [])
            if isinstance(j, dict) and j.get("job_id")]
        valid_sources[sid] = jobs
        valid_source_specs[sid] = spec
        seen_sources.append(sid)
        any_ok = True

    # The drop baseline must be frozen before this snapshot writes occurrence
    # rows. Comparing against the post-write union creates false quarantine
    # whenever a healthy capture contains mostly new stable identities.
    baseline_counts = {
        sid: store.count_source_occurrences(sid, active=True)
        for sid in valid_sources
    }

    ok_source_jobs = {}
    ok_source_records = {}
    ok_seen_keys = {}
    pending_nodes = []
    metrics = {
        "inserted_source_record_count": 0,
        "updated_source_record_count": 0,
        "skipped_source_record_count": 0,
        "canonical_job_created_count": 0,
        "canonical_job_linked_count": 0,
        "possible_match_count": 0,
        "conflict_count": 0,
    }
    new_n = changed_n = 0
    new_jobs_for_classify = []
    transaction = store.conn()
    try:
        # BEGIN IMMEDIATE is the SQLite single-writer/source-lock equivalent.
        # It is short (only DB normalization/upsert work) and bounded by the
        # connection busy_timeout.
        transaction.execute("BEGIN IMMEDIATE")
        # PostgreSQL source locks are scoped to this transaction. Stable lock
        # order prevents deadlocks for overlapping multi-source uploads.
        for sid in sorted(valid_sources):
            transaction.advisory_xact_lock("source_sync", sid)
        # Preserve snapshot source order for canonical field precedence. Lock
        # acquisition order is a concurrency concern; merge order is business
        # behavior and must remain unchanged from the SQLite path.
        for sid, jobs in valid_sources.items():
            ok_source_jobs[sid] = []
            ok_source_records[sid] = {}
            ok_seen_keys[sid] = set()
            source_filename = os.path.basename(path)
            import_batch_id = f"{batch_id}:{sid}"
            imported_at = store.now_iso()
            store.record_source_import_batch(
                sid, import_batch_id, source_filename, "client_snapshot",
                len(jobs), len(jobs), imported_at=imported_at,
                metadata={
                    "snapshotPath": source_filename,
                    "clientId": client_id,
                    "operator": operator_name,
                    "syncMode": sync_mode,
                },
                connection=transaction)
            in_batch_keys = {}
            for row_number, incoming in enumerate(jobs, start=1):
                source_record = {
                    **incoming,
                    "_import_batch_id": import_batch_id,
                    "_source_filename": source_filename,
                    "_source_row_number": row_number,
                    "_imported_at": imported_at,
                    "_provenance_quality": "captured",
                    "_sync_client_id": client_id,
                    "_operator_name": operator_name,
                }
                stable_key = store.stable_source_record_key(
                    sid, source_record)
                content_hash = store.source_record_content_hash(source_record)
                if stable_key in in_batch_keys:
                    metrics["skipped_source_record_count"] += 1
                    if in_batch_keys[stable_key] != content_hash:
                        metrics["conflict_count"] += 1
                    continue
                in_batch_keys[stable_key] = content_hash
                policy = store.source_record_ingest_policy(
                    sid, source_record, connection=transaction)
                incoming_job_id = str(incoming["job_id"])
                actual_job_id = policy["job_id"] or incoming_job_id
                display_job = dict(source_record)
                display_job["job_id"] = actual_job_id
                display_job["job_key"] = actual_job_id
                display_job["sources"] = [sid]
                match_type = str(policy.get("match_type") or "NO_MATCH")
                match_confidence = float(
                    policy.get("match_confidence") or 0)
                identity_anchor = policy["action"] != "INSERT"
                if policy["action"] == "INSERT":
                    match = store.match_canonical_job(
                        sid, display_job, stable_key, connection=transaction)
                    match_type = match["match_type"]
                    match_confidence = float(match["confidence"] or 0)
                    if match["match_type"] in (
                            "EXACT_MATCH", "HIGH_CONFIDENCE"):
                        actual_job_id = match["canonical_job_id"]
                        identity_anchor = True
                    metrics["inserted_source_record_count"] += 1
                elif policy["action"] == "UPDATE":
                    metrics["updated_source_record_count"] += 1
                else:
                    metrics["skipped_source_record_count"] += 1
                    if policy["action"] == "CONFLICT":
                        metrics["conflict_count"] += 1
                    # A stale/equal-time conflicting row remains evidence, but
                    # must not mutate the public canonical fields.
                    if policy["existing_job"]:
                        display_job = {
                            **display_job, **policy["existing_job"],
                            "job_id": actual_job_id,
                            "job_key": actual_job_id,
                            "sources": [sid],
                        }
                source_record["_runtime_source_record_key"] = stable_key
                if not identity_anchor:
                    existing_job = transaction.execute(
                        "SELECT job_id FROM jobs WHERE job_id=?",
                        (actual_job_id,),
                    ).fetchone()
                    identity_anchor = existing_job is not None
                if not identity_anchor:
                    display_job["job_id"] = actual_job_id
                    display_job["job_key"] = actual_job_id
                    resolved_job_id = store.resolve_upsert_job_id(
                        display_job, connection=transaction)
                    if resolved_job_id != actual_job_id:
                        actual_job_id = resolved_job_id
                        identity_anchor = True
                        match_type = "HIGH_CONFIDENCE"
                        match_confidence = 0.96
                        store.record_batch_canonical_match(
                            sid, stable_key, incoming_job_id, actual_job_id,
                            ("UPSERT_IDENTITY",), connection=transaction)
                pending_nodes.append({
                    "source_id": sid,
                    "row_number": row_number,
                    "source_record_key": stable_key,
                    "incoming_job_id": incoming_job_id,
                    "actual_job_id": actual_job_id,
                    "display_job": display_job,
                    "source_record": source_record,
                    "policy": policy,
                    "identity_anchor": identity_anchor,
                    "match_type": match_type,
                    "match_confidence": match_confidence,
                })

        # Resolve all automatic same-snapshot matches before writing either
        # occurrences or canonical jobs. This prevents a later upsert from
        # silently changing an identity already used earlier in the batch.
        _resolve_snapshot_canonical_groups(pending_nodes, transaction)
        for node in pending_nodes:
            sid = node["source_id"]
            actual_job_id = node["actual_job_id"]
            display_job = node["display_job"]
            display_job["job_id"] = actual_job_id
            display_job["job_key"] = actual_job_id
            display_job["sources"] = [sid]
            if (node["match_type"] in ("EXACT_MATCH", "HIGH_CONFIDENCE")
                    and actual_job_id != node["incoming_job_id"]):
                metrics["canonical_job_linked_count"] += 1
            elif node["match_type"] == "POSSIBLE_MATCH":
                metrics["possible_match_count"] += 1
            identity_payload = (
                node["source_record"]
                if node["policy"]["action"] in ("INSERT", "UPDATE", "SKIP")
                else display_job)
            store.upsert_source_record_identity(
                sid, node["source_record_key"], node["incoming_job_id"],
                actual_job_id, identity_payload, node["policy"]["action"],
                node["match_type"], node["match_confidence"],
                connection=transaction)
            # The compatibility source table can represent one row per
            # source/canonical pair. The identity table above preserves every
            # source record even when siblings share the same canonical job.
            ok_source_records[sid].setdefault(
                actual_job_id, node["source_record"])
            ok_source_jobs[sid].append(display_job)
            occurrence_key = store.stable_occurrence_key(
                sid, actual_job_id, node["source_record"])
            store.upsert_source_occurrence(
                sid, occurrence_key, actual_job_id,
                snapshot_at=snapshot_tag, connection=transaction)
            ok_seen_keys[sid].add(occurrence_key)

        # Phase 2: merge source-shaped fields, then commit canonical + source
        # records in the same transaction.
        merged = _merge_jobs_by_priority(ok_source_jobs)
        catalog_changed = False
        for jid, job in merged.items():
            source_records = {
                sid: records.get(jid)
                for sid, records in ok_source_records.items()
            }
            source_records = {
                sid: row for sid, row in source_records.items() if row}
            result = store.upsert_job(
                job, record_diff=not is_reconcile,
                source_records=source_records, connection=transaction,
                resolve_identity=False)
            catalog_changed = catalog_changed or result != "unchanged"
            if result == "new":
                new_n += 1
                metrics["canonical_job_created_count"] += 1
                if is_reconcile and jid not in baseline_index["ids"]:
                    new_jobs_for_classify.append(job)
            elif result == "changed" and not is_reconcile:
                changed_n += 1
        if catalog_changed:
            store.bump_catalog_data_generation(transaction)
        transaction.commit()
    except Exception as exc:
        transaction.rollback()
        store.mark_snapshot_receipt(
            data, "FAILED",
            {"ok": False, "status": "FAILED",
             "error": type(exc).__name__})
        raise
    finally:
        transaction.close()

    store.mark_snapshot_receipt(
        data, "COMMITTED",
        {"ok": True, "status": "COMMITTED", "batchId": batch_id,
         "new": new_n, "changed": changed_n, **metrics})

    # Phase 3 mutates shared derived indexes after the source-scoped ingest
    # transaction. Serialize only this global finalization stage. PostgreSQL's
    # advisory lock covers multiple server processes; the process lock also
    # protects SQLite and same-process threads.
    with _SNAPSHOT_FINALIZE_LOCK:
        finalize_lock = store.conn()
        try:
            if finalize_lock.backend == "postgresql":
                finalize_lock.begin()
                finalize_lock.advisory_xact_lock(
                    "snapshot_finalize", "global")
            state_on_ok = "live_baseline" if is_reconcile else "live_ok"
            for sid, jobs in ok_source_jobs.items():
                if sync_mode == "FULL_SNAPSHOT":
                    absence_eligible, absence_reasons = source_snapshot_absence_eligibility(
                        sid, valid_source_specs.get(sid), sync_mode)
                    _finalize_ok_source(
                        sid, len(jobs), ok_seen_keys[sid], snapshot_tag,
                        suppress_deactivate, state_on_ok,
                        absence_eligible=absence_eligible,
                        absence_reasons=absence_reasons,
                        baseline_count=baseline_counts[sid],
                        connection=finalize_lock)
                else:
                    store.set_source_status(
                        sid, "live_ok",
                        f"增量同步 {len(jobs)} 条；未执行缺失或关闭判断",
                        job_count=len(jobs), success=True,
                        capability="client_sync", snapshot_tag=snapshot_tag)

            # SQLite starts an implicit write transaction when source status
            # is updated through the shared finalize connection. Release that
            # writer before derived refresh helpers open their own connections.
            if finalize_lock.backend == "sqlite":
                finalize_lock.commit()

            store.flag_web_clue_jobs()
            store.recompute_deadlines()
            normalize_openings_after_ingest()
            import source_registry
            source_registry.discover_from_existing_jobs()
            if finalize_lock.backend == "postgresql":
                finalize_lock.commit()
        except Exception:
            if finalize_lock.backend == "postgresql":
                finalize_lock.rollback()
            raise
        finally:
            finalize_lock.close()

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
        report["metrics"] = metrics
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
    return new_n, changed_n, seen_sources, event, push_new, push_changed, {
        "metrics": metrics}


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
    path = store.claim_staged_snapshot(path)
    if not path:
        store.record_sync_run(
            "snapshot_already_claimed", snapshot="", new_jobs=0,
            changed_jobs=0,
            detail="并发同步进程已领取该快照；本进程未执行重复入库")
        return {
            "event": "snapshot_already_claimed", "new": 0, "changed": 0,
            "push_new": 0, "push_changed": 0}
    with open(path, "r", encoding="utf-8") as snapshot_file:
        staged_payload = json.load(snapshot_file)
    if int(staged_payload.get("monitoring_version") or 0) >= 1:
        import source_monitor
        monitored = source_monitor.process_staged_snapshot(path)
        new_n = monitored["new"]
        changed_n = monitored["changed"]
        seen = monitored["sources"]
        event = monitored["event"]
        push_new = monitored["push_new"]
        push_changed = monitored["push_changed"]
        report = {"monitoring": monitored}
    else:
        new_n, changed_n, seen, event, push_new, push_changed, report = process_client_snapshot(path)
    fname = os.path.basename(path)
    store.mark_snapshot_processed(path)
    store.record_sync_run(event, snapshot=fname, new_jobs=new_n, changed_jobs=changed_n,
                          detail=f"处理客户端快照 {fname}; 来源={seen}; 事件={event}; push_new={push_new} push_changed={push_changed}")
    store.audit(None, "system", "sync_cron_processed",
                detail=f"snapshot={fname} new={new_n} changed={changed_n} push_new={push_new} push_changed={push_changed} sources={seen} event={event}")
    out = {"event": event, "new": new_n, "changed": changed_n,
           "push_new": push_new, "push_changed": push_changed, "sources": seen}
    if report is not None and "classification" in report:
        out["classification"] = {k: v["count"] for k, v in report["classification"].items()}
    if report is not None and "metrics" in report:
        out["metrics"] = report["metrics"]
    if report is not None and "monitoring" in report:
        out["monitoring"] = report["monitoring"]
    return out
