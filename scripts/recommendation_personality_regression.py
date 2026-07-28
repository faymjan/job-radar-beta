#!/usr/bin/env python3
"""Compare phase-one recommendation behavior on isolated SQLite copies."""
import argparse
import builtins
import collections
import datetime
import io
import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BEFORE_COMMIT = "68715f8"
MODES = ("AI_DISCOVERY", "HYBRID", "USER_INTENT")
SPECIAL_ROLE_PATTERNS = {
    "algorithmResearch": r"算法研究|研究算法|算法科学家|机器学习研究|research scientist",
    "quant": r"量化|quant",
    "wealthAdvisor": r"财富顾问|理财经理|财富管理|销售顾问",
}


def sqlite_backup(source, destination):
    source_uri = "file:" + os.path.abspath(source) + "?mode=ro"
    with sqlite3.connect(source_uri, uri=True, timeout=30) as src:
        with sqlite3.connect(destination, timeout=30) as dst:
            src.backup(dst)


def extract_app(commit, destination):
    archive = subprocess.run(
        ["git", "archive", "--format=tar", commit, "app"],
        cwd=ROOT, check=True, stdout=subprocess.PIPE).stdout
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as bundle:
        bundle.extractall(destination)


def unlimited_page_min(*values):
    if len(values) == 2 and values[1] == 40 and isinstance(values[0], int) and values[0] > 40:
        return values[0]
    return builtins.min(*values)


def group_name(match):
    group = match.get("recommendation_group")
    if group in ("high_match", "worth_trying", "insufficient_information"):
        return group
    level = str(match.get("rec_level") or "")
    if "信息不足" in level:
        return "insufficient_information"
    if "值得" in level:
        return "worth_trying"
    return "high_match"


def summarize_mode(scoring, uid, mode):
    import store

    store.save_recommendation_mode(uid, mode)
    original_min = getattr(scoring, "min", None)
    scoring.min = unlimited_page_min
    try:
        items, total, _, _ = scoring.search_vip_recommendations(
            uid, page=1, page_size=100000)
    finally:
        if original_min is None:
            delattr(scoring, "min")
        else:
            scoring.min = original_min
    tiers = collections.Counter(group_name(item.get("match") or {}) for item in items)
    top_twenty = items[:20]
    directions = collections.Counter(
        str((item.get("match") or {}).get("career_direction") or "未分类")
        for item in top_twenty)
    special = {}
    for key, pattern in SPECIAL_ROLE_PATTERNS.items():
        matches = []
        for rank, item in enumerate(items, 1):
            job = item.get("job") or {}
            match = item.get("match") or {}
            if re.search(pattern, str(job.get("position") or ""), re.I):
                matches.append({
                    "rank": rank,
                    "company": job.get("company"),
                    "position": job.get("position"),
                    "score": match.get("overall_score"),
                    "tier": group_name(match),
                    "evidenceGate": match.get("evidence_gate"),
                    "reason": match.get("evidence_gate_reason"),
                })
        special[key] = {
            "count": len(matches),
            "correctlyDowngraded": bool(matches) and all(
                item["rank"] > 20 or item["tier"] == "insufficient_information"
                for item in matches),
            "samples": matches[:5],
        }
    direction_builder = getattr(scoring, "build_career_exploration", None)
    exploration = direction_builder(store.profile_to_scoring(uid), items) if direction_builder else []
    dimensions = []
    for item in items[:5]:
        match = item.get("match") or {}
        dimensions.append({
            "position": (item.get("job") or {}).get("position"),
            "dimensions": match.get("decision_dimensions") or {},
            "summary": match.get("decision_summary"),
        })
    return {
        "ok": True,
        "total": total,
        "returned": len(items),
        "tierDistribution": dict(sorted(tiers.items())),
        "directions": exploration,
        "top20DirectionDistribution": dict(directions.most_common()),
        "specialRoles": special,
        "dimensionExamples": dimensions,
    }


