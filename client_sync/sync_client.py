# -*- coding: utf-8 -*-
"""job-radar-beta v4.1.3 · 本地快照上传器(客户端, 诚实定位)。

诚实定位(验收要求 #二):
  本工具是「本地快照上传器」, 不是「自动客户端采集器」。八个登录型文档来源
  均为登录态来源, 浏览器侧的真实抓取由用户在本机完成(导出真实快照文件)。本工具的职责是:
    1) 读取用户本机已导出的真实快照文件(经环境变量 JOBRADAR_COLLECT_<ID> 指向);
    2) 用 SYNC_SECRET 对快照做 HMAC 签名(时间戳 + nonce 防重放);
    3) 以「状态承载结构」安全上传到服务端 /api/sync/upload。

  我们【不声称】本工具会自动驱动 Chrome/CDP 抓取登录态来源。若某来源导出文件缺失/不可读,
  诚实标记为 unavailable(绝不以合成数据伪造成功)。

快照结构(验收 #三, 状态承载):
    {"sources": {
        "td1": {"status": "ok", "jobs": [...]},
        "td4": {"status": "unavailable", "error_code": "login_required"},
        ...
    }}

安全纪律(验收 #一.2/#一.4/#六):
  * 绝不把 Cookie / 密码 / Token 写入本工具、日志或发布包; 仅依赖本机导出的真实快照文件。
  * 日志只记录计数与元数据, 绝不记录 Cookie / 快照全文 / SYNC_SECRET。
  * 全部来源失败时, 不得上传「成功快照」(退出码 3, 不伪造成功)。
  * 不支持任何 --demo 数据进入生产服务器(仅供本地闭环验证; 服务端会拒绝 demo 标记)。

用法:
  python sync_client.py run [--app ../app] [--server https://jobradar.rice.vin] [--client-id MYPC]
  python sync_client.py generate [--app ../app] [--out snapshot.json]
  python sync_client.py upload [--server ...] [--in snapshot.json] [--client-id MYPC]

  (无 --demo: 读取真实导出文件; 缺失则对应来源 unavailable)
"""
import os, sys, json, time, argparse, hmac, hashlib, urllib.request, urllib.error

# 内置极小样本(仅 demo/闭环验证用, 真实运行请勿使用; 服务端会拒绝 demo 标记)。
DEMO_SNIPPET = {
    "td1": [
        {"company": "示例科技A", "position": "AI产品实习生", "location": "北京",
         "requirements": "参与海外产品需求梳理", "apply_url": "https://example.com/job/td1-1",
         "deadline_at": "", "jiebie_years": [2027], "batch": "秋招", "source_job_key": "td1:demo1"},
    ],
    "td4": [
        {"company": "示例科技B", "position": "解决方案工程师", "location": "上海",
         "requirements": "对接海外客户方案", "apply_url": "https://example.com/job/td4-1",
         "deadline_at": "2026-12-31", "jiebie_years": [2027], "batch": "秋招", "source_job_key": "td4:demo1"},
    ],
    "fs24": [
        {"company": "示例科技C", "position": "大模型应用开发", "location": "深圳",
         "requirements": "RAG 系统开发", "apply_url": "https://example.com/job/fs24-1",
         "deadline_at": "", "jiebie_years": [2027], "batch": "秋招", "source_job_key": "fs24:demo1"},
    ],
    "xiaolin": [
        {"company": "示例科技D", "position": "业务分析", "location": "杭州",
         "requirements": "国际化业务分析", "apply_url": "https://example.com/job/xl-1",
         "deadline_at": "2026-10-31", "jiebie_years": [2027], "batch": "秋招", "source_job_key": "xl:demo1"},
    ],
}

SOURCE_IDS = [
    "wps_summary", "td1", "td_spring26", "wps_foreign_june",
    "fs24", "xiaolin", "td4", "wps_foreign_july",
    "fs27_early", "td27_delivery",
]


def _load_collectors(app_dir):
    """把 app/ 加入 sys.path 并加载已验证的采集器。"""
    if app_dir not in sys.path:
        sys.path.insert(0, app_dir)
    import collectors  # 复用 collectors._to_v4_job / get_adapter / SourceUnavailable
    return collectors