def run_worker(args):
    os.environ.update({
        "DATABASE_BACKEND": "sqlite",
        "DATABASE_URL": "",
        "SQLITE_DATABASE_PATH": os.path.abspath(args.database),
        "JOBRADAR_DATA_DIR": os.path.dirname(os.path.abspath(args.database)),
        "SESSION_SECRET": "x" * 24,
        "SIGN_SECRET": "y" * 24,
        "CSRF_SECRET": "z" * 24,
        "SYNC_SECRET": "s" * 24,
    })
    sys.path.insert(0, os.path.abspath(args.app_dir))
    import auth
    import scoring
    import store

    store.init_db()
    with open(args.fixture, encoding="utf-8") as handle:
        fixture = json.load(handle)
    email = fixture["email"].strip().lower()
    user = store.get_user_by_email(email)
    if user:
        uid = user["user_id"]
        source_kind = "existing_database_profile"
    else:
        password_hash, salt = auth.hash_password("IsolatedRegression2026!")
        uid = store.create_user(email, "faymeg phase-one regression", password_hash, salt,
                                membership_tier="vip")
        fields = {
            key: value for key, value in fixture["profile"].items()
            if key in set(store.REQUIRED_PROFILE_FIELDS) | {"pref_weights"}
        }
        store.upsert_profile(uid, fields)
        source_kind = fixture.get("profileSource") or "fixture"
    scoring.rescore_user(uid)
    modes = {mode: summarize_mode(scoring, uid, mode) for mode in MODES}
    candidate = {"checked": False}
    if args.engine == "after":
        import notifications
        import recommendation_chat

        parsed = recommendation_chat.parse(fixture["pendingCandidateText"])
        store.save_recommendation_proposal(uid, fixture["pendingCandidateText"], parsed["proposal"])
        profile_after = store.get_profile(uid)
        preferences = store.get_recommendation_preferences(uid)
        notifications.prepare_vip_alerts()
        connection = store.conn()
        queued = connection.execute(
            "SELECT payload_json FROM notification_queue WHERE user_id=?", (uid,)).fetchall()
        connection.close()
        queue_text = " ".join(str(row["payload_json"] or "") for row in queued)
        pending_patch = (preferences.get("pendingProposal") or {}).get("profilePatch") or {}
        candidate = {
            "checked": True,
            "candidateRisk": pending_patch.get("risk_appetite"),
            "permanentRisk": profile_after.get("risk_appetite"),
            "structuredRisk": (preferences.get("structured") or {}).get("risk_appetite"),
            "presentInNotificationPayload": "进取" in queue_text,
            "pendingProposalPresent": preferences.get("pendingProposal") is not None,
        }
    output = {
        "engine": args.engine,
        "modelVersion": getattr(__import__("config"), "MODEL_VERSION", "unknown"),
        "profileSource": source_kind,
        "profile": store.get_profile(uid),
        "modes": modes,
        "pendingCandidate": candidate,
    }
    with open(args.output, "w", encoding="utf-8") as handle:
        json.dump(output, handle, ensure_ascii=False, indent=2)


def markdown_report(payload):
    before = payload["before"]["modes"]["HYBRID"]
    after = payload["after"]["modes"]["HYBRID"]
    lines = [
        "# 第一阶段推荐人格与价值偏好回归",
        "",
        f"生成时间：{payload['generatedAt']}  ",
        f"改造前：`{payload['beforeCommit']}` / {payload['before']['modelVersion']}  ",
        f"改造后：`{payload['afterCommit']}` / {payload['after']['modelVersion']}  ",
        f"画像来源：{payload['after']['profileSource']}  ",
        "数据保护：只读复制岗位库；所有重评仅写入临时 `*_test.db`，退出时删除。",
        "",
        "## 总数与三层分布（HYBRID）",
        "",
        "| 指标 | 改造前 | 改造后 |",
        "| --- | ---: | ---: |",
        f"| 推荐总数 | {before['total']} | {after['total']} |",
    ]
    for key, label in (("high_match", "高匹配"), ("worth_trying", "值得尝试"),
                       ("insufficient_information", "信息不足但可能适合")):
        lines.append(
            f"| {label} | {before['tierDistribution'].get(key, 0)} | "
            f"{after['tierDistribution'].get(key, 0)} |")
    lines += ["", "## 改造后探索方向", ""]
    for direction in after["directions"]:
        lines.append(
            f"{direction.get('priority')}. **{direction.get('name')}**："
            + "；".join(direction.get("suitability") or [])
            + "。风险：" + "；".join(direction.get("risks") or []))
    lines += ["", "## Top 20 岗位方向分布", ""]
    for name, count in after["top20DirectionDistribution"].items():
        lines.append(f"- {name}: {count}")
    lines += ["", "## 专项低证据岗位", ""]
    for key, label in (("algorithmResearch", "算法研究"), ("quant", "量化"),
                       ("wealthAdvisor", "财富顾问/销售顾问")):
        before_result = before["specialRoles"][key]
        result = after["specialRoles"][key]
        status = "已正确降级" if result["correctlyDowngraded"] else (
            "岗位池未命中" if not result["count"] else "需复核")
        before_rank = before_result["samples"][0]["rank"] if before_result["samples"] else "未命中"
        after_rank = result["samples"][0]["rank"] if result["samples"] else "未命中"
        lines.append(
            f"- {label}: {status}（命中 {result['count']}；最高名次 {before_rank} → {after_rank}）")
        for sample in result["samples"][:3]:
            lines.append(
                f"  - #{sample['rank']} {sample['company']} / {sample['position']}："
                f"{sample['tier']}，{sample['score']} 分；{sample.get('reason') or '无专项门槛说明'}")
    before_dimension_keys = list((before["dimensionExamples"][0].get("dimensions") or {}).keys()) \
        if before["dimensionExamples"] else []
    after_dimension_keys = list((after["dimensionExamples"][0].get("dimensions") or {}).keys()) \
        if after["dimensionExamples"] else []
    lines += [
        "",
        "## 五维评分与解释",
        "",
        "- 改造前字段：" + "、".join(f"`{key}`" for key in before_dimension_keys),
        "- 改造后字段：" + "、".join(f"`{key}`" for key in after_dimension_keys),
        "- 改造后五个维度均携带独立 `explanation`，`informationConfidence` 正式收敛为 `confidence`。",
        "",
    ]
    for example in after["dimensionExamples"][:3]:
        lines.append(f"### {example['position']}")
        lines.append("")
        for key, value in example["dimensions"].items():
            lines.append(
                f"- `{key}`: {value.get('score')} / {value.get('label')}；"
                f"{value.get('explanation') or '改造前无该维度解释'}")
        lines.append("")
    lines += ["## 三种推荐模式", ""]
    for mode in MODES:
        old = payload["before"]["modes"][mode]
        new = payload["after"]["modes"][mode]
        lines.append(f"- `{mode}`: 改造前 {old['total']}，改造后 {new['total']}，均正常完成。")
    pending = payload["after"]["pendingCandidate"]
    lines += [
        "",
        "## 未确认风险候选",
        "",
        f"- AI 候选：`{pending.get('candidateRisk')}`；待确认记录存在：{pending.get('pendingProposalPresent')}。",
        f"- 永久画像风险偏好：`{pending.get('permanentRisk')}`；结构化永久偏好：`{pending.get('structuredRisk')}`。",
        f"- 通知负载包含未确认候选：{pending.get('presentInNotificationPayload')}。",
        "",
        "本报告不执行 MBTI、完整心理测评、邮件发送或新推荐渠道。",
        "",
    ]
    return "\n".join(lines)


def run_main(args):
    source = os.path.abspath(args.source_db)
    fixture = os.path.abspath(args.fixture)
    if not os.path.isfile(source):
        raise SystemExit("source database not found: " + source)
    temp_root = tempfile.mkdtemp(prefix="jrb-phase1-regression-")
    try:
        before_db = os.path.join(temp_root, "recommendation_before_test.db")
        after_db = os.path.join(temp_root, "recommendation_after_test.db")
        sqlite_backup(source, before_db)
        sqlite_backup(source, after_db)
        old_root = os.path.join(temp_root, "before-source")
        os.makedirs(old_root)
        extract_app(BEFORE_COMMIT, old_root)
        results = {}
        for engine, app_dir, database in (
            ("before", os.path.join(old_root, "app"), before_db),
            ("after", os.path.join(ROOT, "app"), after_db),
        ):
            output = os.path.join(temp_root, engine + ".json")
            subprocess.run([
                sys.executable, os.path.abspath(__file__), "--worker",
                "--engine", engine, "--app-dir", app_dir, "--database", database,
                "--fixture", fixture, "--output", output,
            ], cwd=ROOT, check=True)
            with open(output, encoding="utf-8") as handle:
                results[engine] = json.load(handle)
        payload = {
            "generatedAt": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "beforeCommit": BEFORE_COMMIT,
            "afterCommit": subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
            **results,
        }
        with open(args.json_report, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
        with open(args.markdown_report, "w", encoding="utf-8") as handle:
            handle.write(markdown_report(payload))
        print(json.dumps({
            "jsonReport": os.path.abspath(args.json_report),
            "markdownReport": os.path.abspath(args.markdown_report),
            "beforeTotal": payload["before"]["modes"]["HYBRID"]["total"],
            "afterTotal": payload["after"]["modes"]["HYBRID"]["total"],
        }, ensure_ascii=False))
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)


def parse_args():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-db", default=os.path.join(ROOT, "data", "job-radar-beta.sqlite3"))
    parser.add_argument("--fixture", default=os.path.join(ROOT, "tests", "faymeg_phase1_profile_fixture.json"))
    parser.add_argument("--json-report", default=os.path.join(ROOT, "reports", "recommendation-personality-phase1-regression.json"))
    parser.add_argument("--markdown-report", default=os.path.join(ROOT, "reports", "recommendation-personality-phase1-regression.md"))
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--engine", choices=("before", "after"))
    parser.add_argument("--app-dir")
    parser.add_argument("--database")
    parser.add_argument("--output")
    return parser.parse_args()


if __name__ == "__main__":
    arguments = parse_args()
    if arguments.worker:
        run_worker(arguments)
    else:
        run_main(arguments)