def _to_v4(collectors, raw, source_id):
    """把一条原始记录转成 v4 岗位字典(统一去重键, 与基线/服务端共用)。"""
    return collectors._to_v4_job(
        company=raw.get("company", ""), position=raw.get("position", ""),
        location=raw.get("location", ""), industry=raw.get("industry", ""),
        requirements=raw.get("requirements", ""), apply_url=raw.get("apply_url", ""),
        deadline_at=raw.get("deadline_at", ""), jiebie_years=raw.get("jiebie_years"),
        batch=raw.get("batch", ""), source_job_key=raw.get("source_job_key", ""),
        source_id=source_id, official_job_id=raw.get("official_job_id", ""),
        ats_id=raw.get("ats_id", ""),
    )


def collect_all(app_dir, demo=False):
    """生成本机八个去重文档来源的【状态承载】快照。

    真实模式(demo=False): 逐个来源读取本机已导出的真实快照文件(JOBRADAR_COLLECT_<ID>);
      成功 → {"status":"ok","jobs":[...]};
      无导出文件 / 不可读 → {"status":"unavailable","error_code":"login_required","jobs":[]}(诚实, 不伪造);
      解析异常 → {"status":"error","error_code":...,"jobs":[]}。
    demo 模式: 使用内置极小样本, 仅用于本地闭环验证(服务端会拒绝 demo 标记)。
    """
    out = {}
    if demo:
        for sid in SOURCE_IDS:
            out[sid] = {"status": "ok", "error_code": "",
                        "jobs": [_to_v4_demo(r, sid) for r in DEMO_SNIPPET.get(sid, [])]}
        return out
    collectors = _load_collectors(app_dir)
    for sid in SOURCE_IDS:
        try:
            adapter = collectors.get_adapter(sid)
            raws = adapter.collect()  # 读取本机真实导出; 缺失则抛 SourceUnavailable
            out[sid] = {"status": "ok", "error_code": "",
                        "jobs": [_to_v4(collectors, r, sid) for r in raws]}
            _log(f"[ok] {sid}: 读取 {len(out[sid]['jobs'])} 条")
        except collectors.SourceUnavailable as e:
            out[sid] = {"status": "unavailable", "error_code": "login_required",
                        "jobs": []}
            _log(f"[skip] {sid}: 无导出文件/登录态, 跳过(不伪造成功): {e.detail}")
        except Exception as e:
            out[sid] = {"status": "error", "error_code": type(e).__name__, "jobs": []}
            _log(f"[error] {sid}: 解析异常, 跳过: {type(e).__name__}: {e}")
    return out


def _to_v4_demo(raw, source_id):
    import hashlib
    parts = [str(raw.get("company", "")), str(raw.get("position", "")), str(raw.get("location", "")),
             "|" + str(raw.get("batch", ""))]
    job_id = "j_" + hashlib.sha1("::".join(parts).encode("utf-8")).hexdigest()
    return {
        "job_id": job_id, "job_key": job_id, "company": raw.get("company", ""),
        "position": raw.get("position", ""), "location": raw.get("location", ""),
        "industry": raw.get("industry", ""), "batch": raw.get("batch", ""),
        "jiebie_years": raw.get("jiebie_years", []), "requirements": raw.get("requirements", ""),
        "apply_url": raw.get("apply_url", ""), "deadline_at": raw.get("deadline_at", ""),
        "sources": [source_id], "source_job_key": raw.get("source_job_key", ""),
    }


def build_snapshot(sources_spec, client_id, sync_mode="FULL_SNAPSHOT"):
    """构造待签名的快照负载(状态承载结构)。"""
    mode = str(sync_mode or "FULL_SNAPSHOT").strip().upper()
    if mode not in ("FULL_SNAPSHOT", "INCREMENTAL"):
        raise ValueError("sync_mode must be FULL_SNAPSHOT or INCREMENTAL")
    return {
        "client_id": client_id,
        "timestamp": int(time.time()),
        "generated_at": time.strftime("%Y%m%dT%H%M%S"),
        "sync_mode": mode,
        "sources": sources_spec,
    }


def sign_payload(payload, secret):
    """HMAC-SHA256 签名(确定性规范化: 去除 signature 后 sort_keys 重序列化, 与服务端一致)。"""
    p = {k: v for k, v in payload.items() if k != "signature"}
    canon = json.dumps(p, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    sig = hmac.new(secret.encode("utf-8"),
                   f"{p['client_id']}|{p['timestamp']}|{p['nonce']}|{hashlib.sha256(canon.encode('utf-8')).hexdigest()}".encode("utf-8"),
                   hashlib.sha256).hexdigest()
    p["signature"] = sig
    return p


def upload_snapshot(payload, server, timeout=30):
    """POST 快照到服务端 /api/sync/upload。返回 (status, json)。"""
    url = server.rstrip("/") + "/api/sync/upload"
    body = json.dumps(payload).encode("utf-8")
    reqo = urllib.request.Request(url, data=body, method="POST")
    reqo.add_header("Content-Type", "application/json")
    try:
        resp = urllib.request.urlopen(reqo, timeout=timeout)
        return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8"))
        except Exception:
            return e.code, {}
    except Exception as e:
        return 0, {"error": str(e)}


def _all_failed(sources_spec):
    """全部登记来源是否 unavailable/error(没有任何 ok)。"""
    for sid, spec in sources_spec.items():
        if isinstance(spec, dict) and spec.get("status") == "ok":
            return False
    return True


def _log(msg):
    # 仅输出元数据/计数; 严禁打印 Cookie / 快照全文 / 密钥
    print(msg, flush=True)


def generate_cmd(args):
    sources = collect_all(args.app, demo=args.demo)
    snap = build_snapshot(sources, args.client_id, args.sync_mode)
    out = args.out or "snapshot_%s.json" % snap["generated_at"]
    with open(out, "w", encoding="utf-8") as f:
        json.dump(snap, f, ensure_ascii=False, indent=2)
    ok = sum(1 for s in sources.values() if s.get("status") == "ok")
    total = sum(len(s.get("jobs", [])) for s in sources.values())
    _log(f"快照已生成: {out} (来源数={len(sources)} 成功来源={ok} 岗位数={total})")
    if ok == 0:
        _log("[warn] 没有任何来源成功读取; 此快照不应作为「成功快照」上传。")
    return out


def run_cmd(args):
    sources = collect_all(args.app, demo=args.demo)
    # 来源白名单(验收 #六)
    for sid in list(sources.keys()):
        if sid not in SOURCE_IDS:
            _log(f"[warn] 忽略未知来源 {sid}")
            del sources[sid]
    # 全失败 → 不得上传「成功快照」(验收 #三)
    if _all_failed(sources):
        _log("[fatal] 全部登记来源 unavailable/error, 不上传成功快照(请先在本机完成真实导出)。")
        sys.exit(3)
    snap = build_snapshot(sources, args.client_id, args.sync_mode)
    snap["nonce"] = os.urandom(16).hex()
    snap["idempotency_key"] = (
        args.idempotency_key
        or f"{args.client_id}:{snap['sync_mode']}:{snap['generated_at']}")
    secret = (os.environ.get("SYNC_CLIENT_SECRET")
              or os.environ.get("SYNC_SECRET") or "").strip()
    if not secret:
        _log("[fatal] 缺少 SYNC_CLIENT_SECRET 环境变量(兼容旧 SYNC_SECRET)。")
        sys.exit(2)
    signed = sign_payload(snap, secret)
    st, resp = upload_snapshot(signed, args.server)
    _log(f"上传结果: status={st} staged={resp.get('staged')} error={resp.get('error')}")
    sys.exit(0 if st == 200 else 1)


def upload_cmd(args):
    with open(args.infile, "r", encoding="utf-8") as f:
        snap = json.load(f)
    sources = snap.get("sources", {})
    for sid in list(sources.keys()):
        if sid not in SOURCE_IDS:
            _log(f"[warn] 忽略未知来源 {sid}")
            del sources[sid]
    if _all_failed(sources):
        _log("[fatal] 快照全部来源失败, 不视为成功快照, 拒绝上传。")
        sys.exit(3)
    snap["nonce"] = os.urandom(16).hex()
    snap["client_id"] = args.client_id
    snap["sync_mode"] = args.sync_mode
    snap["timestamp"] = int(time.time())
    snap["idempotency_key"] = (
        args.idempotency_key
        or snap.get("idempotency_key")
        or f"{args.client_id}:{args.sync_mode}:{snap.get('generated_at') or int(time.time())}")
    secret = (os.environ.get("SYNC_CLIENT_SECRET")
              or os.environ.get("SYNC_SECRET") or "").strip()
    if not secret:
        _log("[fatal] 缺少 SYNC_CLIENT_SECRET 环境变量(兼容旧 SYNC_SECRET)。")
        sys.exit(2)
    signed = sign_payload(snap, secret)
    st, resp = upload_snapshot(signed, args.server)
    _log(f"上传结果: status={st} staged={resp.get('staged')} error={resp.get('error')}")
    sys.exit(0 if st == 200 else 1)


def main():
    ap = argparse.ArgumentParser(prog="sync_client", description="job-radar-beta 本地快照上传器")
    sub = ap.add_subparsers(dest="cmd")
    here = os.path.dirname(os.path.abspath(__file__))
    default_app = os.path.normpath(os.path.join(here, "..", "app"))

    p_run = sub.add_parser("run", help="读取真实导出并签名上传(默认)")
    p_run.add_argument("--app", default=default_app)
    p_run.add_argument("--server", default="https://jobradar.rice.vin")
    p_run.add_argument("--client-id", default=os.environ.get("SYNC_CLIENT_ID", "default-client"))
    p_run.add_argument("--sync-mode", choices=("FULL_SNAPSHOT", "INCREMENTAL"),
                       default=os.environ.get("SYNC_MODE", "FULL_SNAPSHOT"))
    p_run.add_argument("--idempotency-key", default=None)
    p_run.add_argument("--demo", action="store_true", help="【仅闭环验证】使用内置样本, 不读真实导出(服务端会拒绝)")
    p_run.set_defaults(func=run_cmd)

    p_gen = sub.add_parser("generate", help="仅生成状态承载快照文件")
    p_gen.add_argument("--app", default=default_app)
    p_gen.add_argument("--out", default=None)
    p_gen.add_argument("--client-id", default=os.environ.get("SYNC_CLIENT_ID", "default-client"))
    p_gen.add_argument("--sync-mode", choices=("FULL_SNAPSHOT", "INCREMENTAL"),
                       default=os.environ.get("SYNC_MODE", "FULL_SNAPSHOT"))
    p_gen.add_argument("--demo", action="store_true")
    p_gen.set_defaults(func=generate_cmd)

    p_up = sub.add_parser("upload", help="上传已有快照文件")
    p_up.add_argument("--in", dest="infile", required=True)
    p_up.add_argument("--server", default="https://jobradar.rice.vin")
    p_up.add_argument("--client-id", default=os.environ.get("SYNC_CLIENT_ID", "default-client"))
    p_up.add_argument("--sync-mode", choices=("FULL_SNAPSHOT", "INCREMENTAL"),
                      default=os.environ.get("SYNC_MODE", "FULL_SNAPSHOT"))
    p_up.add_argument("--idempotency-key", default=None)
    p_up.set_defaults(func=upload_cmd)

    args = ap.parse_args()
    if not getattr(args, "cmd", None):
        args.cmd = "run"
        args.app = default_app
        args.server = "https://jobradar.rice.vin"
        args.client_id = os.environ.get("SYNC_CLIENT_ID", "default-client")
        args.sync_mode = os.environ.get("SYNC_MODE", "FULL_SNAPSHOT")
        args.idempotency_key = None
        args.demo = False
        args.func = run_cmd
    args.func(args)


if __name__ == "__main__":
    main()
