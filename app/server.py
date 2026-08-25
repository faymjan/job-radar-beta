# -*- coding: utf-8 -*-
"""job-radar-beta v4.1 · HTTP 服务(标准库, 无外部依赖)。

路由: 页面(服务端渲染) + JSON API + 静态资源。
安全:
- CORS 仅放行 https://jobradar.rice.vin; 会话 Cookie 设 Secure/HttpOnly/SameSite;
  登录响应体不含 session_id(仅经 HttpOnly Cookie 下发); 写操作校验 CSRF。
- 授权(验收 #10/#13): /jobs /today /profile /applications /job/<id> /sources 及所有 job 详情
  均要求登录; 未登录页面跳转 /login, API 返回 401; 未授权用户拿不到岗位数据/apply_url/来源。
- 限流(验收 #11): 登录/注册/邀请赎回/分页读取均走数据库滑动窗口计数。
- 审计(验收 #14): 异常分页、批量访问尝试、连续失败均写审计；不冻结账号。
"""
import base64, binascii, json, os, re, urllib.parse, secrets, time, hmac, hashlib, datetime, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import config, store, auth, scoring, pages, job_translation, public_contracts, enterprise_access, public_references, governance_facts
import db
from db.migrations.runner import migration_status_read_only

SECURE_COOKIE = os.environ.get("SECURE_COOKIE", "1") != "0"

def _infer_job_direction(job):
    """Fill a missing direction with a transparent, deterministic text classification."""
    industry = str(job.get("industry") or "").strip()
    if industry:
        return industry, False
    text = " ".join(str(job.get(key) or "") for key in ("company", "position", "requirements")).lower()
    groups = (
        ("AI / 算法", ("ai", "人工智能", "大模型", "算法", "机器学习", "深度学习")),
        ("产品", ("产品经理", "产品运营", "产品策划", "product")),
        ("财务 / 审计", ("审计", "税务", "会计", "财务", "投融资")),
        ("金融", ("银行", "证券", "保险", "金融", "投行")),
        ("咨询 / 解决方案", ("咨询", "解决方案", "售前", "顾问")),
        ("软件 / 研发", ("开发", "软件", "前端", "后端", "java", "python", "测试工程师")),
        ("硬件 / 工程", ("硬件", "芯片", "半导体", "电机", "机械", "工程技术")),
        ("市场 / 营销", ("市场", "营销", "销售", "商务", "渠道")),
        ("运营", ("运营", "发行", "商业化", "用户增长")),
        ("设计 / 内容", ("设计", "美术", "动画", "视频", "内容创作")),
        ("供应链 / 制造", ("供应链", "生产", "制造", "工艺", "品质")),
        ("生物 / 医药", ("生物", "医药", "制药", "临床", "化学")),
        ("游戏", ("游戏", "关卡策划", "ue开发")),
        ("职能 / 管理", ("管培", "人力", "行政", "综合管理", "法务")),
    )
    for label, keywords in groups:
        if any(keyword in text for keyword in keywords):
            return label, True
    return "综合岗位", True

_JOB_LIST_PUBLIC_FIELDS = frozenset({
    "job_id", "company", "position", "user_display_status", "company_zh",
    "position_zh", "location_zh", "enterprise_nature", "content_access",
    "basic_summary", "position_scope", "location", "industry", "company_nature",
    "parent_job_id",
    "facts_verified", "information_status", "information_reason", "needs_information",
    "qualification_status", "qualification_unknown", "status_unknown", "direction",
    "batch", "jiebie_years", "deadline_status", "days_left", "deadline_at",
    "record_kind", "recommendation_target", "opening_quality", "opening_confidence",
    "information_completeness", "source_reliability", "direct_apply_available",
    "salary_text", "education_text", "experience_text", "employment_type", "skills",
    "date_posted", "valid_through", "enriched_at", "last_change_at",
    "graduation_cohort_year", "recruitment_cohort_labels", "translation_available",
    "accepts_current_students", "accepts_fresh_graduates", "accepts_past_graduates",
    "display_group_id", "directions", "direction_count", "display_locations",
    "recruitment_targets", "graduation_cohorts", "opening_count", "source_count",
    "apply_urls",
    "canonical_employer_id", "canonical_employer_name", "entity_type",
    "job_work_location_status",
    "industry_status",
    "enterprise_nature_status", "enterprise_nature_display",
    "recruiting_organization_id", "recruiting_organization_name",
    "recruiting_organization_type", "job_display_subject", "source_display_subject",
})

FAYMEG_GOVERNANCE_EMAIL = "faymeg@qq.com"


def _is_faymeg_governance_admin(actor):
    return bool(
        actor
        and actor.get("role") == "superadmin"
        and str(actor.get("email") or "").strip().casefold()
        == FAYMEG_GOVERNANCE_EMAIL
    )


def _resolve_public_reference(kind, value, *, hybrid=True):
    return store.resolve_public_reference(kind, value, hybrid=hybrid)


def _jobs_catalog_total(catalog_stats, stats_freshness, *, hybrid, filtered,
                        filtered_total):
    """Choose a catalog total without calculating one inside a filtered request."""
    total = None
    if not (stats_freshness or {}).get("stale"):
        total = (catalog_stats or {}).get("visibleRows")
    if total is None:
        total = store.peek_cached_public_opportunity_total(hybrid=hybrid)
    if total is None and not filtered:
        total = filtered_total
    return total


def _job_public(job, include_internal=False, full_content_access=False, list_view=False):
    """Stable v2 representation; never includes user data from another account."""
    if not job: return None
    out = dict(job)
    if "canonical_employer_id" not in out:
        out = store.with_company_organization_contract(out)
    # Every job/detail path, including already-projected SQL rows, passes the
    # same subject-name quality gate.  Raw option IDs remain in lineage only.
    out = public_contracts.sanitize_public_subject_fields(out)
    pending_canonical_subject = bool(
        out.get("canonical_employer_id")
        and out.get("enterprise_nature_status") in store.company_org.PENDING_STATUSES
    )
    if pending_canonical_subject:
        out["canonical_employer_name"] = "规范主体待确认"
        out["job_display_subject"] = "岗位展示主体待确认"
        out["source_display_subject"] = "来源主体待确认"
        if "recruiting_organization_name" in out:
            out["recruiting_organization_name"] = "招聘组织待确认"
    pending_subject = pending_canonical_subject or (
        out.get("job_display_subject") == "岗位展示主体待确认"
    )
    for key, fallback in (("sources", []), ("jiebie_years", [])):
        if isinstance(out.get(key), str):
            try: out[key] = json.loads(out[key] or "[]")
            except Exception: out[key] = fallback
    for key in ("directions", "display_locations", "recruitment_targets",
                "graduation_cohorts", "apply_urls"):
        if key in out and not isinstance(out.get(key), list):
            out[key] = []
    if not str(out.get("requirements") or "").strip() and out.get("enriched_requirements"):
        out["requirements"] = out.get("enriched_requirements")
    out.pop("enriched_requirements", None)
    if isinstance(out.get("skills"), str):
        try: out["skills"] = json.loads(out.get("skills") or "[]")
        except Exception: out["skills"] = []
    if isinstance(out.get("recruitment_cohort_labels"), str):
        try: out["recruitment_cohort_labels"] = json.loads(
            out.get("recruitment_cohort_labels") or "[]")
        except Exception: out["recruitment_cohort_labels"] = []
    if isinstance(out.get("eligibility_evidence"), str):
        try: out["eligibility_evidence"] = json.loads(
            out.get("eligibility_evidence") or "{}")
        except Exception: out["eligibility_evidence"] = {}
    # Spreadsheet select values can arrive as provider-internal ``opt...``
    # identifiers.  Preserve them in source lineage, but never expose them as
    # business facts.  Empty results intentionally remain missing so the
    # public status contract reports that information still needs evidence.
    for key in ("company", "company_zh", "position", "position_zh",
                "location", "location_zh", "batch", "employment_type"):
        if key in out:
            value = public_contracts.sanitize_public_text(out.get(key))
            out[key] = ("" if public_contracts.is_internal_identifier_like(value)
                        else value)
    # A raw legacy or Hybrid fallback that sanitizes to nothing is not a
    # confirmed public location.  Treat it exactly as a pending governance
    # field so it neither renders blank nor claims a concrete city status.
    location_missing_after_sanitization = (
        "location" in out and not str(out.get("location") or "").strip())
    if not str(out.get("company") or "").strip():
        out["company"] = "企业未公开"
    for key in ("accepts_current_students", "accepts_fresh_graduates",
                "accepts_past_graduates"):
        if key in out and out[key] is not None:
            out[key] = bool(out[key])
    out["company_nature"] = store.extract_company_nature(out.get("industry") or "", out.get("company_nature") or "")
    # New queries project governance aliases.  Older 0029 (or pre-0030) app
    # queries do not select those columns; preserve their legacy values during
    # the additive migration window instead of converting every result to a
    # pending placeholder.
    # The additive CTE keeps the governance alias columns in its SELECT list
    # even when the fact table is unavailable, in which case old 0029 rows
    # carry those aliases as NULL.  Presence of a column alone therefore
    # cannot distinguish an active 0030 projection from the legacy fallback.
    governance_projection_present = any(
        key in out and out.get(key) is not None
        for key in ("governance_industry", "governance_industry_status",
                    "job_work_location_status"))
    if governance_projection_present:
        if str(out.get("governance_industry") or "").strip():
            out["industry"] = out["governance_industry"]
        out["industry_status"] = str(
            out.get("governance_industry_status") or out.get("industry_status")
            or "PENDING_REVIEW").strip().upper()
        if out["industry_status"] != "CONFIRMED":
            out["industry"] = governance_facts.INDUSTRY_PENDING_LABEL
        if str(out.get("governance_industry") or "").strip():
            out["company_nature"] = store.extract_company_nature(
                out.get("industry") or "", out.get("company_nature") or "")
    else:
        out["industry_status"] = str(
            out.get("industry_status") or
            ("CONFIRMED" if str(out.get("industry") or "").strip() else "PENDING_REVIEW")
        ).strip().upper()
    out.pop("governance_industry", None)
    out.pop("governance_industry_status", None)
    out["industry"] = public_contracts.sanitize_public_text(
        store.clean_industry_label(out.get("industry") or ""))
    if public_contracts.is_internal_identifier_like(out["industry"]):
        out["industry"] = ""
    if out["industry_status"] != "CONFIRMED" or not out["industry"]:
        if out["industry_status"] == "CONFIRMED":
            out["industry_status"] = "PENDING_REVIEW"
        out["industry"] = governance_facts.INDUSTRY_PENDING_LABEL
    if governance_projection_present:
        out["job_work_location_status"] = str(
            out.get("job_work_location_status") or "PENDING_REVIEW").strip().upper()
        if location_missing_after_sanitization:
            out["job_work_location_status"] = "PENDING_REVIEW"
        if (out["job_work_location_status"] != "CONFIRMED"
                or not str(out.get("location") or "").strip()):
            if out["job_work_location_status"] == "CONFIRMED":
                out["job_work_location_status"] = "PENDING_REVIEW"
            out["location"] = governance_facts.JOB_LOCATION_PENDING_LABEL
    else:
        out["job_work_location_status"] = str(
            out.get("job_work_location_status") or
            ("CONFIRMED" if str(out.get("location") or "").strip() else "PENDING_REVIEW")
        ).strip().upper()
        if location_missing_after_sanitization:
            out["job_work_location_status"] = "PENDING_REVIEW"
        if (out["job_work_location_status"] != "CONFIRMED"
                or not str(out.get("location") or "").strip()):
            if out["job_work_location_status"] == "CONFIRMED":
                out["job_work_location_status"] = "PENDING_REVIEW"
            out["location"] = governance_facts.JOB_LOCATION_PENDING_LABEL
    out["facts_verified"] = bool(
        out["industry_status"] == "CONFIRMED"
        and str(out.get("company_nature") or "").strip()
        and str(out.get("industry_basis") or "").strip()
        and str(out.get("company_nature_basis") or "").strip()
    )
    out["direction"], out["direction_inferred"] = _infer_job_direction(out)
    # 推荐查询可能在缓存任务完成前返回刚同步的英文岗位；标题词典可即时提供
    # 保守中文检索层。完整官网要求译文仍只读取带哈希的持久缓存。
    if not str(out.get("company_zh") or "").strip():
        out["company_zh"] = job_translation.company_translation(out.get("company"))
    if not str(out.get("position_zh") or "").strip():
        out["position_zh"] = job_translation.title_translation(out.get("position"))
    if not str(out.get("location_zh") or "").strip():
        out["location_zh"] = job_translation.location_translation(out.get("location"))
    out["translation_available"] = bool(
        str(out.get("company_zh") or "").strip()
        or str(out.get("position_zh") or "").strip()
        or str(out.get("location_zh") or "").strip()
        or str(out.get("requirements_zh") or "").strip()
    )
    for key in ("needs_information", "qualification_unknown", "status_unknown"):
        if key in out:
            out[key] = bool(out[key])
    # One stable user-facing status supplements the legacy boolean flags.  It
    # is computed at the backend boundary so SQLite and PostgreSQL expose the
    # same value even when a migrated row has not yet been backfilled.
    if not str(out.get("user_display_status") or "").strip():
        out["user_display_status"] = public_contracts.compute_user_display_status(
            out, out.get("qualification_status") or "UNCERTAIN")
    for key in ("eligibility_status", "fresh_graduate_status",
                "previous_graduate_status", "current_student_status"):
        if key in out and not str(out.get(key) or "").strip():
            out[key] = "UNKNOWN"
    # VIP 推荐已经在岗位级质量门槛处确认了目标边界；不要在序列化时把
    # “研究岗/业务方向”等非典型岗位名重新降回待整理。
    if out.get("recommendation_target") in ("atomic", "opening"):
        out["record_kind"] = "atomic"
    else:
        out["record_kind"] = store.classify_record_kind(out.get("position"), out.get("company"))
    out.pop("job_collection", None)
    # This projection-only marker controls Hybrid precedence and must never
    # become a public API field.
    out.pop("job_work_location_governance_fact_present", None)
    out = enterprise_access.redact_job(
        out, entitled=bool(full_content_access or include_internal))
    out["enterprise_nature_display"] = store.company_org.display_enterprise_nature(
        out.get("enterprise_nature"), out.get("enterprise_nature_status"))
    # ``enterprise_nature`` remains the nullable governance value.  The legacy
    # public alias is display-only and must never be blank, so older clients do
    # not need to guess whether null means pending or a serializer omission.
    out["company_nature"] = out["enterprise_nature_display"]
    # Raw location is retained only to keep legacy filtering/search semantics
    # during the additive governance rollout; it is never a public fallback.
    out.pop("_governance_raw_location", None)
    if pending_subject:
        out["apply_url"] = None
        out["apply_urls"] = []
        for key in ("notice_url", "enrichment_source_url",
                    "enterprise_nature_evidence_url"):
            out.pop(key, None)
    if not include_internal:
        # 来源标识、合并键和内部推断标记仅限管理员。
        # 这里在 API 边界删除，不依赖前端隐藏。
        for key in ("sources", "source_id", "source_job_key", "job_key", "job_version",
                    "deadline_raw", "deadline_evidence", "notice_url", "direction_inferred",
                    "enrichment_source_url", "enrichment_status", "enrichment_error",
                    "company_nature_basis", "industry_basis", "root_job_id",
                    "hybrid_canonical_job_id", "company_quality_rank"):
            out.pop(key, None)
        out.pop("legacy_enterprise_nature", None)
        for key in ("enterprise_nature_evidence_type",
                    "enterprise_nature_evidence_url",
                    "enterprise_nature_evidence_detail",
                    "enterprise_nature_evidence_captured_at",
                    "enterprise_nature_evidence_confidence",
                    "enterprise_nature_rule_version"):
            out.pop(key, None)
    if list_view:
        out = {key: value for key, value in out.items()
               if key in _JOB_LIST_PUBLIC_FIELDS}
    return public_contracts.publicize_record_identifiers(out)

def _jobs_public(items, include_internal=False, full_content_access=False):
    return [_job_public(item, include_internal=include_internal,
                        full_content_access=full_content_access)
            for item in (items or [])]

def _public_job_target_visible(actor, is_superadmin, job_id):
    """Apply the same Hybrid public target scope to direct job-id actions."""
    import hybrid_jobs
    if not hybrid_jobs.enabled_for(actor, is_admin=is_superadmin):
        return True
    return store.is_public_opportunity_target(job_id, hybrid=True)

def _company_public(company):
    """Public company representation shared by every authenticated role."""
    if not company:
        return None
    out = dict(company)
    # Quality workflow state belongs to the superadmin governance endpoint.  A
    # privileged account browsing the ordinary catalog must receive the same
    # representation as every other job seeker.
    for key in ("public_quality_status", "public_quality_reasons",
                "public_quality_rule_version", "public_quality_evidence",
                "public_quality_updated_at", "public_tier", "public_tier_reasons",
                "public_tier_evidence", "public_tier_rule_version",
                "public_tier_updated_at", "profile_completeness_score",
                "source_reliability_score", "brand_priority", "brand_priority_rationale",
                "brand_priority_source", "company_quality_score",
                "has_verified_active_openings", "active_opening_count",
                "official_source_reliability", "last_verified_at", "final_sort_reason",
                "mapping_status", "canonical_name", "original_name", "source_names",
                "employer_status"):
        out.pop(key, None)
    # Keep nullable governance values separate from their display aliases.
    # Every public route receives an explicit pending label for unresolved core
    # fields; no evidence row or confirmed status is synthesized.
    def _text_or_none(value):
        value = str(value or "").strip()
        return value or None

    name_status = str(out.get("company_name_status") or "VERIFIED").strip().upper()
    if name_status not in ("VERIFIED", "NAME_PENDING", "ENTITY_REVIEW"):
        name_status = "VERIFIED"
    out["company_name_status"] = name_status
    if name_status == "NAME_PENDING":
        # Technical identifiers remain lineage-only.  Pending entities can be
        # inspected through the explicit status filter without leaking the raw
        # canonical key as a company name.
        out["company"] = "公司名称待确认"
        out["company_name"] = "公司名称待确认"
        out["summary_text"] = "公司主体名称待核验，公开招聘信息仍可查看。"
    else:
        out["company_name"] = _text_or_none(out.get("company_name") or out.get("company"))
        if name_status == "ENTITY_REVIEW":
            out["company_name_review_label"] = "主体待确认"
    if out.get("company") == "公司名称待确认":
        out["company_name_status"] = "NAME_PENDING"
        out["company_name_review_label"] = "主体待确认"
    industry = public_contracts.sanitize_public_text(out.get("industry"))
    if public_contracts.is_internal_identifier_like(industry):
        industry = ""
    industry_status = str(
        out.get("industry_status")
        or ("CONFIRMED" if industry else "PENDING_REVIEW")
    ).strip().upper()
    if industry_status != "CONFIRMED" or not industry:
        if industry_status == "CONFIRMED":
            industry_status = "PENDING_REVIEW"
        industry = governance_facts.INDUSTRY_PENDING_LABEL
    out["industry_status"] = industry_status
    out["industry"] = industry
    out["canonical_employer_id"] = _text_or_none(
        out.get("canonical_employer_id") or out.get("company_key"))
    out["canonical_employer_name"] = _text_or_none(
        out.get("canonical_employer_name") or out.get("company_name")
        or out.get("company"))
    out["entity_type"] = _text_or_none(out.get("entity_type")) or "OTHER"
    status = _text_or_none(out.get("enterprise_nature_status")) or "PENDING_REVIEW"
    subject_gate_status = status
    out["enterprise_nature_status"] = status
    explicit = status in store.company_org.EXPLICIT_STATUSES
    nature = (_text_or_none(out.get("enterprise_nature")) if explicit else None)
    if nature not in store.company_org.ENTERPRISE_NATURES:
        nature = None
        if explicit:
            status = "PENDING_REVIEW"
            out["enterprise_nature_status"] = status
    out["enterprise_nature"] = nature
    out["enterprise_nature_display"] = store.company_org.display_enterprise_nature(
        out["enterprise_nature"], status)
    out["company_nature"] = out["enterprise_nature_display"]
    out["ownership_type"] = out["enterprise_nature_display"]
    out.setdefault("recruiting_organization_id", None)
    out.setdefault("recruiting_organization_name", None)
    out.setdefault("recruiting_organization_type", None)
    out.setdefault("job_display_subject", out["canonical_employer_name"])
    out.setdefault("source_display_subject", out["canonical_employer_name"])
    # Preserve the existing empty-string representation for location fields;
    # it is explicitly allowed by the contract and avoids breaking legacy
    # clients while the new aliases remain stable.
    out["company_location"] = _text_or_none(out.get("company_location")) or ""
    out["company_location_type"] = _text_or_none(
        out.get("company_location_type") or out.get("location_type")) or ""
    out["company_location_verified"] = bool(
        out["company_location"] and out["company_location_type"])
    regions = out.get("recruitment_regions")
    if isinstance(regions, str):
        try:
            regions = json.loads(regions or "[]")
        except (TypeError, ValueError):
            regions = []
    out["recruitment_regions"] = [str(value).strip() for value in (regions or [])
                                    if str(value).strip()]
    public_job_count = out.get("public_job_count")
    if public_job_count is None:
        # A missing live public projection is unknown, not zero and never a
        # reason to resurrect the legacy root/cache ``job_count``.
        out["public_job_count"] = None
        out["job_count"] = None
    else:
        out["public_job_count"] = int(public_job_count)
        # Compatibility alias with exactly the same public-job semantics.
        out["job_count"] = out["public_job_count"]
    out["active_job_count"] = int(out.get("active_job_count") or 0)
    if out.get("visible_job_count") is None:
        out["visible_job_count"] = out["public_job_count"]
    elif out.get("visible_job_count") is not None:
        out["visible_job_count"] = int(out["visible_job_count"])
    out["historical_job_count"] = int(out.get("historical_job_count") or 0)
    out["urgent_count"] = int(out.get("urgent_count") or 0)
    out["is_watched"] = bool(out.get("is_watched"))
    # Evidence provenance and verification timestamps are governance fields;
    # ordinary company APIs expose only the derived boolean above.
    out.pop("company_location_source", None)
    out.pop("company_location_verified_at", None)
    # All derived fields are now present.  Apply the subject contract last so
    # no compatibility fallback can reintroduce a raw option ID after the
    # initial validation pass.
    out = public_contracts.sanitize_public_subject_fields(out)
    pending_canonical_subject = bool(
        out.get("canonical_employer_id")
        and subject_gate_status in store.company_org.PENDING_STATUSES
    )
    if pending_canonical_subject:
        out["company"] = "公司名称待确认"
        out["company_name"] = "公司名称待确认"
        out["canonical_employer_name"] = "规范主体待确认"
        out["job_display_subject"] = "岗位展示主体待确认"
        out["source_display_subject"] = "来源主体待确认"
        if "recruiting_organization_name" in out:
            out["recruiting_organization_name"] = "招聘组织待确认"
        out["aliases"] = []
    if out.get("company") == "公司名称待确认":
        out["company_name_status"] = "NAME_PENDING"
        out["company_name_review_label"] = "主体待确认"
    out["summary_text"] = public_contracts.sanitize_public_summary(
        out.get("summary_text"), out)
    out.pop("summary_source_record", None)
    if pending_canonical_subject:
        out.pop("summary_source_url", None)
        out.pop("official_sources", None)
    return public_contracts.publicize_record_identifiers(out)


def _public_organization_option(item):
    """Apply the same subject contract to organization filter/detail rows."""
    return public_contracts.sanitize_public_subject_option(item)


def _application_public(item):
    if not item:
        return None
    out = public_contracts.sanitize_public_subject_fields(dict(item))
    out.pop("user_id", None)
    return public_contracts.publicize_record_identifiers(out)


def _account_export_public(payload):
    """Remove database identities from the self-service download."""
    out = json.loads(json.dumps(payload or {}, ensure_ascii=False, default=str))
    account = out.get("account")
    if isinstance(account, dict):
        account.pop("user_id", None)
    profile = out.get("profile")
    if isinstance(profile, dict):
        profile.pop("user_id", None)
    for key, kind in (
        ("applications", "job"),
        ("resumeAnalyses", "job"),
        ("jobFeedback", "job"),
    ):
        rows = out.get(key)
        if not isinstance(rows, list):
            continue
        cleaned = []
        for row in rows:
            item = dict(row or {})
            item.pop("user_id", None)
            if item.get("job_id"):
                item["job_id"] = public_contracts.publicize_record_identifiers(
                    {"job_id": item["job_id"]})["job_id"]
            cleaned.append(public_contracts.sanitize_public_subject_fields(item))
        out[key] = cleaned
    for row in out.get("resumes") or []:
        if not isinstance(row, dict):
            continue
        row.pop("user_id", None)
        row.pop("source_resume_id", None)
        if row.get("target_job_id"):
            row["target_job_id"] = public_contracts.publicize_record_identifiers(
                {"job_id": row["target_job_id"]})["job_id"]
        if row.get("target_company"):
            row["target_company"] = public_contracts.public_subject_display(
                row["target_company"], {}, "company")
    for row in out.get("companyWatches") or []:
        if not isinstance(row, dict):
            continue
        row.pop("user_id", None)
        if row.get("company_key"):
            row["company_key"] = public_contracts.publicize_record_identifiers(
                {"company_key": row["company_key"]})["company_key"]
        if row.get("company"):
            row["company"] = public_contracts.public_subject_display(
                row["company"], {}, "company")
    for rows in out.values():
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict):
                    row.pop("user_id", None)
    return out


def _resume_public(item):
    if not item:
        return None
    out = dict(item)
    out.pop("user_id", None)
    out.pop("source_resume_id", None)
    if out.get("target_job_id"):
        out["target_job_id"] = public_contracts.publicize_record_identifiers(
            {"job_id": out["target_job_id"]})["job_id"]
    if out.get("target_company"):
        out["target_company"] = public_contracts.public_subject_display(
            out["target_company"], {}, "company")
    return out


def _today_diffs_public(items):
    return [public_contracts.publicize_record_identifiers(
        public_contracts.sanitize_public_subject_fields(dict(item or {})))
        for item in (items or [])]

def _admin_user_public(item):
    """管理员用户目录的唯一输出契约；不返回密码、画像或简历正文。"""
    item = item or {}
    return {
        "userId": item.get("user_id"),
        "email": item.get("email"),
        "displayName": item.get("display_name"),
        "role": item.get("role"),
        "membershipTier": item.get("membership_tier"),
        "membershipExpiresAt": item.get("membership_expires_at"),
        "membershipActive": bool(item.get("membership_active")),
        "accountStatus": item.get("account_status"),
        "createdAt": item.get("created_at"),
        "lastActiveAt": item.get("last_active_at"),
        "applicationCount": int(item.get("application_count") or 0),
        "resumeCount": int(item.get("resume_count") or 0),
    }

def _match_public(match):
    """Return the signed-in user's structured match result in a frontend-safe shape."""
    if not match: return None
    out = dict(match)
    for key, fallback in (("reasons", []), ("gaps", []),
                          ("capability_evidence", {}), ("preference_evidence", {})):
        if isinstance(out.get(key), str):
            try: out[key] = json.loads(out[key] or ("[]" if isinstance(fallback, list) else "{}"))
            except Exception: out[key] = fallback
    # These versions are internal cache controls rather than product information.
    for key in ("user_id", "job_version", "profile_version", "preference_version", "model_version"):
        out.pop(key, None)
    return out


def _profile_public(profile):
    if not profile:
        return None
    out = dict(profile)
    out.pop("user_id", None)
    return out

def _json_default(value):
    """Serialize backend-specific scalar types the stdlib encoder cannot handle.

    PostgreSQL (psycopg) returns ``decimal.Decimal`` for ``NUMERIC`` columns and
    native ``datetime``/``date`` objects, whereas SQLite hands back ``int``/
    ``float``/``str`` for the same logical values.  To keep the JSON payload
    identical across both backends we normalise here:

    - ``Decimal`` with an integral value  -> ``int`` (e.g. counts / totals)
    - ``Decimal`` with a fractional value -> ``float`` (e.g. scores)
    - ``datetime``/``date``/``time``      -> ISO-8601 string
    - ``bytes``/``bytearray``             -> UTF-8 text (lossy replacement)

    Anything else keeps raising ``TypeError`` so genuinely unserialisable
    objects are still surfaced instead of being silently swallowed.
    """
    import decimal
    if isinstance(value, decimal.Decimal):
        if value == value.to_integral_value():
            return int(value)
        return float(value)
    if isinstance(value, (datetime.datetime, datetime.date, datetime.time)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode("utf-8", "replace")
    raise TypeError(
        f"Object of type {type(value).__name__} is not JSON serializable")

def _send_json(h, code, obj, extra=None):
    body = json.dumps(obj, ensure_ascii=False, default=_json_default).encode("utf-8")
    h.send_response(code)
    h.send_header("Content-Type", "application/json; charset=utf-8")
    h.send_header("X-Robots-Tag", "noindex, nofollow, noarchive, nosnippet")
    h.send_header("Cache-Control", "private, no-store")   # v4.2.1: 动态JSON不缓存
    h.send_header("Pragma", "no-cache")
    h.send_header("X-Frame-Options", "DENY")
    h.send_header("Content-Security-Policy", "frame-ancestors 'none'")
    h.send_header("Access-Control-Allow-Origin", config.ALLOWED_ORIGIN)
    h.send_header("Access-Control-Allow-Credentials", "true")
    h.send_header("Access-Control-Allow-Headers", "Content-Type, X-CSRF-Token")
    h.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, OPTIONS")
    if config.PERFORMANCE_METRICS_ENABLED:
        sql_metrics = db.request_sql_metrics()
        reference_metrics = public_references.request_reference_metrics()
        h.send_header(
            "Server-Timing",
            "sql;dur={sql_duration};desc=\"count={sql_count},max={sql_max}\", "
            "publicref;dur={reference_duration};desc=\"hit={reference_hit},miss={reference_miss},preload={reference_preload}\"".format(
                sql_duration=sql_metrics["duration_ms"],
                sql_count=sql_metrics["count"],
                sql_max=sql_metrics["max_duration_ms"],
                reference_duration=reference_metrics["resolve_duration_ms"],
                reference_hit=reference_metrics["cache_hit"],
                reference_miss=reference_metrics["cache_miss"],
                reference_preload=reference_metrics["preload_count"],
            ),
        )
    h.send_header("Content-Length", str(len(body)))
    if extra:
        for k, v in extra.items(): h.send_header(k, v)
    h.end_headers(); h.wfile.write(body)


def _send_bytes(h, code, body, content_type, extra=None):
    body = bytes(body or b"")
    h.send_response(code)
    h.send_header("Content-Type", content_type)
    h.send_header("X-Robots-Tag", "noindex, nofollow, noarchive, nosnippet")
    h.send_header("Cache-Control", "private, no-store")
    h.send_header("Content-Length", str(len(body)))
    h.send_header("Access-Control-Allow-Origin", config.ALLOWED_ORIGIN)
    h.send_header("Access-Control-Allow-Credentials", "true")
    if extra:
        for key, value in extra.items():
            h.send_header(key, value)
    h.end_headers()
    h.wfile.write(body)

def _send_private_png(h, path):
    try:
        with open(path, "rb") as handle:
            body = handle.read()
    except OSError:
        return _send_json(h, 404, {"error":{"code":"authorization_image_not_ready",
            "message":"授权二维码正在生成，请稍后刷新"}})
    h.send_response(200)
    h.send_header("Content-Type", "image/png")
    h.send_header("Cache-Control", "private, no-store")
    h.send_header("Pragma", "no-cache")
    h.send_header("X-Content-Type-Options", "nosniff")
    h.send_header("X-Frame-Options", "DENY")
    h.send_header("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
    h.send_header("Content-Length", str(len(body)))
    h.end_headers()
    h.wfile.write(body)

def _draft_public(d):
    """把 profile_drafts 行转成对外负载; 不暴露任何超出草稿本身的敏感字段。"""
    structured = json.loads(d.get("structured") or "{}")
    return {
        "mode": d.get("mode"),
        "status": d.get("status"),
        "raw_summary": d.get("raw_summary", ""),
        "structured": structured,
        "created_at": d.get("created_at"),
    }


def _profile_payload(uid, is_vip):
    """Current-user-only profile plus an explainable readiness diagnosis."""
    profile = store.get_profile(uid)
    recommendations = store.get_profile_recommendation_preview(uid) if profile and is_vip else []
    insights = scoring.build_profile_insights(profile, recommendations, vip_unlocked=is_vip)
    if not is_vip:
        # 证据级优势/缺口诊断属于 VIP 决策能力，在 API 边界脱敏。
        insights = dict(insights)
        insights["strengths"] = []
        insights["blindSpots"] = []
        insights["premiumLocked"] = True
    return {"profile":_profile_public(profile), "hasProfile":profile is not None, "insights":insights,
            "analysisStatus":store.get_profile_analysis(uid)}


def _validated_profile_fields(payload, current=None):
    forbidden = {"role", "tier", "membership_tier", "permissions",
                 "account_status", "user_id"}
    if forbidden.intersection(payload or {}):
        raise store.ProfileValidationError(
            "protected_profile_field", "画像接口不能修改账号角色、会员或权限")
    preferences = store.normalize_profile_preferences(
        dict(payload or {}), current=current)
    return store.normalize_profile_graduation(
        preferences, current=current, strict=True)

def _send_html(h, html, code=200):
    body = html.encode("utf-8")
    h.send_response(code)
    h.send_header("Content-Type", "text/html; charset=utf-8")
    h.send_header("X-Robots-Tag", "noindex, nofollow, noarchive, nosnippet")   # v4.2.1: HTML也不索引
    h.send_header("Cache-Control", "private, no-store")   # v4.2.1: 动态HTML不缓存
    h.send_header("Pragma", "no-cache")
    h.send_header("X-Frame-Options", "DENY")
    h.send_header("Content-Security-Policy",
                  "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                  "img-src 'self' data:; frame-ancestors 'none'")
    h.send_header("Access-Control-Allow-Origin", config.ALLOWED_ORIGIN)
    h.send_header("Content-Length", str(len(body)))
    h.end_headers(); h.wfile.write(body)

def _client_ip(req):
    # v4.2.1: 仅当 TCP 对端为可信反代(127.0.0.1/::1)时信任 X-Forwarded-For;
    # 否则使用对端地址, 防止客户端伪造 XFF 改变限流身份。
    peer = req.client_address[0]
    if peer in ("127.0.0.1", "::1"):
        fwd = req.headers.get("X-Forwarded-For", "")
        if fwd:
            return fwd.split(",")[0].strip()
    return peer

def _session_of(req):
    cookie = req.headers.get("Cookie", "")
    m = [p.strip() for p in cookie.split(";") if p.strip().startswith("sid=")]
    return m[0].split("=", 1)[1].strip() if m else None

def _cookie_header(signed_sid, max_age=86400):
    parts = [f"sid={signed_sid}", "Path=/", "HttpOnly", "SameSite=Lax", f"Max-Age={max_age}"]
    if SECURE_COOKIE:
        parts.append("Secure")
    return "; ".join(parts)

class Handler(BaseHTTPRequestHandler):
    _SYNC_UPLOAD_LOCK = threading.RLock()
    def log_message(self, *a): pass

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", config.ALLOWED_ORIGIN)
        self.send_header("Access-Control-Allow-Credentials", "true")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-CSRF-Token")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, OPTIONS")
        self.end_headers()

    def _body_raw(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        raw = self.rfile.read(n) if n else b""
        try:
            parsed = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            parsed = {}
        return raw, parsed

    def _body(self):
        _, p = self._body_raw()
        return p

    # ---- 鉴权辅助 ----
    def _require_session(self):
        sid = _session_of(self)
        if not sid:
            _send_json(self, 401, {"error": "no_session"})
            return None, True
        s = store.get_session(sid)
        if not s:
            _send_json(self, 403, {"error": "session_invalid"})
            return None, True
        return s, None

    def _require_csrf(self, s):
        csrf = self.headers.get("X-CSRF-Token", "")
        if not auth.verify_csrf(csrf, s.get("csrf_token")):
            return _send_json(self, 403, {"error": "csrf_invalid"})
        return None

    def _optional_session(self):
        sid = _session_of(self)
        if not sid: return None
        return store.get_session(sid)

    def _require_session_or_redirect(self):
        """页面用: 未登录跳转 /login; 返回 (session_or_None, redirected_bool)。"""
        login_path = "/login?" + urllib.parse.urlencode({"next": self.path})
        sid = _session_of(self)
        if not sid:
            self._redirect(login_path)
            return None, True
        s = store.get_session(sid)
        if not s:
            self._redirect(login_path)
            return None, True
        return s, False

    def _rate(self, bucket, key):
        """检查限流并消费一次计数; 超限返回 (False, retry_after) 并审计失败。
        v4.2.1: 允许后立即 rate_record 消费一次计数, 修复读取端点计数长期为0。"""
        allowed, retry = store.rate_allowed(bucket, key)
        if not allowed:
            store.rate_note_failure(bucket, key, ip=_client_ip(self))
            return False, retry
        store.rate_record(bucket, key)   # 消费一次计数(滑动窗口)
        return True, 0

    def _redirect(self, location):
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _norm_profile_fields(self, fields):
        """把画像表单字段规整为 DB 存储形态(列表/字典/布尔)。"""
        for jk in ("intent_positions","intent_industries","intent_cities","excluded_positions",
                   "value_priorities"):
            v = fields.get(jk)
            if isinstance(v, str):
                fields[jk] = [x.strip() for x in v.split(",") if x.strip()]
        for bk in ("accept_sales","accept_travel","accept_onsite","accept_shift"):
            if bk in fields:
                fields[bk] = 1 if fields.get(bk) else 0
        exp = fields.get("experiences")
        if isinstance(exp, str):
            fields["experiences"] = [x.strip() for x in exp.split("\n") if x.strip()]
        elif exp is None:
            fields["experiences"] = []
        lang = fields.get("languages")
        if isinstance(lang, str):
            try: fields["languages"] = json.loads(lang) if lang.strip() else {}
            except Exception: fields["languages"] = {}
        elif lang is None:
            # 客户端未显式提交 languages 时移除该键, 使 upsert_profile 能从 self_intro 兜底抽取
            # (若强制置 {} 会覆盖自我介绍中的语言信息, 令自动抽取成为死代码)。
            fields.pop("languages", None)
        w = fields.get("pref_weights")
        if isinstance(w, str):
            try: fields["pref_weights"] = json.loads(w) if w.strip() else {}
            except Exception: fields["pref_weights"] = {}
        elif w is None:
            fields["pref_weights"] = {}
        return fields

    # ---------------- GET ----------------
    def do_GET(self):
        if config.PERFORMANCE_METRICS_ENABLED:
            db.begin_request_sql_metrics()
            public_references.begin_request_reference_metrics()
        try:
            u = urllib.parse.urlparse(self.path)
            if u.path == "/robots.txt":
                # v4.2.1: 标准根路径 robots.txt(未登录也返回200, 不跳转)
                body = b"User-agent: *\nDisallow: /\n"
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers(); self.wfile.write(body)
                return
            if u.path == "/api/health":
                ok, detail = store.health_check_rw()
                mode = scoring.deepseek_mode()   # 仅真实成功才算 deepseek, 不凭密钥存在谎称(验收 #四.8)
                # v4.2.1: 最小化 health(不返回 db 路径/deploy_kind/deepseek_configured 等内部状态)
                return _send_json(self, 200 if ok else 500,
                    {"ok": ok, "mode": mode, "version": config.MODEL_VERSION})
            if u.path == "/api/meta":
                mode = scoring.deepseek_mode()   # 同上, 不凭密钥存在谎称(验收 #四.8)
                # v4.2.1: 最小化 meta(不返回 deepseek_configured/allowed_origin 等非必要状态)
                return _send_json(self, 200, {"domain": config.DOMAIN,
                    "mode": mode, "model_version": config.MODEL_VERSION})
            if u.path == "/api/robots.txt":
                return _send_json(self, 200, {"robots": "User-agent: *\nDisallow: /api/\nDisallow: /static/\n"})
            if u.path.startswith("/static/"):
                return self._static(u.path)
            # ---- /api/v2/session 允许匿名访问(首页公开入口需要 bootstrap) ----
            if u.path == "/api/v2/session":
                s = self._optional_session()
                actor = store.get_user_by_id(s["user_id"]) if s else None
                is_admin = bool(actor and actor.get("role") in ("admin", "superadmin"))
                is_superadmin = bool(actor and actor.get("role") == "superadmin")
                is_governance_admin = _is_faymeg_governance_admin(actor)
                is_vip = store.is_vip_user(actor) if actor else False
                return _send_json(self, 200, {
                    "authenticated": bool(actor),
                    "user": {
                        "displayName": actor.get("display_name", "") if actor else "",
                        "email": actor.get("email", "") if actor else "",
                        "role": actor.get("role", "user") if actor else "user",
                        "membershipTier": "vip" if is_vip else "free",
                        "membershipExpiresAt": actor.get("membership_expires_at") if actor else None,
                    },
                    "features": {"admin": is_admin, "vipMatching": is_vip, "profileIntelligence": is_vip,
                                 "resumeManagement": is_vip, "targetedResume": is_vip,
                                 "superadmin": is_superadmin,
                                 "sourceManagement": is_governance_admin,
                                 "companyGovernance": is_governance_admin,
                                 "companyMonitoring": True, "emailAlerts": is_vip,
                                 "freshGraduateView": config.ENABLE_FRESH_GRADUATE_VIEW,
                                 "previousGraduateView": config.ENABLE_PREVIOUS_GRADUATE_VIEW,
                                 "audienceFiltering": config.ENABLE_AUDIENCE_FILTERING,
                                 "hybridRead": config.ENABLE_HYBRID_JOB_READ},
                    "csrfToken": s.get("csrf_token", "") if s else "",
                })
            # ---- API(除公开探活外均需登录) ----
            if u.path.startswith("/api/"):
                s, err = self._require_session()
                if err: return
                uid = s["user_id"]
                actor = store.get_user_by_id(uid)
                is_admin = bool(actor and actor.get("role") in ("admin", "superadmin"))
                is_superadmin = bool(actor and actor.get("role") == "superadmin")
                is_governance_admin = _is_faymeg_governance_admin(actor)
                is_vip = store.is_vip_user(actor)
                sensitive_governance_get = (
                    (u.path.startswith("/api/v2/admin/")
                     and u.path != "/api/v2/admin/users")
                    or u.path in ("/api/source-monitor", "/api/sources")
                )
                if sensitive_governance_get and not is_governance_admin:
                    return _send_json(self, 403, {"error":{
                        "code":"faymeg_governance_required",
                        "message":"仅指定治理管理员可查看原始岗位与来源数据"}})
                if u.path == "/api/v2/session":
                    return _send_json(self, 200, {
                        "user": {
                            "displayName": actor.get("display_name", "") if actor else "",
                            "email": actor.get("email", "") if actor else "",
                            "role": actor.get("role", "user") if actor else "user",
                            "membershipTier": "vip" if is_vip else "free",
                            "membershipExpiresAt": actor.get("membership_expires_at") if actor else None,
                        },
                        "features": {"admin": is_admin, "vipMatching": is_vip, "profileIntelligence": is_vip,
                                     "resumeManagement": is_vip, "targetedResume": is_vip,
                                     "superadmin": is_superadmin,
                                     "sourceManagement": is_governance_admin,
                                     "companyGovernance": is_governance_admin,
                                     "companyMonitoring": True, "emailAlerts": is_vip,
                                     "freshGraduateView": config.ENABLE_FRESH_GRADUATE_VIEW,
                                     "previousGraduateView": config.ENABLE_PREVIOUS_GRADUATE_VIEW,
                                     "audienceFiltering": config.ENABLE_AUDIENCE_FILTERING,
                                     "hybridRead": config.ENABLE_HYBRID_JOB_READ},
                        "csrfToken": s.get("csrf_token", ""),
                    })
                if u.path == "/api/v2/admin/source-monitor":
                    if not is_admin:
                        return _send_json(self, 403, {"error":{"code":"admin_required",
                            "message":"仅管理员可查看来源监控"}})
                    import source_monitor
                    return _send_json(self, 200, source_monitor.dashboard())
                if u.path == "/api/v2/admin/sources":
                    if not is_superadmin:
                        return _send_json(self, 403, {"error":{"code":"superadmin_required",
                            "message":"仅超级管理员可查看来源链接与授权健康状态"}})
                    import source_authorization
                    import source_migration
                    import source_registry
                    import source_orchestrator
                    import graduate_data
                    items = store.get_source_management_rows()
                    protected = [item for item in items if item.get("requiresLogin")]
                    company_sources = store.get_company_source_registry_rows()
                    discovery_candidates = store.list_source_discovery_candidates("pending", limit=100)
                    discovery_summary = store.count_source_discovery_candidates("pending")
                    return _send_json(self, 200, {
                        "items": items,
                        "companySources": company_sources,
                        "sourceDiscovery": {
                            "pending": discovery_candidates,
                            "pendingCount": discovery_summary["total"],
                            "pendingCompanyCount": discovery_summary["companies"],
                            "catalog": source_registry.adapter_catalog(),
                        },
                        "ingestionAudit": store.get_source_ingestion_audit(),
                        "consistencyAudit": store.get_catalog_consistency_audit(),
                        "companyVisibilityAudit": store.get_company_visibility_audit(),
                        "orchestrationSummary": source_orchestrator.orchestration_summary(
                            company_sources),
                        "ownershipMigration": {
                            "metrics": source_migration.dashboard_metrics(),
                            "batch": source_migration.batch_report(limit=20),
                        },
                        "graduateEmployment": graduate_data.dashboard_metrics(),
                        "monitoringCoverage": {
                            "registered": len(protected),
                            "accessVerified": sum(
                                item.get("accessState") == "accessible" for item in protected),
                            "snapshotHealthy": sum(
                                item.get("state") == "live_ok"
                                and bool(item.get("lastSuccessAt")) for item in protected),
                            "requiresAction": sum(
                                item.get("accessState") != "accessible"
                                or item.get("state") != "live_ok" for item in protected),
                            "definition": "逐表访问验证与结构化快照成功必须分别通过",
                        },
                        "authorizationRuntime": source_authorization.runtime_status(),
                        "security": {
                            "passwordsStored": False,
                            "encryptedSessionStored": bool(config.SOURCE_AUTH_ENABLED),
                            "message": "服务端不接收第三方密码；扫码成功后保存独立密钥加密的隔离浏览器档案，可随时撤销。",
                        },
                    })
                if u.path == "/api/v2/admin/company-source-assets":
                    if not is_superadmin:
                        return _send_json(self, 403, {"error":{"code":"superadmin_required",
                            "message":"仅超级管理员可查看公司来源资产池"}})
                    q = urllib.parse.parse_qs(u.query)
                    try:
                        page = max(1, int(q.get("page", ["1"])[0]))
                        page_size = max(20, min(int(q.get("pageSize", ["100"])[0]), 200))
                    except ValueError:
                        page, page_size = 1, 100
                    return _send_json(self, 200, store.list_company_source_assets(
                        keyword=q.get("keyword", [""])[0],
                        status=q.get("status", [""])[0],
                        page=page,
                        page_size=page_size,
                    ))
                if u.path == "/api/v2/admin/catalog-consistency":
                    if not is_superadmin:
                        return _send_json(self, 403, {"error":{"code":"superadmin_required",
                            "message":"仅超级管理员可查看目录一致性审计"}})
                    return _send_json(self, 200, store.get_catalog_consistency_audit())
                if u.path == "/api/v2/admin/data-fusion":
                    if not is_superadmin:
                        return _send_json(self, 403, {"error":{"code":"superadmin_required",
                            "message":"仅超级管理员可查看岗位资产融合分析"}})
                    import data_fusion
                    return _send_json(self, 200, {
                        "dashboard": data_fusion.asset_dashboard(),
                        "scope": {
                            "mode": "shadow_asset_layer",
                            "productionReadsChanged": False,
                            "sourceImportContinues": True,
                            "qualityDefault": ["A", "B"],
                            "message": "融合结果旁路保存；未切换生产岗位主来源。",
                        },
                    })
                if u.path == "/api/v2/admin/data-tasks":
                    if not is_superadmin:
                        return _send_json(self, 403, {"error":{
                            "code":"superadmin_required",
                            "message":"仅超级管理员可查看数据处理任务"}})
                    q = urllib.parse.parse_qs(u.query)
                    return _send_json(self, 200, {
                        "items": store.list_data_enrichment_tasks(
                            operator_id=q.get("operator", [""])[0] or None,
                            status=q.get("status", [""])[0] or None),
                    })
                if u.path == "/api/v2/admin/hybrid-read":
                    if not is_superadmin:
                        return _send_json(self, 403, {"error":{"code":"superadmin_required",
                            "message":"仅超级管理员可预览混合岗位读取"}})
                    import hybrid_jobs
                    q = urllib.parse.parse_qs(u.query)
                    try:
                        page_size = max(1, min(int(q.get("pageSize", ["100"])[0]), 200))
                    except ValueError:
                        page_size = 100
                    filters = {
                        key: q.get(key, [""])[0]
                        for key in ("keyword", "company", "location", "position", "sort")
                    }
                    return _send_json(self, 200, {
                        "preview": hybrid_jobs.comparison(filters, page_size=page_size),
                        "enabledForOrdinaryUsers": config.ENABLE_HYBRID_JOB_READ,
                        "testEmails": list(config.HYBRID_READ_TEST_EMAILS),
                    })
                if u.path == "/api/v2/admin/source-discovery":
                    if not is_superadmin:
                        return _send_json(self, 403, {"error":{"code":"superadmin_required",
                            "message":"仅超级管理员可管理来源发现审核池"}})
                    q = urllib.parse.parse_qs(u.query)
                    status = q.get("status", ["pending"])[0]
                    try:
                        limit = max(1, min(int(q.get("limit", ["100"])[0]), 500))
                    except ValueError:
                        limit = 100
                    return _send_json(self, 200, {
                        "items": store.list_source_discovery_candidates(status, limit),
                        "adapterCatalog": __import__("source_registry").adapter_catalog(),
                    })
                if u.path.startswith("/api/v2/admin/company-sources/") and u.path.endswith("/sync-runs"):
                    if not is_superadmin:
                        return _send_json(self, 403, {"error":{"code":"superadmin_required",
                            "message":"仅超级管理员可查看企业来源同步审计"}})
                    source_id = urllib.parse.unquote(
                        u.path[len("/api/v2/admin/company-sources/"):-len("/sync-runs")].strip("/"))
                    return _send_json(self, 200, {
                        "items": store.list_company_source_sync_runs(source_id),
                    })
                if u.path.startswith("/api/v2/admin/source-authorizations/"):
                    if not is_superadmin:
                        return _send_json(self, 403, {"error":{"code":"superadmin_required",
                            "message":"仅超级管理员可查看来源授权会话"}})
                    suffix = u.path[len("/api/v2/admin/source-authorizations/"):].strip("/")
                    screenshot = suffix.endswith("/screenshot")
                    session_id = urllib.parse.unquote(
                        suffix[:-len("/screenshot")].strip("/") if screenshot else suffix)
                    session = store.get_source_authorization_session(session_id)
                    if not session:
                        return _send_json(self, 404, {"error":{"code":"authorization_not_found",
                            "message":"授权会话不存在或已清理"}})
                    if screenshot:
                        if session.get("status") not in ("starting", "awaiting_scan"):
                            return _send_json(self, 404, {"error":{
                                "code":"authorization_image_expired",
                                "message":"授权二维码已失效，请重新发起授权"}})
                        import source_authorization
                        return _send_private_png(self, source_authorization.screenshot_path(session_id))
                    return _send_json(self, 200, {"authorization": session})
                if u.path == "/api/v2/admin/users":
                    if not is_superadmin:
                        return _send_json(self, 403, {"error":{"code":"superadmin_required","message":"仅超级管理员可查看用户与权限"}})
                    q = urllib.parse.parse_qs(u.query)
                    try: page = max(1, int(q.get("page", ["1"])[0] or 1))
                    except ValueError: page = 1
                    try: page_size = max(1, min(int(q.get("pageSize", ["30"])[0] or 30), 100))
                    except ValueError: page_size = 30
                    items, total, page, page_size = store.list_users_for_admin(
                        q.get("keyword", [""])[0], page, page_size)
                    public_items = [_admin_user_public(item) for item in items]
                    return _send_json(self, 200, {"items":public_items,"page":page,"pageSize":page_size,
                        "total":total,"totalPages":max(1,(total+page_size-1)//page_size)})
                if u.path == "/api/v2/admin/enterprise-nature-pending":
                    if not is_governance_admin:
                        return _send_json(self, 403, {"error":{
                            "code":"faymeg_governance_required",
                            "message":"仅指定治理管理员可查看企业性质待核实原始数据"}})
                    payload = store.list_enterprise_nature_pending_governance()
                    store.audit(uid, actor.get("role", "superadmin"),
                                "enterprise_nature_pending_list_view",
                                detail=f"count={payload['total']}", ip=_client_ip(self))
                    return _send_json(self, 200, payload)
                if u.path.startswith("/api/v2/admin/enterprise-nature-pending/"):
                    if not is_governance_admin:
                        return _send_json(self, 403, {"error":{
                            "code":"faymeg_governance_required",
                            "message":"仅指定治理管理员可查看企业性质待核实原始数据"}})
                    employer_id = urllib.parse.unquote(
                        u.path[len("/api/v2/admin/enterprise-nature-pending/"):]
                    ).strip("/")
                    if not re.fullmatch(r"co_[0-9a-f]{18}", employer_id):
                        return _send_json(self, 404, {"error":{
                            "code":"pending_entity_not_found",
                            "message":"待核实主体不存在"}})
                    q = urllib.parse.parse_qs(u.query)
                    try: page = max(1, int(q.get("page", ["1"])[0] or 1))
                    except ValueError: page = 1
                    try: page_size = max(1, min(int(q.get("pageSize", ["50"])[0] or 50), 200))
                    except ValueError: page_size = 50
                    payload = store.get_enterprise_nature_pending_governance(
                        employer_id, page=page, page_size=page_size)
                    if not payload:
                        return _send_json(self, 404, {"error":{
                            "code":"pending_entity_not_found",
                            "message":"待核实主体不存在"}})
                    store.audit(uid, actor.get("role", "superadmin"),
                                "enterprise_nature_pending_detail_view",
                                detail=f"employer={employer_id} page={page}",
                                ip=_client_ip(self))
                    return _send_json(self, 200, payload)
                if u.path == "/api/v2/admin/company-public-quality":
                    if not is_governance_admin:
                        return _send_json(self, 403, {"error":{"code":"faymeg_governance_required",
                            "message":"仅指定治理管理员可查看公司公开质量账本"}})
                    q = urllib.parse.parse_qs(u.query)
                    try: page = max(1, int(q.get("page", ["1"])[0] or 1))
                    except ValueError: page = 1
                    try: page_size = max(1, min(int(q.get("pageSize", ["50"])[0] or 50), 200))
                    except ValueError: page_size = 50
                    return _send_json(self, 200, store.list_company_public_quality(
                        status=q.get("status", [""])[0], reason=q.get("reason", [""])[0],
                        page=page, page_size=page_size))
                if u.path == "/api/v2/admin/governance/facts":
                    if not is_governance_admin:
                        return _send_json(self, 403, {"error":{
                            "code":"faymeg_governance_required",
                            "message":"仅指定治理管理员可查看治理事实"}})
                    q = urllib.parse.parse_qs(u.query)
                    try:
                        page = max(1, int(q.get("page", ["1"])[0] or 1))
                    except ValueError:
                        page = 1
                    try:
                        page_size = max(1, min(int(q.get("pageSize", ["50"])[0] or 50), 200))
                    except ValueError:
                        page_size = 50
                    payload = store.list_governance_facts(
                        subject_type=q.get("subjectType", [""])[0],
                        field_name=q.get("fieldName", [""])[0],
                        status=q.get("status", [""])[0],
                        page=page, page_size=page_size)
                    payload["handoffRequired"] = bool(
                        payload.get("total") and str(q.get("status", [""])[0]).upper()
                        in ("PENDING_REVIEW", "CONFLICT", "UNRESOLVED"))
                    return _send_json(self, 200, payload)
                if u.path == "/api/v2/admin/governance/reviews/export":
                    if not is_governance_admin:
                        return _send_json(self, 403, {"error":{
                            "code":"faymeg_governance_required",
                            "message":"仅指定治理管理员可导出治理复核清单"}})
                    q = urllib.parse.parse_qs(u.query)
                    requested_field = str(q.get("fieldName", [""])[0] or "").strip()
                    allowed_fields = {
                        "company_name": "company-name-review",
                        "industry": "company-industry-review",
                        "enterprise_nature": "enterprise-nature-review",
                        "hq_location": "company-location-review",
                        "job_work_location": "job-location-review",
                    }
                    if requested_field not in allowed_fields:
                        return _send_json(self, 400, {"error":{
                            "code":"invalid_governance_field",
                            "message":"请指定可导出的治理字段"}})
                    rows = []
                    for pending_status in ("PENDING_REVIEW", "CONFLICT", "UNRESOLVED"):
                        page = 1
                        while len(rows) < 10000:
                            result = store.list_governance_facts(
                                field_name=requested_field, status=pending_status,
                                page=page, page_size=200)
                            batch = result.get("items") or []
                            rows.extend(batch)
                            if not batch or page >= int(result.get("totalPages") or 0):
                                break
                            page += 1
                    import governance_exports
                    body = governance_exports.unresolved_review_xlsx(rows, requested_field)
                    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                    filename = f"{allowed_fields[requested_field]}-{stamp}.xlsx"
                    return _send_bytes(self, 200, body,
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        {"Content-Disposition": "attachment; filename*=UTF-8''" + urllib.parse.quote(filename)})
                if u.path == "/api/v2/companies":
                    q = urllib.parse.parse_qs(u.query)
                    try: page = max(1, int(q.get("page", ["1"])[0] or 1))
                    except ValueError: page = 1
                    try: page_size = max(1, min(int(q.get("pageSize", q.get("page_size", [str(config.DEFAULT_PAGE_SIZE)]))[0] or config.DEFAULT_PAGE_SIZE), 50))
                    except ValueError: page_size = config.DEFAULT_PAGE_SIZE
                    import hybrid_jobs
                    hybrid_enabled = hybrid_jobs.enabled_for(actor, is_admin=is_superadmin)
                    requested_company_name_status = q.get("companyNameStatus", [""])[0]
                    if not requested_company_name_status and q.get("status", [""])[0] in ("name_pending", "entity_review"):
                        requested_company_name_status = "NAME_PENDING" if q.get("status", [""])[0] == "name_pending" else "ENTITY_REVIEW"
                    def _query_csv(key):
                        return ",".join(value.strip() for value in q.get(key, [])
                                        if str(value).strip())
                    requested_company_location = _query_csv("companyLocation")
                    requested_recruitment_region = _query_csv("recruitmentRegion")
                    items, total, page, page_size = store.list_companies(
                        uid, keyword=q.get("keyword", [""])[0],
                        industry=q.get("industry", [""])[0],
                        company_nature=q.get("companyNature", [""])[0],
                        enterprise_nature=(q.get("enterprise_nature", [""])[0]
                                           or q.get("enterpriseNature", [""])[0]
                                           or q.get("companyNature", [""])[0]),
                        company_location=requested_company_location,
                        recruitment_region=requested_recruitment_region,
                        watched_only=q.get("watched", ["0"])[0] in ("1", "true", "yes"),
                        page=page, page_size=page_size, sort=q.get("sort", ["quality"])[0],
                        status=q.get("status", ["all"])[0], hybrid=hybrid_enabled,
                        company_name_status=requested_company_name_status)
                    payload = {"items":[_company_public(item) for item in items],
                               "page":page,"pageSize":page_size,
                               "total":total,"totalPages":max(1,(total+page_size-1)//page_size),
                               "dataGeneration":store.get_catalog_data_generation(),
                               "companyPublicQuality":{"strict":False,
                                   "ruleVersion":store.company_public_quality.RULE_VERSION,
                                   "scope":"public",
                                   "policy":"beta-location-evidence-v1",
                                   "contractVersion":public_contracts.CONTRACT_VERSION},
                               "publicContractVersion":public_contracts.CONTRACT_VERSION,
                               "locationContract":{"companyLocationTypes":sorted(public_contracts.LOCATION_TYPES),
                                   "recruitmentRegionsField":"recruitment_regions"},
                               "hybridRead":{"enabled":hybrid_enabled}}
                    # The aggregate traverses the full Hybrid read set.  Existing API
                    # clients keep the historical field when a cached result exists;
                    # pagination never waits for an aggregate rebuild.
                    if q.get("includeSummary", ["1"])[0] not in ("0", "false", "False", "no"):
                        payload["summary"], freshness = store.peek_cached_company_catalog_stats(
                            hybrid=hybrid_enabled)
                        payload.setdefault("aggregateFreshness", {})["summary"] = freshness
                    summary = payload.get("summary") or {}
                    unfiltered_companies = not any((
                        q.get("keyword", [""])[0], q.get("industry", [""])[0],
                        q.get("companyNature", [""])[0], q.get("enterpriseNature", [""])[0],
                        q.get("enterprise_nature", [""])[0],
                        requested_company_location,
                        requested_recruitment_region,
                        q.get("watched", ["0"])[0] in ("1", "true", "yes"),
                        q.get("companyNameStatus", [""])[0],
                        q.get("status", ["all"])[0] != "all",
                    ))
                    public_company_total = summary.get("public_company_total")
                    if public_company_total is None:
                        public_company_total = (total if unfiltered_companies
                                                else store.get_cached_public_company_total(hybrid_enabled))
                    if public_company_total is None:
                        public_company_total = store.get_public_company_total(hybrid_enabled)
                    identity_totals = store.get_company_identity_totals(public_company_total)
                    payload.update({
                        **identity_totals,
                        "canonicalCompanyTotal": summary.get(
                            "canonical_total", identity_totals["canonicalCompanyTotal"]),
                        "publicCompanyTotal": public_company_total,
                        "filteredTotal": total,
                        "highQualityCompanyTotal": summary.get(
                            "high_quality_company_total", identity_totals["highQualityCompanyTotal"]),
                    })
                    return _send_json(self, 200, payload)
                if u.path == "/api/v2/company-filters":
                    import hybrid_jobs
                    return _send_json(self, 200, store.get_company_filter_facets(
                        hybrid=hybrid_jobs.enabled_for(actor, is_admin=is_superadmin)))
                if u.path == "/api/v2/company-catalog-stats":
                    import hybrid_jobs
                    hybrid_enabled = hybrid_jobs.enabled_for(actor, is_admin=is_superadmin)
                    summary, freshness = store.get_cached_company_catalog_stats(
                        hybrid=hybrid_enabled)
                    return _send_json(self, 200, {
                        "summary": summary,
                        "dataGeneration": store.get_catalog_data_generation(),
                        "aggregateFreshness": {"summary": freshness},
                        "publicContractVersion": public_contracts.CONTRACT_VERSION,
                        "hybridRead": {"enabled": hybrid_enabled},
                    })
                if u.path.startswith("/api/v2/companies/"):
                    company_reference = urllib.parse.unquote(
                        u.path[len("/api/v2/companies/"):]).strip("/")
                    q = urllib.parse.parse_qs(u.query)
                    try: page = max(1, int(q.get("page", ["1"])[0] or 1))
                    except ValueError: page = 1
                    try: page_size = max(1, min(int(q.get("pageSize", [str(config.DEFAULT_PAGE_SIZE)])[0] or config.DEFAULT_PAGE_SIZE), 50))
                    except ValueError: page_size = config.DEFAULT_PAGE_SIZE
                    import hybrid_jobs
                    hybrid_enabled = hybrid_jobs.enabled_for(actor, is_admin=is_superadmin)
                    company_key = _resolve_public_reference(
                        "company", company_reference, hybrid=hybrid_enabled)
                    if not company_key:
                        return _send_json(self, 404, {"error":{"code":"company_not_found",
                            "message":"公司不存在"}})
                    # A query parameter must never turn an ordinary company
                    # detail request into a governance read.  In particular,
                    # polluted Pending employers are intentionally absent
                    # from the public directory but their deterministic
                    # reference can be minted while a public job is rendered.
                    # Only the explicitly bound governance administrator may
                    # request the non-public detail scope.
                    pending_company_detail = (
                        is_governance_admin
                        and q.get("companyNameStatus", [""])[0].strip().upper()
                        in ("NAME_PENDING", "ENTITY_REVIEW")
                    )
                    payload = store.get_company_catalog(
                        uid, company_key, page, page_size, hybrid=hybrid_enabled,
                        include_non_public=pending_company_detail)
                    if not payload:
                        return _send_json(self, 404, {"error":{"code":"company_not_found","message":"公司不存在"}})
                    if hybrid_enabled:
                        payload["items"], _ = hybrid_jobs.overlay_rows(payload["items"])
                    page_job_ids = [row["job_id"] for row in payload["items"]]
                    app_map = store.get_application_statuses_for_jobs(uid, page_job_ids)
                    match_map = store.get_user_matches_for_jobs(uid, [row["job_id"] for row in payload["items"]]) if is_vip else {}
                    public_jobs = []
                    for row in payload["items"]:
                        item = _job_public(
                            row, include_internal=False,
                            full_content_access=is_vip)
                        item["applicationStatus"] = app_map.get(row["job_id"], "")
                        item["match"] = _match_public(match_map.get(row["job_id"]))
                        public_jobs.append(item)
                    payload["company"] = _company_public(payload["company"])
                    payload["recruitingOrganizations"] = [
                        _public_organization_option(item)
                        for item in payload.get("recruitingOrganizations", [])
                    ]
                    payload["items"] = public_jobs
                    payload["hybridRead"] = {"enabled": hybrid_enabled}
                    payload["publicContractVersion"] = public_contracts.CONTRACT_VERSION
                    payload["locationContract"] = {
                        "companyLocationTypes": sorted(public_contracts.LOCATION_TYPES),
                        "recruitmentRegionsField": "recruitment_regions",
                    }
                    return _send_json(self, 200, payload)
                if u.path == "/api/v2/recommendation-chat":
                    if not is_vip:
                        return _send_json(self, 403, {"error":{"code":"vip_required","message":"对话式岗位精选为 VIP 功能"}})
                    return _send_json(self, 200, {
                        "messages": store.list_recommendation_messages(uid),
                        "preferences": store.get_recommendation_preferences(uid),
                    })
                if u.path == "/api/v2/notification-preferences":
                    if not is_vip:
                        return _send_json(self, 403, {"error":{"code":"vip_required","message":"岗位邮件提醒为 VIP 功能"}})
                    return _send_json(self, 200, {"preferences":store.get_notification_preferences(uid)})
                if u.path == "/api/v2/account/security":
                    return _send_json(self, 200, {
                        "account": {
                            "email": actor.get("email", "") if actor else "",
                            "displayName": actor.get("display_name", "") if actor else "",
                            "role": actor.get("role", "user") if actor else "user",
                            "createdAt": actor.get("created_at") if actor else None,
                        },
                        "sessions": store.list_user_sessions(
                            uid, current_session_id=s.get("session_id", "")),
                    })
                if u.path == "/api/v2/account/profile":
                    return _send_json(self, 200, {"account": {
                        "displayName": actor.get("display_name", "") if actor else "",
                        "email": actor.get("email", "") if actor else "",
                    }})
                if u.path == "/api/v2/account/export":
                    payload = _account_export_public(store.export_user_data(uid))
                    store.audit(uid, actor.get("role", "user"), "user_data_export",
                                target_user_id=uid, ip=_client_ip(self))
                    return _send_json(self, 200, {"export": payload})
                if u.path == "/api/v2/account/privacy":
                    return _send_json(self, 200, {
                        "preferences": store.get_privacy_preferences(uid),
                        "authorizations": [{
                            "id": "account-service",
                            "name": "所向有信账号服务",
                            "scope": "登录、账号安全与个人求职数据存储",
                            "status": "active",
                            "grantedAt": actor.get("created_at") if actor else None,
                        }],
                    })
                if u.path == "/api/v2/admin/openings/stats":
                    if not is_admin:
                        return _send_json(self, 403, {"error":{"code":"admin_required","message":"仅管理员可查看岗位拆分统计"}})
                    return _send_json(self, 200, {"stats":store.get_opening_stats()})
                if u.path == "/api/v2/admin/openings":
                    if not is_admin:
                        return _send_json(self, 403, {"error":{"code":"admin_required","message":"仅管理员可审核岗位拆分"}})
                    q = urllib.parse.parse_qs(u.query)
                    try: page = max(1, int(q.get("page", ["1"])[0] or 1))
                    except ValueError: page = 1
                    try: page_size = max(1, min(int(q.get("pageSize", ["30"])[0] or 30), 50))
                    except ValueError: page_size = 30
                    status = q.get("status", ["candidate"])[0]
                    keyword = q.get("keyword", [""])[0]
                    duplicates_only = q.get("duplicatesOnly", ["0"])[0] in ("1", "true", "yes")
                    items, total, page, page_size = store.list_opening_candidates(
                        status, keyword, page, page_size, duplicates_only=duplicates_only)
                    return _send_json(self, 200, {"items":items,"page":page,"pageSize":page_size,
                        "total":total,"totalPages":max(1,(total+page_size-1)//page_size),"stats":store.get_opening_stats()})
                if u.path == "/api/v2/jobs":
                    q = urllib.parse.parse_qs(u.query)
                    try: page = max(1, int(q.get("page", ["1"])[0] or 1))
                    except ValueError: page = 1
                    try:
                        raw_page_size = q.get(
                            "pageSize", q.get("page_size", [str(config.DEFAULT_PAGE_SIZE)]))[0]
                        req_ps = int(raw_page_size or config.DEFAULT_PAGE_SIZE)
                    except ValueError: req_ps = config.DEFAULT_PAGE_SIZE
                    ok, retry = self._rate("api_jobs", uid)
                    if not ok: return _send_json(self, 429, {"error":{"code":"rate_limited","message":"请求过于频繁"},"retryAfter":retry})
                    page_size = max(1, min(req_ps, config.ABUSE_PAGE_SIZE))
                    filter_keys = ["keyword","company","canonical_employer_id",
                                   "recruiting_organization_id","enterprise_nature",
                                   "location","position","industry","company_nature","batch","jiebie",
                                   "salary","education","employment_type","experience","remote","audience","updated",
                                   "deadline_status","sort","app_status","record_kind"]
                    if is_vip: filter_keys.append("rec_level")
                    if is_governance_admin:
                        filter_keys.append("source")
                    filters = {k: q.get(k, [""])[0] for k in filter_keys}
                    for key, kind in (("canonical_employer_id", "company"),
                                      ("recruiting_organization_id", "organization")):
                        if filters.get(key):
                            resolved = _resolve_public_reference(
                                kind, filters[key], hybrid=True)
                            if not resolved:
                                return _send_json(self, 400, {"error":{
                                    "code":"invalid_public_reference",
                                    "message":"筛选引用无效"}})
                            filters[key] = resolved
                    if not filters.get("enterprise_nature"):
                        filters["enterprise_nature"] = q.get("companyNature", [""])[0]
                    filters["_uid"] = uid
                    requested_scope = q.get("scope", ["opportunities"])[0]
                    # 求职者岗位库始终以单岗位为单位；原始招聘记录只保留给管理员治理。
                    opportunity_scope = True
                    scope_name = "opportunities" if opportunity_scope else "records"
                    browse_ok, browse_retry = store.job_browse_allowed(
                        uid, scope_name, page, page_size, filters, is_vip=is_vip, is_admin=is_admin)
                    if not browse_ok:
                        return _send_json(self, 429, {"error":{"code":"bulk_browse_paused",
                            "message":"为保护招聘信息库，连续批量翻页已暂停。请稍后继续正常浏览。"},
                            "retryAfter":browse_retry})
                    if opportunity_scope:
                        import hybrid_jobs
                        if hybrid_jobs.enabled_for(actor, is_admin=is_superadmin):
                            jobs, total, page, page_size, hybrid_meta = hybrid_jobs.search_job_opportunities(
                                filters, page, page_size, list_view=True)
                        else:
                            jobs, total, page, page_size = store.search_job_opportunities(
                                filters, page, page_size, list_view=True)
                            hybrid_meta = {"enabled": False}
                    else:
                        jobs, total, page, page_size = store.search_jobs(filters, page, page_size)
                        hybrid_meta = {"enabled": False}
                    page_job_ids = [row["job_id"] for row in jobs]
                    app_map = store.get_application_statuses_for_jobs(uid, page_job_ids)
                    match_map = store.get_user_matches_for_jobs(uid, page_job_ids) if is_vip else {}
                    items = []
                    for row in jobs:
                        item = _job_public(
                            row, include_internal=False,
                            full_content_access=is_vip,
                            list_view=opportunity_scope)
                        item["applicationStatus"] = app_map.get(row["job_id"], "")
                        item["match"] = _match_public(match_map.get(row["job_id"]))
                        items.append(item)
                    payload = {"items":items,"page":page,"pageSize":page_size,"total":total,
                               "totalPages":max(1,(total+page_size-1)//page_size),
                               "countUnit":"job" if opportunity_scope else "source_record",
                               "scope":"opportunities" if opportunity_scope else "records",
                               "publicContractVersion":public_contracts.CONTRACT_VERSION,
                               "userDisplayStatusVersion":public_contracts.USER_DISPLAY_STATUS_VERSION,
                               "graduateEligibilityVersion":public_contracts.GRADUATE_ELIGIBILITY_VERSION}
                    if opportunity_scope:
                        # Catalog-wide aggregates are deliberately optional. They
                        # are expensive on a full Hybrid catalog and must not delay a
                        # normal page transition. A requested aggregate is returned
                        # only from cache here; /api/v2/job-catalog-stats refreshes it.
                        if q.get("includeCatalogStats", ["1"])[0] not in ("0", "false", "False", "no"):
                            payload["catalogStats"], freshness = store.peek_cached_job_catalog_stats(
                                hybrid=bool(hybrid_meta.get("enabled")))
                            payload.setdefault("aggregateFreshness", {})["catalogStats"] = freshness
                        if q.get("includeVisibilityLedger", ["1"])[0] not in ("0", "false", "False", "no"):
                            payload["visibilityLedger"], freshness = store.peek_cached_job_visibility_ledger(
                                hybrid=bool(hybrid_meta.get("enabled")))
                            payload.setdefault("aggregateFreshness", {})["visibilityLedger"] = freshness
                        payload["hybridRead"] = hybrid_meta
                        meaningful_job_filters = any(
                            value for key, value in filters.items()
                            if key not in ("_uid", "sort", "record_kind"))
                        catalog_total = _jobs_catalog_total(
                            payload.get("catalogStats"),
                            (payload.get("aggregateFreshness") or {}).get(
                                "catalogStats", {}),
                            hybrid=bool(hybrid_meta.get("enabled")),
                            filtered=meaningful_job_filters,
                            filtered_total=total)
                        if catalog_total is not None:
                            payload["hybridJobTotal"] = catalog_total
                        payload["filteredTotal"] = total
                        payload["dataGeneration"] = store.get_catalog_data_generation()
                    return _send_json(self, 200, payload)
                if u.path == "/api/v2/job-catalog-stats":
                    q = urllib.parse.parse_qs(u.query)
                    import hybrid_jobs
                    hybrid_enabled = hybrid_jobs.enabled_for(actor, is_admin=is_superadmin)
                    stats, stats_freshness = store.get_cached_job_catalog_stats(
                        hybrid=hybrid_enabled)
                    payload = {"catalogStats": stats,
                               "dataGeneration": store.get_catalog_data_generation(),
                               "aggregateFreshness": {"catalogStats": stats_freshness},
                               "hybridRead": {"enabled": hybrid_enabled}}
                    if q.get("includeLedger", ["1"])[0] not in ("0", "false", "False", "no"):
                        payload["visibilityLedger"], freshness = store.get_cached_job_visibility_ledger(
                            hybrid=hybrid_enabled)
                        payload["aggregateFreshness"]["visibilityLedger"] = freshness
                    return _send_json(self, 200, payload)
                if u.path == "/api/v2/recommendations":
                    if not is_vip:
                        return _send_json(self, 403, {"error":{"code":"vip_required","message":"个性化推荐为 VIP 功能"}})
                    q = urllib.parse.parse_qs(u.query)
                    try: page = max(1, int(q.get("page", ["1"])[0] or 1))
                    except ValueError: page = 1
                    try: req_ps = int(q.get("pageSize", q.get("page_size", ["20"]))[0] or 20)
                    except ValueError: req_ps = 20
                    ok, retry = self._rate("api_jobs", uid)
                    if not ok:
                        return _send_json(self, 429, {"error":{"code":"rate_limited","message":"请求过于频繁"},"retryAfter":retry})
                    page_size = max(1, min(req_ps, 40))
                    filters = {"tab":"for_me"}
                    for key in ("keyword","company","location","position","rec_level","deadline_status","app_status","group"):
                        filters[key] = q.get(key, [""])[0]
                    matches, total, page, page_size = scoring.search_vip_recommendations(
                        uid, filters=filters, page=page, page_size=page_size)
                    items = []
                    for target in matches:
                        job = dict(target["job"])
                        application_status = job.pop("app_status", "")
                        item = _job_public(
                            job, include_internal=False,
                            full_content_access=is_vip)
                        item["applicationStatus"] = application_status
                        item["match"] = _match_public(target["match"])
                        items.append(item)
                    profile_insights = scoring.build_profile_insights(
                        store.get_profile(uid), matches, vip_unlocked=True)
                    preference_state = store.get_recommendation_preferences(uid)
                    career_exploration = scoring.build_career_exploration(
                        store.get_profile(uid), matches)
                    return _send_json(self, 200, {"items":items,"page":page,"pageSize":page_size,
                        "total":total,"totalPages":max(1,(total+page_size-1)//page_size),
                        "countUnit":"personalized_job_target","profileBasis":profile_insights["basis"],
                        "recommendationStrategy":{"mode":preference_state.get("recommendationMode") or "AI_DISCOVERY",
                            "confirmed":bool(preference_state.get("discoveryConfirmed")),
                            "candidateDirections":career_exploration},
                        "methodology":{"scope":"job_opening","qualityGate":"confirmed_exclusions_only",
                            "collectionsExcluded":True,"analysisMode":"explainable_profile_rules"}})
                if u.path == "/api/v2/notification-candidates":
                    if not is_vip:
                        return _send_json(self, 403, {"error":{"code":"vip_required","message":"每日推荐为 VIP 功能"}})
                    preferences = store.get_notification_preferences(uid)
                    if not preferences.get("dailyRecommendationsEnabled", True):
                        return _send_json(self, 200, {"enabled":False,"date":store.today_str(),
                            "items":[],"total":0,"countUnit":"job_opening"})
                    strategy = store.get_recommendation_preferences(uid)
                    if not strategy.get("discoveryConfirmed"):
                        return _send_json(self, 200, {"enabled":True,"date":store.today_str(),
                            "items":[],"total":0,"countUnit":"job_opening",
                            "strategyConfirmed":False,
                            "definition":"职业探索方向尚未确认，今日新增仅在确认推荐策略后开放"})
                    matches, total, _, _ = scoring.search_vip_recommendations(
                        uid, filters={"group":"today_new"}, page=1, page_size=40)
                    items = []
                    for target in matches:
                        item = _job_public(
                            target["job"], include_internal=False,
                            full_content_access=is_vip)
                        item["match"] = _match_public(target["match"])
                        items.append(item)
                    return _send_json(self, 200, {"enabled":True,"date":store.today_str(),
                        "items":items,"total":total,"countUnit":"job_opening",
                        "definition":"first_seen_at in the current public opening scope; confirmed duplicates excluded"})
                if u.path == "/api/v2/job-filters":
                    import hybrid_jobs
                    payload = {"deadlineStatuses":["OPEN","CLOSING_SOON","DUE_TODAY","ROLLING","UNKNOWN","EXPIRED","OFFICIAL_CLOSED"],"applicationStatuses":list(store.VALID_APP_STATUSES),"recordKinds":["atomic"],"pageSizes":[20,40],"countUnit":"job",**store.get_job_filter_facets(hybrid=hybrid_jobs.enabled_for(actor, is_admin=is_superadmin))}
                    payload["recruitingOrganizations"] = [
                        _public_organization_option(item)
                        for item in payload.get("recruitingOrganizations", [])
                    ]
                    if is_governance_admin:
                        payload["sources"] = [
                            {"value": x["id"], "label": x["name"]}
                            for x in [*config.SOURCES, *config.PUBLIC_SOURCE_CATALOG]
                            if x.get("status") in (None, "active")
                        ]
                    return _send_json(self, 200, payload)
                if u.path == "/api/v2/resume-templates":
                    if not is_vip:
                        return _send_json(self, 403, {"error":{"code":"vip_required","message":"简历模板与岗位定制建议为 VIP 功能"}})
                    return _send_json(self, 200, {"items":store.get_resume_templates()})
                if u.path == "/api/v2/resumes":
                    if not is_vip:
                        return _send_json(self, 403, {"error":{"code":"vip_required","message":"多版简历管理为 VIP 功能"}})
                    q = urllib.parse.parse_qs(u.query)
                    include_archived = q.get("includeArchived", ["0"])[0] in ("1", "true", "yes")
                    return _send_json(self, 200, {"items":[
                        _resume_public(item) for item in store.list_resumes(
                            uid, include_archived=include_archived)]})
                if u.path.startswith("/api/v2/resumes/"):
                    if not is_vip:
                        return _send_json(self, 403, {"error":{"code":"vip_required","message":"简历管理为 VIP 功能"}})
                    resume_id = urllib.parse.unquote(u.path[len("/api/v2/resumes/"):])
                    resume = store.get_resume(uid, resume_id, include_text=True)
                    if not resume:
                        return _send_json(self, 404, {"error":{"code":"resume_not_found","message":"简历不存在"}})
                    return _send_json(self, 200, {"resume":_resume_public(resume)})
                if u.path.startswith("/api/v2/jobs/"):
                    job_reference = urllib.parse.unquote(
                        u.path[len("/api/v2/jobs/"):])
                    ok, retry = self._rate("api_job_detail", uid)
                    if not ok: return _send_json(self, 429, {"error":{"code":"rate_limited","message":"请求过于频繁"},"retryAfter":retry})
                    import hybrid_jobs
                    hybrid_enabled = hybrid_jobs.enabled_for(actor, is_admin=is_superadmin)
                    job_id = _resolve_public_reference(
                        "job", job_reference, hybrid=hybrid_enabled)
                    if not job_id:
                        return _send_json(self, 404, {"error":{"code":"job_not_found",
                            "message":"岗位不存在"}})
                    if not _public_job_target_visible(actor, is_superadmin, job_id):
                        return _send_json(self, 404, {"error":{"code":"job_not_found","message":"岗位不存在"}})
                    job = store.get_job(job_id) if is_admin else store.get_job_opportunity_target(job_id)
                    is_opening = False
                    if not job:
                        job = store.get_opening_target(job_id)
                        is_opening = bool(job)
                    if not job: return _send_json(self, 404, {"error":{"code":"job_not_found","message":"岗位不存在"}})
                    if hybrid_enabled:
                        job = hybrid_jobs.overlay_rows([job])[0][0]
                        job = store.with_company_organization_contract(
                            job, formal_hybrid=True)
                    job = store.project_public_core_fields(
                        job, hybrid=hybrid_enabled)
                    profile = store.profile_to_scoring(uid) if is_vip else None
                    preferences = store.get_recommendation_preferences(uid).get("structured") or {}
                    target_match = scoring.score_vip_target(
                        job, profile, store.get_primary_resume_text(uid),
                        preferences.get("recommendation_mode") or "HYBRID",
                        confirmed_preferences=preferences) if profile else None
                    match = _match_public(target_match or store.get_user_match(uid, job_id)) if is_vip else None
                    app = store.get_application(uid, job_id)
                    public_job = _job_public(
                        job, include_internal=False,
                        full_content_access=is_vip)
                    verified_openings = []
                    if (not is_opening
                            and public_job["content_access"]["fullContent"]):
                        verified_openings = [
                            _job_public(store.project_public_core_fields(
                                         {**dict(opening),
                                          "job_id": opening.get("opening_id")
                                          or opening.get("job_id")},
                                         hybrid=hybrid_enabled),
                                        include_internal=False,
                                        full_content_access=is_vip)
                            for opening in store.get_verified_openings(job_id)
                        ]
                    return _send_json(self, 200, {"job":public_job,"match":match,
                        "application":_application_public(app),
                        "verifiedOpenings":verified_openings})
                if u.path == "/api/v2/applications":
                    return _send_json(self, 200, {"items":[
                        _application_public(item) for item in store.get_applications(
                            uid, hybrid=config.ENABLE_HYBRID_JOB_READ)]})
                if u.path == "/api/v2/profile":
                    if not is_vip:
                        return _send_json(self, 403, {"error":{"code":"vip_required","message":"求职画像与智能诊断为 VIP 专属功能"}})
                    return _send_json(self, 200, _profile_payload(uid, is_vip))
                if u.path == "/api/jobs":
                    q = urllib.parse.parse_qs(u.query)
                    tab = q.get("tab", ["for_me"])[0]
                    page = int(q.get("page", ["1"])[0] or 1)
                    req_ps = int(q.get("page_size", ["20"])[0] or 20)
                    ok, retry = self._rate("api_jobs", uid)
                    if not ok:
                        return _send_json(self, 429, {"error": "rate_limited", "retry_after": retry})
                    if req_ps > config.ABUSE_PAGE_SIZE:
                        store.audit(uid, "user", "abnormal_paging",
                                    detail=f"请求 page_size={req_ps} 超过上限 {config.ABUSE_PAGE_SIZE}")
                    page_size = max(1, min(req_ps, config.ABUSE_PAGE_SIZE))
                    filters = {
                        "tab": tab,
                        "company": q.get("company", [""])[0], "location": q.get("location", [""])[0],
                        "position": q.get("position", [""])[0], "rec_level": q.get("rec_level", [""])[0],
                        "deadline_status": q.get("deadline_status", [""])[0], "app_status": q.get("app_status", [""])[0],
                    }
                    matches, total, page, page_size = store.search_matches(
                        uid, filters=filters, page=page, page_size=page_size,
                        hybrid=config.ENABLE_HYBRID_JOB_READ)
                    return _send_json(self, 200, {"jobs": _jobs_public(
                        matches, include_internal=False,
                        full_content_access=is_vip), "tab": tab,
                                                  "page": page, "page_size": page_size, "total": total})
                if u.path == "/api/today":
                    ok, retry = self._rate("api_today", uid)
                    if not ok:
                        return _send_json(self, 429, {"error": "rate_limited", "retry_after": retry})
                    payload = {"diffs": _today_diffs_public(store.get_today_diffs(
                        hybrid=config.ENABLE_HYBRID_JOB_READ)),
                        "run": store.get_latest_daily_run()}
                    if is_governance_admin:
                        payload["sources"] = store.get_source_statuses()
                    return _send_json(self, 200, payload)
                if u.path == "/api/profile":
                    if not is_vip:
                        return _send_json(self, 403, {"error":{"code":"vip_required","message":"求职画像为 VIP 专属功能"}})
                    p = store.get_profile(uid)
                    return _send_json(self, 200, {
                        "profile": _profile_public(p), "has_profile": p is not None})
                if u.path == "/api/profile/draft":
                    if not is_vip:
                        return _send_json(self, 403, {"error":{"code":"vip_required","message":"求职画像为 VIP 专属功能"}})
                    # GET: 按 draft_id 取回本人草稿(防跨用户读取, 验收 #四.6); 缺 draft_id 则返回最近草稿
                    q = urllib.parse.parse_qs(u.query)
                    did = q.get("draft_id", [""])[0]
                    if did:
                        d = store.get_profile_draft(did, uid)
                        if d == "FORBIDDEN":
                            return _send_json(self, 403, {"error": "forbidden_draft"})
                        if d is None:
                            return _send_json(self, 404, {"error": "draft_not_found"})
                        return _send_json(self, 200, {"draft_id": did, "draft": _draft_public(d)})
                    # 无 draft_id: 返回该用户最近一条未完成草稿
                    c = store.conn()
                    r = c.execute("SELECT draft_id FROM profile_drafts WHERE user_id=? AND status='drafted' ORDER BY created_at DESC LIMIT 1", (uid,)).fetchone()
                    c.close()
                    if not r:
                        return _send_json(self, 404, {"error": "no_draft"})
                    d = store.get_profile_draft(r["draft_id"], uid)
                    return _send_json(self, 200, {"draft_id": r["draft_id"], "draft": _draft_public(d)})
                if u.path == "/api/applications":
                    return _send_json(self, 200, {"applications": [
                        _application_public(item) for item in store.get_applications(
                            uid, hybrid=config.ENABLE_HYBRID_JOB_READ)]})
                if u.path == "/api/source-monitor":
                    if not is_admin:
                        return _send_json(self, 403, {"error": "admin_required"})
                    import source_monitor
                    return _send_json(self, 200, source_monitor.dashboard())
                if u.path == "/api/sources":
                    if not is_admin:
                        return _send_json(self, 403, {"error": "admin_required"})
                    ok, retry = self._rate("api_sources", uid)
                    if not ok:
                        return _send_json(self, 429, {"error": "rate_limited", "retry_after": retry})
                    return _send_json(self, 200, {"sources": store.get_source_statuses(),
                                                  "public_source_catalog": config.PUBLIC_SOURCE_CATALOG,
                                                  "last_run": store.get_latest_daily_run(),
                                                  "total_jobs": store.count_jobs(),
                                                  "active_jobs": store.count_active_jobs()})
                if u.path.startswith("/api/job/"):
                    job_reference = urllib.parse.unquote(u.path[len("/api/job/"):])
                    job_id = _resolve_public_reference(
                        "job", job_reference, hybrid=config.ENABLE_HYBRID_JOB_READ)
                    if not job_id:
                        return _send_json(self, 404, {"error": "job_not_found"})
                    ok, retry = self._rate("api_job_detail", uid)
                    if not ok:
                        return _send_json(self, 429, {"error": "rate_limited", "retry_after": retry})
                    # 连续详情读取探测(验收 #六.4): 接近限流上限即审计
                    if store.rate_count("api_job_detail", uid, config.RATE_LIMITS["api_job_detail"]["window"]) >= 40:
                        store.audit(uid, "user", "consecutive_detail_read",
                                    detail=f"窗口内详情读取接近上限(疑似批量遍历)")
                    if not _public_job_target_visible(actor, is_superadmin, job_id):
                        return _send_json(self, 404, {"error": "job_not_found"})
                    j = (store.get_job(job_id) if is_admin
                         else store.get_job_opportunity_target(job_id))
                    if not j and not is_admin:
                        j = store.get_opening_target(job_id)
                    if not j: return _send_json(self, 404, {"error": "job_not_found"})
                    if config.ENABLE_HYBRID_JOB_READ:
                        import hybrid_jobs
                        j = hybrid_jobs.overlay_rows([j])[0][0]
                        j = store.with_company_organization_contract(
                            j, formal_hybrid=True)
                    j = store.project_public_core_fields(
                        j, hybrid=config.ENABLE_HYBRID_JOB_READ)
                    return _send_json(self, 200, {"job": _job_public(
                        j, include_internal=False,
                        full_content_access=is_vip)})
                if u.path == "/api/recommend":
                    if not is_vip:
                        return _send_json(self, 403, {"error":{"code":"vip_required","message":"个性化匹配为 VIP 功能；全部招聘信息、筛选和投递跟进仍可使用"}})
                    ok, retry = self._rate("api_jobs", uid)
                    if not ok:
                        return _send_json(self, 429, {"error": "rate_limited", "retry_after": retry})
                    matches = store.get_user_matches(
                        uid, tab="for_me", page_size=10,
                        hybrid=config.ENABLE_HYBRID_JOB_READ)
                    return _send_json(self, 200, {"matches": _jobs_public(
                        matches, include_internal=False,
                        full_content_access=is_vip)})
                return _send_json(self, 404, {"error": "not_found"})
            # ---- 页面(受保护页未登录跳转 /login) ----
            if u.path in ("/", "/index.html"):
                s = self._optional_session()
                if s:
                    return self._redirect("/jobs-next")
                csrf = s.get("csrf_token", "") if s else ""
                return self._next_app(csrf)
            if u.path == "/login":
                return _send_html(self, pages.render_login())
            # 受保护页面: 必须登录
            s, redirected = self._require_session_or_redirect()
            if redirected: return
            user = store.get_user_by_id(s["user_id"])
            csrf = s.get("csrf_token", "")
            if u.path == "/jobs-next" or u.path.startswith("/jobs-next/"):
                if not config.ENABLE_JOBS_NEXT:
                    return _send_html(self, pages._layout("未启用", "<h1>JobRadar Next 未启用</h1><p><a href='/jobs'>返回旧版职位页</a></p>", user=user), code=404)
                return self._next_app(csrf)
            if u.path == "/jobs":
                q = urllib.parse.parse_qs(u.query)
                page = int(q.get("page", ["1"])[0] or 1)
                req_ps = int(q.get("page_size", ["20"])[0] or 20)
                ok, retry = self._rate("api_jobs", s["user_id"])
                if not ok:
                    return _send_html(self, pages._layout("限流", "<p>请求过于频繁, 请稍后再试。</p>", user=user), code=429)
                if req_ps > config.ABUSE_PAGE_SIZE:
                    store.audit(s["user_id"], "user", "abnormal_paging",
                                detail=f"页面请求 page_size={req_ps} 超过上限")
                page_size = max(1, min(req_ps, config.ABUSE_PAGE_SIZE))
                filters = {k: q.get(k, [""])[0] for k in ("company","location","position","jiebie","rec_level","deadline_status","app_status","sort")}
                jobs, total, page, page_size = store.search_job_opportunities(
                    filters=filters, page=page, page_size=page_size,
                    hybrid=config.ENABLE_HYBRID_JOB_READ)
                if config.ENABLE_HYBRID_JOB_READ:
                    import hybrid_jobs
                    jobs = hybrid_jobs.overlay_rows(jobs)[0]
                jobs = [_job_public(job, include_internal=False,
                                    full_content_access=store.is_vip_user(user))
                        for job in jobs]
                return _send_html(self, pages.render_jobs(
                    user, jobs, page, total, page_size, filters=filters))
            if u.path in ("/for_me", "/closing_soon"):
                tab = "for_me" if u.path == "/for_me" else "closing_soon"
                if tab == "for_me" and not store.is_vip_user(user):
                    return _send_html(self, pages._layout(
                        "VIP 个性化推荐",
                        "<section class='empty-state'><p class='eyebrow'>VIP MATCHING</p><h1>个性化推荐尚未开通</h1><p>当前账号为普通版。全部招聘信息、筛选、职位详情和投递跟进仍可正常使用。</p><a class='btn' href='/jobs-next'>浏览全部招聘信息</a></section>",
                        user=user, csrf=csrf), code=403)
                if tab == "for_me":
                    return self._redirect("/jobs-next/recommendations")
                q = urllib.parse.parse_qs(u.query)
                page = int(q.get("page", ["1"])[0] or 1)
                req_ps = int(q.get("page_size", ["30"])[0] or 30)
                ok, retry = self._rate("api_jobs", s["user_id"])
                if not ok:
                    return _send_html(self, pages._layout("限流", "<p>请求过于频繁, 请稍后再试。</p>", user=user), code=429)
                page_size = max(1, min(req_ps, config.ABUSE_PAGE_SIZE))
                filters = {k: q.get(k, [""])[0] for k in ("company","location","position","rec_level","deadline_status","app_status")}
                filters["tab"] = tab
                matches, total, page, page_size = store.search_matches(
                    s["user_id"], filters=filters, page=page, page_size=page_size,
                    hybrid=config.ENABLE_HYBRID_JOB_READ)
                matches = [_job_public(job, include_internal=False,
                                       full_content_access=store.is_vip_user(user))
                           for job in matches]
                return _send_html(self, pages.render_matches(
                    user, matches, page, total, page_size, tab, filters=filters))
            if u.path == "/today":
                ok, retry = self._rate("api_today", s["user_id"])
                if not ok:
                    return _send_html(self, pages._layout("限流", "<p>请求过于频繁, 请稍后再试。</p>", user=user), code=429)
                sources = (store.get_source_statuses()
                           if _is_faymeg_governance_admin(user) else None)
                return _send_html(self, pages.render_today(
                    user, _today_diffs_public(store.get_today_diffs(
                        hybrid=config.ENABLE_HYBRID_JOB_READ)),
                    store.get_latest_daily_run(), sources))
            if u.path == "/profile":
                return self._redirect("/jobs-next/profile")
            if u.path == "/profile-legacy":
                return _send_html(self, pages.render_profile(
                    user, _profile_public(store.get_profile(user["user_id"]))))
            if u.path == "/applications":
                return _send_html(self, pages.render_applications(
                    user, [_application_public(item) for item in store.get_applications(
                        user["user_id"], hybrid=config.ENABLE_HYBRID_JOB_READ)]))
            if u.path == "/source-monitor":
                if not _is_faymeg_governance_admin(user):
                    return _send_html(self, pages._layout(
                        "无权访问", "<section class='empty-state'><h1>无权访问</h1>"
                        "<p>该页面仅对管理员开放。</p></section>",
                        user=user, csrf=csrf), code=403)
                import source_monitor
                return _send_html(
                    self, pages.render_source_monitor(user, source_monitor.dashboard()))
            if u.path == "/sources":
                if not _is_faymeg_governance_admin(user):
                    return _send_html(self, pages._layout("无权访问", "<section class='empty-state'><h1>无权访问</h1><p>该页面仅对管理员开放。</p><a class='btn' href='/jobs-next'>返回招聘信息库</a></section>", user=user, csrf=csrf), code=403)
                ok, retry = self._rate("api_sources", s["user_id"])
                if not ok:
                    return _send_html(self, pages._layout("限流", "<p>请求过于频繁, 请稍后再试。</p>", user=user), code=429)
                return _send_html(self, pages.render_sources(user, store.get_source_statuses(), store.get_latest_daily_run()))
            if u.path.startswith("/job/"):
                ok, retry = self._rate("api_job_detail", s["user_id"])
                if not ok:
                    return _send_html(self, pages._layout("限流", "<p>请求过于频繁, 请稍后再试。</p>", user=user), code=429)
                job_reference = urllib.parse.unquote(u.path[len("/job/"):])
                job_id = _resolve_public_reference(
                    "job", job_reference, hybrid=config.ENABLE_HYBRID_JOB_READ)
                if not job_id:
                    return _send_html(self, pages._layout(
                        "未找到", "<p>岗位不存在</p>", user=user), code=404)
                if not _public_job_target_visible(
                        user, user.get("role") == "superadmin", job_id):
                    return _send_html(self, pages._layout(
                        "未找到", "<p>岗位不存在</p>", user=user), code=404)
                j = (store.get_job(job_id) if user.get("role") in ("admin", "superadmin")
                     else store.get_job_opportunity_target(job_id))
                if not j and user.get("role") not in ("admin", "superadmin"):
                    j = store.get_opening_target(job_id)
                if not j: return _send_html(self, pages._layout("未找到", "<p>岗位不存在</p>", user=user), code=404)
                if config.ENABLE_HYBRID_JOB_READ:
                    import hybrid_jobs
                    j = hybrid_jobs.overlay_rows([j])[0][0]
                j = store.project_public_core_fields(
                    j, hybrid=config.ENABLE_HYBRID_JOB_READ)
                app = store.get_applications(
                    s["user_id"], hybrid=config.ENABLE_HYBRID_JOB_READ)
                app_map = {a["job_id"]: a for a in app}
                public_job = _job_public(
                    j, include_internal=False,
                    full_content_access=store.is_vip_user(user))
                return _send_html(self, pages.render_job(
                    user, public_job, app=_application_public(app_map.get(job_id))))
            return _send_html(self, pages._layout("404", "<h1>404</h1><p>页面不存在</p>", user=user))
        except Exception as e:
            import traceback; traceback.print_exc()
            return _send_json(self, 500, {"error": f"server:{e}"})

    # ---------------- POST / PUT ----------------
    def do_POST(self):
        return self._write()

    def do_PUT(self):
        return self._write()

    def _write(self):
        if config.PERFORMANCE_METRICS_ENABLED:
            db.begin_request_sql_metrics()
            public_references.begin_request_reference_metrics()
        try:
            u = urllib.parse.urlparse(self.path)
            ip = _client_ip(self)
            # ---- 客户端同步上传: 体大小预检(验收 #六: 先看 Content-Length, 超限直接 413,
            #      绝不读取整包再返 413, 避免大请求耗尽内存) ----
            if u.path == "/api/sync/upload":
                try:
                    _cl = int(self.headers.get("Content-Length", "0") or 0)
                except ValueError:
                    _cl = 0
                _max_b = config.SYNC_MAX_BODY_MB * 1024 * 1024
                if _cl > _max_b:
                    return _send_json(self, 413,
                                     {"error": "payload_too_large", "max_mb": config.SYNC_MAX_BODY_MB})
                # 非 JSON 直接拒绝(避免后续解析浪费)
                _ctype = self.headers.get("Content-Type", "") or ""
                if "application/json" not in _ctype:
                    return _send_json(self, 415, {"error": "unsupported_media_type"})
                ok, retry = self._rate("sync_upload", ip)
                if not ok:
                    return _send_json(self, 429, {"error": "rate_limited", "retry_after": retry})
                raw, p = self._body_raw()
                return self._handle_sync_upload(raw, p, ip)
            if (u.path.startswith("/api/v2/admin/sources/")
                    and u.path.endswith("/import") and self.command == "POST"):
                # JSON/base64 uploads are bounded before reading the request so
                # a manual source export cannot exhaust the single-container
                # server.  The decoded file has a second bound below.
                try:
                    _cl = int(self.headers.get("Content-Length", "0") or 0)
                except ValueError:
                    _cl = 0
                _max_b = config.SYNC_MAX_BODY_MB * 1024 * 1024
                if _cl > (_max_b * 2):
                    return _send_json(self, 413, {"error":{"code":"export_too_large",
                        "message":f"导出文件不能超过 {config.SYNC_MAX_BODY_MB}MB"}})
            # ---- 其余 POST: 正常读取 body ----
            raw, p = self._body_raw()
            # ---- 公开: 登录 / 注册 ----
            if u.path == "/api/login":
                email = str(p.get("email", "")).strip().lower()
                pwd = str(p.get("password", ""))
                ok, retry = self._rate("login_request", ip)
                if not ok:
                    return _send_json(self, 429, {"error": "rate_limited", "retry_after": retry})
                login_rate_key = config.login_rate_key(ip, email)
                if not email or not pwd:
                    return _send_json(self, 400, {"error": "email_password_required"})
                user = store.get_user_by_email(email)
                if not user or not store.verify_password(user["user_id"], pwd):
                    allowed, retry = store.rate_allowed("login", login_rate_key)
                    if not allowed:
                        store.rate_note_failure("login", login_rate_key, ip=ip)
                        return _send_json(self, 429, {"error": "rate_limited", "retry_after": retry})
                    store.rate_record("login", login_rate_key)
                    store.rate_note_failure("login", login_rate_key, ip=ip)
                    store.audit(None, None, "login_fail", detail=f"email={email}")
                    return _send_json(self, 401, {"error": "invalid_credentials"})  # 真实验证失败, 不区分账号/密码
                if user.get("account_status") != "active":
                    return _send_json(self, 403, {"error":{"code":"account_disabled","message":"该账号已停用，请联系管理员"}})
                store.rate_reset("login", login_rate_key, ip=ip)
                signed, csrf = store.create_session(user["user_id"],
                    str(p.get("device_id","web"))[:40], ip, self.headers.get("User-Agent",""))
                return _send_json(self, 200, {"ok": True, "csrf_token": csrf},
                                  extra={"Set-Cookie": _cookie_header(signed)})
            if u.path == "/api/register":
                ok, retry = self._rate("register", ip)
                if not ok:
                    return _send_json(self, 429, {"error": "rate_limited", "retry_after": retry})
                if config.REGISTRATION_MODE == "closed":
                    return _send_json(self, 403, {"error": "registration_closed"})
                if any(field in p for field in ("role", "admin", "superadmin")):
                    return _send_json(self, 400, {"error": "registration_role_forbidden"})
                code = str(p.get("invite_code", "")).strip()
                email = str(p.get("email", "")).strip().lower()
                pwd = str(p.get("password", ""))
                name = str(p.get("display_name", "")).strip()
                if not email:
                    return _send_json(self, 400, {"error": "email_required"})
                if len(pwd) < 8:
                    return _send_json(self, 400, {"error": "password_too_short"})
                ph, salt = auth.hash_password(pwd)
                if config.REGISTRATION_MODE == "open":
                    uid, status = store.create_public_user_atomic(email, name, ph, salt)
                    if status != "ok":
                        store.rate_note_failure("register", ip, ip=ip)
                        return _send_json(self, 409 if status == "email_taken" else 400,
                                          {"error": status})
                    store.audit(uid, "user", "register_open", target_user_id=uid)
                    signed, csrf = store.create_session(
                        uid, "web", ip, self.headers.get("User-Agent", ""))
                    return _send_json(self, 200, {"ok": True, "csrf_token": csrf},
                                      extra={"Set-Cookie": _cookie_header(signed)})
                # 原子赎回: 邀请校验 + 用户创建 + 标记已用 在同一事务内完成(验收 #15)
                uid, ok_redeem = store.redeem_invite_atomic(code, email, name, ph, salt)
                if not ok_redeem:
                    store.rate_record("register", ip)  # 失败额外计数(防爆破; _rate 已消费一次)
                    store.rate_note_failure("register", ip, ip=ip)
                    inv = store.get_invite(code)
                    if inv is None:
                        return _send_json(self, 400, {"error": "invite_invalid"})
                    if inv["redeemed_at"]:
                        return _send_json(self, 409, {"error": "invite_already_used"})
                    if inv["email"] and inv["email"] != email:
                        return _send_json(self, 400, {"error": "invite_email_mismatch"})
                    if store.get_user_by_email(email):
                        return _send_json(self, 409, {"error": "email_taken"})
                    return _send_json(self, 400, {"error": "invite_invalid"})
                # v4.2.1: 注册成功不再手动 rate_record(_rate 已消费)
                store.audit(uid, "user", "register_via_invite", target_user_id=uid, detail=f"invite={code}")
                signed, csrf = store.create_session(uid, "web", ip, self.headers.get("User-Agent",""))
                return _send_json(self, 200, {"ok": True, "csrf_token": csrf},
                                  extra={"Set-Cookie": _cookie_header(signed)})
            if u.path == "/api/logout":
                sid = _session_of(self)
                if sid: store.revoke_session(sid)
                return _send_json(self, 200, {"ok": True},
                                  extra={"Set-Cookie": _cookie_header("", max_age=0)})
            # ---- 需登录 + CSRF 的写操作 ----
            s, err = self._require_session()
            if err: return
            e = self._require_csrf(s)
            if e: return
            uid = s["user_id"]
            ok, retry = self._rate("api_write", uid)
            if not ok:
                return _send_json(self, 429, {"error": "rate_limited", "retry_after": retry})
            actor = store.get_user_by_id(uid)
            is_admin = bool(actor and actor.get("role") in ("admin", "superadmin"))
            is_superadmin = bool(actor and actor.get("role") == "superadmin")
            is_governance_admin = _is_faymeg_governance_admin(actor)
            is_vip = store.is_vip_user(actor)
            sensitive_governance_write = (
                u.path.startswith("/api/v2/admin/")
                and not u.path.startswith("/api/v2/admin/users/")
            )
            if sensitive_governance_write and not is_governance_admin:
                return _send_json(self, 403, {"error":{
                    "code":"faymeg_governance_required",
                    "message":"仅指定治理管理员可操作原始岗位与来源数据"}})
            if u.path == "/api/v2/admin/data-tasks/claim" and self.command == "POST":
                if not is_superadmin:
                    return _send_json(self, 403, {"error":{
                        "code":"superadmin_required",
                        "message":"仅超级管理员可领取数据处理任务"}})
                try:
                    lease_seconds = max(
                        60, min(int(p.get("leaseSeconds", 900)), 86400))
                except (TypeError, ValueError):
                    return _send_json(self, 400, {"error":{
                        "code":"invalid_lease","message":"任务租约参数无效"}})
                task_types = p.get("taskTypes")
                if task_types is not None and not isinstance(task_types, list):
                    return _send_json(self, 400, {"error":{
                        "code":"invalid_task_types","message":"任务类型必须为数组"}})
                task = store.claim_data_enrichment_task(
                    uid, lease_seconds=lease_seconds, task_types=task_types)
                return _send_json(self, 200, {"task": task})
            if (u.path.startswith("/api/v2/admin/data-tasks/")
                    and u.path.endswith("/complete")
                    and self.command == "POST"):
                if not is_superadmin:
                    return _send_json(self, 403, {"error":{
                        "code":"superadmin_required",
                        "message":"仅超级管理员可完成数据处理任务"}})
                task_id = urllib.parse.unquote(
                    u.path[len("/api/v2/admin/data-tasks/"):
                           -len("/complete")]).strip("/")
                try:
                    completed = store.complete_data_enrichment_task(
                        task_id, uid, status=p.get("status", "COMPLETED"),
                        error=p.get("error", ""))
                except ValueError:
                    return _send_json(self, 400, {"error":{
                        "code":"invalid_task_status","message":"任务状态无效"}})
                if not completed:
                    return _send_json(self, 409, {"error":{
                        "code":"task_claim_conflict",
                        "message":"任务未被当前操作人领取或租约已失效"}})
                return _send_json(self, 200, {"ok": True})
            if u.path == "/api/v2/admin/source-discovery/run" and self.command == "POST":
                if not is_superadmin:
                    return _send_json(self, 403, {"error":{"code":"superadmin_required",
                        "message":"仅超级管理员可运行来源发现"}})
                import source_registry
                result = source_registry.discover_from_existing_jobs()
                store.audit(uid, "superadmin", "source_discovery_run",
                            detail=json.dumps(result, ensure_ascii=False, default=_json_default))
                return _send_json(self, 200, result)
            if u.path == "/api/v2/admin/company-sources/monitor" and self.command == "POST":
                if not is_superadmin:
                    return _send_json(self, 403, {"error":{"code":"superadmin_required",
                        "message":"仅超级管理员可轮询公司来源注册表"}})
                try:
                    limit = max(0, min(int(p.get("limit", 0) or 0), 5000))
                    workers = max(1, min(int(p.get("workers", 4) or 4), 8))
                    attempts = max(1, min(int(p.get("attempts", 2) or 2), 4))
                except (TypeError, ValueError):
                    return _send_json(self, 400, {"error":{"code":"invalid_monitor_options",
                        "message":"轮询参数无效"}})
                source_ids = p.get("sourceIds") if isinstance(p.get("sourceIds"), list) else []
                import source_orchestrator
                result = source_orchestrator.monitor_company_sources(
                    limit=limit, source_ids=source_ids, due_only=bool(p.get("dueOnly")),
                    max_workers=workers, attempts=attempts, trigger_kind="superadmin",
                    normalize=bool(p.get("normalize", True)))
                store.audit(uid, "superadmin", "company_source_registry_monitor",
                            detail=f"eligible={result['eligible']} checked={result['checked']} "
                                   f"healthy={result['healthy']} failed={result['failed']} "
                                   f"new={result['new']} changed={result['changed']}")
                return _send_json(self, 200, {"result":result})
            if (u.path.startswith("/api/v2/admin/source-migrations/")
                    and u.path.endswith("/transition") and self.command == "POST"):
                if not is_superadmin:
                    return _send_json(self, 403, {"error":{"code":"superadmin_required",
                        "message":"仅超级管理员可切换或回滚公司来源"}})
                company_id = urllib.parse.unquote(
                    u.path[len("/api/v2/admin/source-migrations/"):-len("/transition")]
                ).strip("/")
                import source_migration
                current = source_migration.get_company_migration(company_id)
                if not current:
                    return _send_json(self, 404, {"error":{
                        "code":"migration_company_not_found",
                        "message":"该公司尚未进入来源迁移批次"}})
                action = str(p.get("action") or "").strip()
                reason = str(p.get("reason") or "").strip()[:500]
                try:
                    expected_version = int(p.get(
                        "expectedVersion", current["state_version"]))
                except (TypeError, ValueError):
                    return _send_json(self, 400, {"error":{
                        "code":"invalid_state_version","message":"迁移状态版本无效"}})
                if action == "rollback":
                    target = str(p.get("targetState") or "FALLBACK_ACTIVE")
                    status, item = source_migration.rollback_company(
                        company_id, uid, target_state=target, reason=reason,
                        expected_version=expected_version)
                else:
                    target_by_action = {
                        "shadow": "SHADOW_SYNC",
                        "ready": "READY_TO_SWITCH",
                        "switch": "OFFICIAL_PRIMARY",
                        "pause": "PAUSED",
                        "legacy": "LEGACY_ONLY",
                    }
                    target = target_by_action.get(action, "")
                    if not target:
                        return _send_json(self, 400, {"error":{
                            "code":"invalid_migration_action",
                            "message":"公司来源迁移动作无效"}})
                    if action == "switch" and str(p.get("confirmation") or "") != current["company_name"]:
                        return _send_json(self, 409, {"error":{
                            "code":"company_confirmation_required",
                            "message":"首次正式切换必须输入完整公司名称人工确认"}})
                    status, item = source_migration.transition_company(
                        company_id, target, uid, reason=reason,
                        expected_version=expected_version,
                        manual_confirm=action == "switch")
                status_map = {
                    "not_found": (404, "migration_company_not_found"),
                    "version_conflict": (409, "migration_version_conflict"),
                    "invalid_transition": (409, "invalid_migration_transition"),
                    "not_ready": (409, "migration_not_ready"),
                    "manual_confirmation_required": (
                        409, "manual_confirmation_required"),
                    "invalid_rollback_target": (400, "invalid_rollback_target"),
                    "promotion_failed": (500, "official_promotion_failed"),
                    "feature_disabled": (409, "official_primary_switch_disabled"),
                }
                if status != "ok":
                    http_status, code = status_map.get(
                        status, (400, "migration_transition_failed"))
                    return _send_json(self, http_status, {"error":{
                        "code":code, "message":"公司来源状态未变更",
                        "detail":item}})
                store.audit(
                    uid, "superadmin", "company_source_migration_transition",
                    detail=(
                        f"company={company_id};action={action};"
                        f"target={target};version={item.get('state_version')};"
                        f"reason={reason}"
                    ))
                return _send_json(self, 200, {
                    "migration": item,
                    "metrics": source_migration.dashboard_metrics(),
                    "batch": source_migration.batch_report(limit=20),
                })
            if u.path.startswith("/api/v2/admin/source-discovery/") and self.command == "PUT":
                if not is_superadmin:
                    return _send_json(self, 403, {"error":{"code":"superadmin_required",
                        "message":"仅超级管理员可审核来源发现候选"}})
                candidate_id = urllib.parse.unquote(
                    u.path[len("/api/v2/admin/source-discovery/"):].strip("/"))
                result, item = store.review_source_discovery_candidate(
                    candidate_id, uid, str(p.get("decision") or ""))
                if result in ("invalid", "not_found"):
                    return _send_json(self, 400 if result == "invalid" else 404,
                                      {"error":{"code":"source_discovery_" + result,
                                                "message":"来源候选审核状态或记录无效"}})
                store.audit(uid, "superadmin", "source_discovery_review",
                            detail=f"candidate={candidate_id};decision={p.get('decision')}")
                return _send_json(self, 200, {"source": item})
            if u.path == "/api/v2/admin/catalog-consistency" and self.command == "POST":
                if not is_superadmin:
                    return _send_json(self, 403, {"error":{"code":"superadmin_required",
                        "message":"仅超级管理员可运行目录一致性审计"}})
                result = store.get_catalog_consistency_audit()
                store.audit(uid, "superadmin", "catalog_consistency_audit",
                            detail=json.dumps(result, ensure_ascii=False, default=_json_default))
                return _send_json(self, 200, result)
            if (u.path.startswith("/api/v2/admin/sources/")
                    and u.path.endswith("/capture-public") and self.command == "POST"):
                if not is_superadmin:
                    return _send_json(self, 403, {"error":{"code":"superadmin_required",
                        "message":"仅超级管理员可运行公开文档采集"}})
                source_id = urllib.parse.unquote(
                    u.path[len("/api/v2/admin/sources/"):-len("/capture-public")]).strip("/")
                import source_authorization
                result = source_authorization.capture_public_sources([source_id])
                if result.get("error") == "runtime_unavailable":
                    return _send_json(self, 503, {
                        "error":{"code":"public_capture_runtime_unavailable",
                                 "message":"公开浏览器采集运行环境尚未安装"},
                        "runtime": result.get("runtime") or {},
                    })
                if not result.get("checked"):
                    return _send_json(self, 404, {
                        "error":{"code":"public_capture_source_not_found",
                                 "message":"该来源未登记为免授权公开文档"},
                    })
                store.audit(
                    uid, "superadmin", "public_document_monitor",
                    detail=json.dumps(result, ensure_ascii=False, default=_json_default)[:2000])
                return _send_json(self, 200, {"result": result})
            if (u.path.startswith("/api/v2/admin/sources/")
                    and u.path.endswith("/authorization") and self.command == "POST"):
                if not is_superadmin:
                    return _send_json(self, 403, {"error":{"code":"superadmin_required",
                        "message":"仅超级管理员可发起来源授权"}})
                source_id = urllib.parse.unquote(
                    u.path[len("/api/v2/admin/sources/"):-len("/authorization")]).strip("/")
                import source_authorization
                result, authorization = source_authorization.start(source_id, uid)
                if result == "cloud_capture_disabled":
                    return _send_json(self, 409, {
                        "error": {
                            "code": "cloud_capture_disabled",
                            "message": "登录型来源必须在用户 Mac client_sync 抓取后上传快照",
                        },
                        "runtime": authorization.get("runtime") if authorization else {},
                    })
                if result == "runtime_unavailable":
                    return _send_json(self, 503, {"error":{"code":"authorization_runtime_unavailable",
                        "message":"云端授权运行环境尚未启用，请先配置独立加密密钥并安装浏览器运行时"},
                        "runtime": authorization.get("runtime") if authorization else {}})
                if result == "not_found":
                    return _send_json(self, 404, {"error":{"code":"source_not_found","message":"来源不存在"}})
                if result == "not_required":
                    return _send_json(self, 400, {"error":{"code":"authorization_not_required",
                        "message":"公开来源不需要扫码授权"}})
                if result != "ok":
                    return _send_json(self, 500, {"error":{"code":"authorization_start_failed",
                        "message":"无法启动云端授权会话，请查看服务端运行状态"}})
                return _send_json(self, 202, {"authorization":authorization})
            if (u.path.startswith("/api/v2/admin/source-authorizations/")
                    and u.path.endswith("/input") and self.command == "POST"):
                if not is_superadmin:
                    return _send_json(self, 403, {"error":{"code":"superadmin_required",
                        "message":"仅超级管理员可提交飞书登录验证"}})
                session_id = urllib.parse.unquote(
                    u.path[len("/api/v2/admin/source-authorizations/"):-len("/input")]).strip("/")
                import source_authorization
                result, authorization = source_authorization.submit_interaction(
                    session_id, uid, str(p.get("kind") or ""), p.get("value"))
                errors = {
                    "not_found": (404, "authorization_not_found", "授权会话不存在"),
                    "not_supported": (400, "authorization_input_not_supported",
                                      "该平台不需要手机号验证码通道"),
                    "not_active": (409, "authorization_not_active", "授权会话已经结束"),
                    "invalid_kind": (400, "authorization_input_invalid",
                                     "只允许提交手机号或短信验证码"),
                    "invalid_value": (400, "authorization_input_invalid",
                                      "手机号或验证码格式不正确"),
                    "busy": (409, "authorization_input_pending",
                             "上一条验证信息正在处理，请稍后再试"),
                }
                if result != "ok":
                    code, error_code, message = errors.get(
                        result, (400, "authorization_input_failed", "验证信息提交失败"))
                    return _send_json(
                        self, code, {"error":{"code":error_code,"message":message}})
                return _send_json(self, 202, {"authorization": authorization})
            if (u.path.startswith("/api/v2/admin/source-authorizations/")
                    and u.path.endswith("/cancel") and self.command == "POST"):
                if not is_superadmin:
                    return _send_json(self, 403, {"error":{"code":"superadmin_required",
                        "message":"仅超级管理员可取消来源授权"}})
                session_id = urllib.parse.unquote(
                    u.path[len("/api/v2/admin/source-authorizations/"):-len("/cancel")]).strip("/")
                import source_authorization
                result, authorization = source_authorization.cancel(session_id, uid)
                if result == "not_found":
                    return _send_json(self, 404, {"error":{"code":"authorization_not_found",
                        "message":"授权会话不存在"}})
                if result == "not_active":
                    return _send_json(self, 409, {"error":{"code":"authorization_not_active",
                        "message":"授权会话已经结束"}})
                return _send_json(self, 200, {"authorization": authorization})
            if (u.path.startswith("/api/v2/admin/sources/")
                    and u.path.endswith("/revoke-authorization") and self.command == "POST"):
                if not is_superadmin:
                    return _send_json(self, 403, {"error":{"code":"superadmin_required",
                        "message":"仅超级管理员可撤销来源授权"}})
                source_id = urllib.parse.unquote(
                    u.path[len("/api/v2/admin/sources/"):-len("/revoke-authorization")]).strip("/")
                source = next((row for row in store.get_source_management_rows()
                               if row["sourceId"] == source_id), None)
                if not source:
                    return _send_json(self, 404, {"error":{"code":"source_not_found",
                        "message":"来源不存在"}})
                revoked = store.revoke_source_provider_credential(source["provider"], uid)
                return _send_json(self, 200, {"ok":True,"revoked":revoked,
                    "provider":source["provider"]})
            if (u.path.startswith("/api/v2/admin/sources/")
                    and u.path.endswith("/import") and self.command == "POST"):
                if not is_superadmin:
                    return _send_json(self, 403, {"error":{"code":"superadmin_required",
                        "message":"仅超级管理员可导入已授权的真实表格导出"}})
                source_id = urllib.parse.unquote(
                    u.path[len("/api/v2/admin/sources/"):-len("/import")]).strip("/")
                if source_id not in self._ALLOWED_SOURCES:
                    return _send_json(self, 404, {"error":{"code":"source_not_found","message":"来源不存在"}})
                encoded = str(p.get("fileBase64") or "")
                filename = os.path.basename(str(p.get("fileName") or "authorized-export"))
                if not encoded or len(filename) > 180:
                    return _send_json(self, 400, {"error":{"code":"invalid_export",
                        "message":"请选择有效的 JSON、CSV 或 XLSX 导出文件"}})
                try:
                    raw_export = base64.b64decode(encoded, validate=True)
                except (ValueError, binascii.Error):
                    return _send_json(self, 400, {"error":{"code":"invalid_export",
                        "message":"导出文件编码无效"}})
                if not raw_export or len(raw_export) > config.SYNC_MAX_BODY_MB * 1024 * 1024:
                    return _send_json(self, 413, {"error":{"code":"export_too_large",
                        "message":f"导出文件不能超过 {config.SYNC_MAX_BODY_MB}MB"}})
                import tasks
                try:
                    result = tasks.import_authorized_source_export(
                        source_id, raw_export, filename=filename, actor_user_id=uid)
                except ValueError as exc:
                    messages = {
                        "empty_export": "导出文件为空",
                        "invalid_export_json": "JSON 导出文件格式无效",
                        "unsupported_export_encoding": "导出文件需要使用 UTF-8 编码",
                        "unknown_source": "来源不存在",
                    }
                    return _send_json(self, 400, {"error":{"code":"export_parse_failed",
                        "message":messages.get(str(exc), "导出文件无法解析")}})
                except Exception as exc:
                    return _send_json(self, 422, {"error":{"code":"export_parse_failed",
                        "message":f"未能解析为有效招聘岗位：{str(exc)[:120]}"}})
                return _send_json(self, 200, {"result":result,
                    "ingestionAudit":store.get_source_ingestion_audit()})
            if u.path.startswith("/api/v2/admin/sources/") and self.command == "PUT":
                if not is_superadmin:
                    return _send_json(self, 403, {"error":{"code":"superadmin_required",
                        "message":"仅超级管理员可更换来源链接或更新授权状态"}})
                source_id = urllib.parse.unquote(u.path[len("/api/v2/admin/sources/"):]).strip("/")
                result, source = store.update_source_override(
                    source_id, uid, source_url=p.get("sourceUrl"),
                    enabled=p.get("enabled") if "enabled" in p else None,
                    auth_state=p.get("authState"), operator_note=p.get("operatorNote"))
                errors = {
                    "not_found": (404, "source_not_found", "来源不存在"),
                    "invalid_url": (400, "invalid_source_url", "来源地址必须使用 HTTPS"),
                    "duplicate_url": (409, "duplicate_source_url", "该表格已经登记，请勿重复接入"),
                    "invalid_auth_state": (400, "invalid_auth_state", "授权状态无效"),
                }
                if result != "ok":
                    code, error_code, message = errors.get(result, (400, "source_update_failed", "来源更新失败"))
                    return _send_json(self, code, {"error":{"code":error_code,"message":message}})
                store.audit(uid, "superadmin", "source_override_update",
                            detail=f"source={source_id} enabled={p.get('enabled')} auth={p.get('authState')}")
                return _send_json(self, 200, {"source":source})
            if u.path.startswith("/api/v2/companies/") and u.path.endswith("/watch") and self.command == "PUT":
                company_reference = urllib.parse.unquote(
                    u.path[len("/api/v2/companies/"):-len("/watch")]).strip("/")
                import hybrid_jobs
                hybrid_enabled = hybrid_jobs.enabled_for(actor, is_admin=is_superadmin)
                company_key = _resolve_public_reference(
                    "company", company_reference, hybrid=hybrid_enabled)
                if not company_key:
                    return _send_json(self, 404, {"error":{"code":"company_not_found",
                        "message":"公司不存在"}})
                company_payload = store.get_company_catalog(
                    uid, company_key, 1, 1,
                    hybrid=hybrid_enabled)
                if not company_payload:
                    return _send_json(self, 404, {"error":{"code":"company_not_found","message":"公司不存在"}})
                enabled = bool(p.get("enabled", True))
                store.set_company_watch(uid, company_key, company_payload["company"]["company"],
                                        enabled=enabled, email_enabled=bool(p.get("emailEnabled", True)))
                store.audit(uid, actor.get("role", "user"), "company_watch_update",
                            target_user_id=uid, detail=f"company={company_key} enabled={enabled}")
                return _send_json(self, 200, {"ok":True,"watched":enabled})
            if u.path == "/api/v2/recommendation-mode" and self.command == "PUT":
                if not is_vip:
                    return _send_json(self, 403, {"error":{"code":"vip_required","message":"推荐策略为 VIP 功能"}})
                state = store.save_recommendation_mode(uid, str(p.get("mode") or ""))
                if not state:
                    return _send_json(self, 400, {"error":{"code":"invalid_recommendation_mode",
                        "message":"推荐策略无效"}})
                profile = store.get_profile(uid)
                if profile:
                    store.queue_profile_analysis(uid, profile["profile_version"])
                store.audit(uid, "user", "recommendation_mode_confirm", target_user_id=uid,
                            detail=f"mode={state['recommendationMode']}")
                return _send_json(self, 200, {"recommendationStrategy":{
                    "mode":state["recommendationMode"], "confirmed":state["discoveryConfirmed"]}})
            if u.path == "/api/v2/recommendation-chat" and self.command == "POST":
                if not is_vip:
                    return _send_json(self, 403, {"error":{"code":"vip_required","message":"对话式岗位精选为 VIP 功能"}})
                action = str(p.get("action") or "").strip().lower()
                if action in ("confirm", "reject"):
                    state = store.get_recommendation_preferences(uid)
                    proposal = state.get("pendingProposal") or {}
                    if not proposal:
                        return _send_json(self, 409, {"error":{"code":"no_pending_proposal",
                            "message":"没有待确认的画像调整"}})
                    if action == "reject":
                        store.reject_recommendation_proposal(uid)
                        store.add_recommendation_message(uid, "assistant", "已取消这次调整，当前画像和推荐保持不变。", {"action":"rejected"})
                        return _send_json(self, 200, {"confirmed":False,
                            "messages":store.list_recommendation_messages(uid),
                            "preferences":store.get_recommendation_preferences(uid)})
                    profile_patch = proposal.get("profilePatch") or {}
                    pv = None
                    if profile_patch:
                        try:
                            current_profile = store.get_profile(uid)
                            confirmed = store.normalize_profile_preferences(
                                profile_patch, current=current_profile)
                            confirmed = store.normalize_profile_graduation(
                                confirmed, current=current_profile, strict=True)
                        except store.ProfileValidationError as exc:
                            return _send_json(self, 400, {"error":{"code":exc.code,
                                "message":exc.message,"field":exc.field}})
                        pv = store.upsert_profile(uid, self._norm_profile_fields(confirmed))
                    store.save_recommendation_preferences(
                        uid, state.get("preferenceText"), proposal.get("structured") or {})
                    current_profile = store.get_profile(uid)
                    if current_profile:
                        store.queue_profile_analysis(
                            uid, pv or current_profile["profile_version"])
                    store.add_recommendation_message(uid, "assistant", "调整已确认，岗位匹配正在后台更新。", {"action":"confirmed"})
                    store.audit(uid, "user", "recommendation_preference_confirm",
                                target_user_id=uid, detail="fields=" + ",".join(sorted(profile_patch)))
                    return _send_json(self, 200, {"confirmed":True,
                        "appliedChanges":proposal.get("changes") or [],
                        "messages":store.list_recommendation_messages(uid),
                        "preferences":store.get_recommendation_preferences(uid),
                        "analysisStatus":store.get_profile_analysis(uid)})
                message = str(p.get("message") or "").strip()
                if not 2 <= len(message) <= 3000:
                    return _send_json(self, 400, {"error":{"code":"invalid_message","message":"请用 2 至 3000 个字符描述岗位偏好"}})
                import recommendation_chat
                previous = store.get_recommendation_preferences(uid)
                result = recommendation_chat.parse(message, previous.get("structured"))
                store.add_recommendation_message(uid, "user", message, result["parsed"])
                store.save_recommendation_proposal(uid, message, result["proposal"])
                store.add_recommendation_message(uid, "assistant", result["assistant"], result["filters"])
                store.audit(uid, "user", "recommendation_preference_chat", target_user_id=uid,
                            detail=f"mode={result['mode']} keys={sorted(result['parsed'])}")
                return _send_json(self, 200, {**result,
                    "messages":store.list_recommendation_messages(uid),
                    "preferences":store.get_recommendation_preferences(uid)})
            if u.path == "/api/v2/notification-preferences" and self.command == "PUT":
                if not is_vip:
                    return _send_json(self, 403, {"error":{"code":"vip_required","message":"岗位邮件提醒为 VIP 功能"}})
                result = store.save_notification_preferences(
                    uid, bool(p.get("emailEnabled", True)),
                    str(p.get("frequency") or "daily"), p.get("minScore", 75),
                    p.get("quietStart", "22:00"), p.get("quietEnd", "08:00"),
                    bool(p.get("dailyRecommendationsEnabled", True)))
                if result != "ok":
                    return _send_json(self, 400, {"error":{"code":result,"message":"提醒设置无效"}})
                store.audit(uid, actor.get("role", "user"), "notification_preferences_update",
                            target_user_id=uid, ip=ip)
                return _send_json(self, 200, {"preferences":store.get_notification_preferences(uid)})
            if u.path == "/api/v2/account/password" and self.command == "PUT":
                result = store.change_own_password(
                    uid, p.get("currentPassword"), p.get("newPassword"),
                    current_session_id=s.get("session_id", ""))
                errors = {
                    "invalid_password": (403, "invalid_current_password", "当前密码不正确"),
                    "password_too_short": (400, "password_too_short", "新密码至少需要 8 个字符"),
                }
                if result != "ok":
                    code, error_code, message = errors.get(
                        result, (400, "password_change_failed", "密码修改失败"))
                    return _send_json(self, code, {"error":{"code":error_code,"message":message}})
                store.audit(uid, actor.get("role", "user"), "own_password_change",
                            target_user_id=uid, ip=ip)
                return _send_json(self, 200, {"ok":True})
            if u.path == "/api/v2/account/profile" and self.command == "PUT":
                result, account = store.update_own_display_name(
                    uid, p.get("displayName"))
                errors = {
                    "empty_display_name": (400, "empty_display_name", "昵称不能为空"),
                    "invalid_display_name": (400, "invalid_display_name", "昵称应为 1 至 80 个有效字符"),
                    "not_found": (404, "account_not_found", "账号不存在"),
                }
                if result != "ok":
                    code, error_code, message = errors[result]
                    return _send_json(self, code, {"error": {
                        "code": error_code, "message": message}})
                store.audit(uid, actor.get("role", "user"), "own_display_name_update",
                            target_user_id=uid, ip=ip)
                return _send_json(self, 200, {"account": {
                    "displayName": account["display_name"],
                    "email": account["email"],
                }})
            if u.path == "/api/v2/account/switch" and self.command == "POST":
                store.audit(uid, actor.get("role", "user"), "account_switch",
                            target_user_id=uid, ip=ip)
                store.revoke_session(s.get("session_id", ""))
                return _send_json(self, 200, {
                    "ok": True,
                    "redirect": "/login?switch=1",
                    "accountHint": {
                        "displayName": actor.get("display_name", "") if actor else "",
                        "email": actor.get("email", "") if actor else "",
                    },
                }, extra={"Set-Cookie": _cookie_header("", max_age=0)})
            if u.path == "/api/v2/account/privacy" and self.command == "PUT":
                store.save_privacy_preferences(
                    uid, bool(p.get("recommendationLearning", True)),
                    bool(p.get("usageAnalytics", False)))
                store.audit(uid, actor.get("role", "user"), "privacy_preferences_update",
                            target_user_id=uid, ip=ip)
                return _send_json(self, 200, {
                    "preferences": store.get_privacy_preferences(uid),
                })
            if (u.path.startswith("/api/v2/account/sessions/")
                    and self.command == "PUT"):
                session_id = urllib.parse.unquote(
                    u.path[len("/api/v2/account/sessions/"):]).strip("/")
                result = store.revoke_user_session(
                    uid, session_id, current_session_id=s.get("session_id", ""))
                if result == "current_session":
                    return _send_json(self, 409, {"error":{
                        "code":"current_session_protected",
                        "message":"当前设备请使用退出登录，不可从设备列表强制撤销"}})
                if result != "ok":
                    return _send_json(self, 404, {"error":{
                        "code":"session_not_found",
                        "message":"登录设备不存在或已退出"}})
                store.audit(uid, actor.get("role", "user"), "own_session_revoke",
                            target_user_id=uid, detail=f"session={session_id[:16]}", ip=ip)
                return _send_json(self, 200, {"ok":True})
            if u.path.startswith("/api/v2/jobs/") and u.path.endswith("/feedback") and self.command == "PUT":
                if not is_vip:
                    return _send_json(self, 403, {"error":{"code":"vip_required","message":"推荐学习反馈为 VIP 功能"}})
                job_reference = urllib.parse.unquote(
                    u.path[len("/api/v2/jobs/"):-len("/feedback")]).strip("/")
                job_id = _resolve_public_reference("job", job_reference, hybrid=True)
                if not job_id:
                    return _send_json(self, 404, {"error":{"code":"job_not_found",
                        "message":"岗位不存在"}})
                if not _public_job_target_visible(actor, is_superadmin, job_id):
                    return _send_json(self, 404, {"error":{"code":"job_not_found","message":"岗位不存在"}})
                result = store.set_job_feedback(uid, job_id, str(p.get("outcome") or ""),
                                                str(p.get("reason") or ""), str(p.get("note") or ""))
                if result == "not_found":
                    return _send_json(self, 404, {"error":{"code":"job_not_found","message":"岗位不存在"}})
                if result != "ok":
                    return _send_json(self, 400, {"error":{"code":"invalid_feedback","message":"反馈类型无效"}})
                return _send_json(self, 200, {"ok":True})
            if u.path.startswith("/api/v2/admin/users/") and self.command == "PUT":
                if not is_superadmin:
                    return _send_json(self, 403, {"error":{"code":"superadmin_required","message":"仅超级管理员可修改用户权限"}})
                target_user_id = urllib.parse.unquote(u.path[len("/api/v2/admin/users/"):]).strip("/")
                result, user = store.update_user_access(
                    uid, target_user_id, role=p.get("role"), account_status=p.get("accountStatus"),
                    grant_days=p.get("grantDays"), revoke_vip=bool(p.get("revokeVip")),
                    permanent_vip=bool(p.get("permanentVip")),
                    actor_is_superadmin=is_superadmin)
                errors = {
                    "not_found": (404, "user_not_found", "用户不存在"),
                    "invalid_role": (400, "invalid_role", "角色值无效"),
                    "invalid_status": (400, "invalid_account_status", "账号状态无效"),
                    "invalid_days": (400, "invalid_grant_days", "会员天数必须在1至3650天之间"),
                    "last_admin": (409, "last_admin_protected", "必须保留至少一个启用中的管理员"),
                    "superadmin_required": (403, "superadmin_required", "只有超级管理员可以分配管理员角色"),
                    "superadmin_protected": (403, "superadmin_protected", "超级管理员账号不能在此处降级或停用"),
                    "nothing_to_update": (400, "nothing_to_update", "没有需要修改的权限"),
                }
                if result != "ok":
                    code, error_code, message = errors.get(result, (400, "user_access_update_failed", "权限更新失败"))
                    return _send_json(self, code, {"error":{"code":error_code,"message":message}})
                store.audit(uid, "admin", "user_access_update", target_user_id=target_user_id,
                    detail=f"role={p.get('role')} status={p.get('accountStatus')} grantDays={p.get('grantDays')} revoke={bool(p.get('revokeVip'))}")
                return _send_json(self, 200, {"user":_admin_user_public(user)})
            if u.path == "/api/v2/resumes" and self.command == "POST":
                if not is_vip:
                    return _send_json(self, 403, {"error":{"code":"vip_required","message":"上传与管理简历为 VIP 功能"}})
                status, resume = store.create_resume(
                    uid, p.get("name"), p.get("fileName"), p.get("fileBase64"),
                    p.get("contentText", ""), p.get("selectedTemplateId", "classic"))
                errors = {
                    "unsupported_type": (415, "unsupported_resume_type", "仅支持 PDF、DOCX、TXT 和 Markdown 简历"),
                    "file_too_large": (413, "resume_too_large", "简历文件不能超过 5MB"),
                    "invalid_file": (400, "invalid_resume_file", "简历文件无法识别或已损坏"),
                    "resume_limit": (409, "resume_limit", "最多同时保留 10 份在用简历，请先归档旧版本"),
                }
                if status != "ok":
                    code, error_code, message = errors.get(status, (400, "resume_upload_failed", "简历上传失败"))
                    return _send_json(self, code, {"error":{"code":error_code,"message":message}})
                store.audit(uid, "user", "resume_upload", target_user_id=uid,
                            detail=f"resume={resume['resume_id']} size={resume['file_size']}")
                return _send_json(self, 201, {"resume":resume})
            if u.path.startswith("/api/v2/resumes/") and u.path.endswith("/profile-extraction") and self.command == "POST":
                if not is_vip:
                    return _send_json(self, 403, {"error":{"code":"vip_required","message":"简历画像提取为 VIP 功能"}})
                resume_id = urllib.parse.unquote(
                    u.path[len("/api/v2/resumes/"):-len("/profile-extraction")]).strip("/")
                status, proposal = store.extract_resume_profile_proposal(uid, resume_id)
                errors = {
                    "resume_not_found": (404, "resume_not_found", "简历不存在"),
                    "resume_text_required": (422, "resume_text_required", "该文件尚无可可靠提取的文本，请先补充正文"),
                    "no_extractable_fields": (422, "no_extractable_fields", "未在简历原文中识别到可确认的画像字段"),
                }
                if status != "ok":
                    code, error_code, message = errors.get(status, (400, "resume_extraction_failed", "简历提取失败"))
                    return _send_json(self, code, {"error":{"code":error_code,"message":message}})
                store.audit(uid, "user", "resume_profile_extract", target_user_id=uid,
                            detail=f"resume={resume_id} draft={proposal['draftId']} fields={len(proposal['items'])}")
                return _send_json(self, 200, {"proposal":proposal})
            if u.path.startswith("/api/v2/resumes/") and u.path.endswith("/profile-extraction/confirm") and self.command == "POST":
                if not is_vip:
                    return _send_json(self, 403, {"error":{"code":"vip_required","message":"简历画像提取为 VIP 功能"}})
                resume_id = urllib.parse.unquote(
                    u.path[len("/api/v2/resumes/"):-len("/profile-extraction/confirm")]).strip("/")
                if not store.get_resume(uid, resume_id):
                    return _send_json(self, 404, {"error":{"code":"resume_not_found","message":"简历不存在"}})
                draft_id = str(p.get("draftId") or "")
                confirmed_fields = p.get("confirmedFields") or {}
                if not draft_id or not isinstance(confirmed_fields, dict):
                    return _send_json(self, 400, {"error":{"code":"invalid_confirmation","message":"请选择要写入画像的字段"}})
                result, pv = store.confirm_profile_draft(draft_id, uid, confirmed_fields)
                error_map = {"forbidden": (403, "forbidden_draft", "不能确认他人的提取结果"),
                             "notfound": (404, "draft_not_found", "提取结果不存在"),
                             "empty": (400, "no_confirmed_fields", "至少确认一个可写入字段")}
                if result != "ok":
                    code, error_code, message = error_map[result]
                    return _send_json(self, code, {"error":{"code":error_code,"message":message}})
                store.queue_profile_analysis(uid, pv)
                store.audit(uid, "user", "resume_profile_confirm", target_user_id=uid,
                            detail=f"resume={resume_id} draft={draft_id} fields={','.join(sorted(confirmed_fields))}")
                return _send_json(self, 200, {"profile":_profile_public(store.get_profile(uid)),
                    "analysisStatus":store.get_profile_analysis(uid)})
            if u.path.startswith("/api/v2/resumes/") and u.path.endswith("/variants") and self.command == "POST":
                if not is_vip:
                    return _send_json(self, 403, {"error":{"code":"vip_required","message":"公司·岗位定制简历为 VIP 功能"}})
                resume_id = urllib.parse.unquote(u.path[len("/api/v2/resumes/"):-len("/variants")]).strip("/")
                job_id = _resolve_public_reference(
                    "job", str(p.get("jobId") or ""), hybrid=True)
                if not job_id:
                    return _send_json(self, 404, {"error":{"code":"job_not_found",
                        "message":"目标岗位不存在"}})
                if not _public_job_target_visible(actor, is_superadmin, job_id):
                    return _send_json(self, 404, {"error":{"code":"job_not_found","message":"目标岗位不存在"}})
                status, resume = store.create_resume_variant(
                    uid, resume_id, job_id, str(p.get("name") or ""),
                    str(p.get("selectedTemplateId") or ""))
                errors = {
                    "resume_not_found": (404, "resume_not_found", "源简历不存在"),
                    "job_not_found": (404, "job_not_found", "目标岗位不存在"),
                    "job_not_specific": (422, "job_not_specific", "请选择已公开具体岗位名称的单岗位"),
                    "resume_text_required": (422, "resume_text_required", "请先补充可编辑的简历正文"),
                    "resume_limit": (409, "resume_limit", "最多同时保留 10 份在用简历，请先归档旧版本"),
                }
                if status != "ok":
                    code, error_code, message = errors.get(status, (400, "resume_variant_failed", "定制版本创建失败"))
                    return _send_json(self, code, {"error":{"code":error_code,"message":message}})
                store.audit(uid, "user", "resume_variant_create", target_user_id=uid,
                            detail=f"source={resume_id} variant={resume['resume_id']} job={p.get('jobId')}")
                return _send_json(self, 201, {"resume":resume})
            if u.path.startswith("/api/v2/resumes/") and u.path.endswith("/analyze") and self.command == "POST":
                if not is_vip:
                    return _send_json(self, 403, {"error":{"code":"vip_required","message":"按岗位定制简历为 VIP 功能"}})
                resume_id = urllib.parse.unquote(u.path[len("/api/v2/resumes/"):-len("/analyze")]).strip("/")
                job_id = _resolve_public_reference(
                    "job", str(p.get("jobId") or ""), hybrid=True)
                if not job_id:
                    return _send_json(self, 404, {"error":{"code":"job_not_found",
                        "message":"目标岗位不存在"}})
                if not _public_job_target_visible(actor, is_superadmin, job_id):
                    return _send_json(self, 404, {"error":{"code":"job_not_found","message":"目标岗位不存在"}})
                status, result = store.analyze_resume_for_job(uid, resume_id, job_id)
                errors = {
                    "resume_not_found": (404, "resume_not_found", "简历不存在"),
                    "job_not_found": (404, "job_not_found", "目标岗位不存在"),
                    "resume_text_required": (422, "resume_text_required", "需要先补充可分析的简历正文"),
                }
                if status != "ok":
                    code, error_code, message = errors.get(status, (400, "resume_analysis_failed", "简历分析失败"))
                    return _send_json(self, code, {"error":{"code":error_code,"message":message}})
                store.audit(uid, "user", "resume_job_analysis", target_user_id=uid,
                            detail=f"resume={resume_id} job={p.get('jobId')}")
                return _send_json(self, 200, {"analysis":result})
            if u.path.startswith("/api/v2/resumes/") and self.command == "PUT":
                if not is_vip:
                    return _send_json(self, 403, {"error":{"code":"vip_required","message":"简历管理为 VIP 功能"}})
                resume_id = urllib.parse.unquote(u.path[len("/api/v2/resumes/"):])
                status, resume = store.update_resume(uid, resume_id, p)
                if status == "not_found":
                    return _send_json(self, 404, {"error":{"code":"resume_not_found","message":"简历不存在"}})
                if status in ("invalid_name", "invalid_template"):
                    return _send_json(self, 400, {"error":{"code":status,"message":"简历信息无效"}})
                return _send_json(self, 200, {"resume":resume})
            if u.path == "/api/v2/admin/openings/extract" and self.command == "POST":
                if not is_admin:
                    return _send_json(self, 403, {"error":{"code":"admin_required","message":"仅管理员可生成拆分候选"}})
                try: limit = max(0, min(int(p.get("limit", 200) or 200), 5000))
                except (TypeError, ValueError): limit = 200
                parent_job_id = str(p.get("parentJobId", "") or "").strip() or None
                result = store.generate_opening_candidates(limit=limit, parent_job_id=parent_job_id)
                store.audit(uid, "admin", "opening_candidates_generate",
                            detail=f"limit={limit} parent={parent_job_id or '*'} new={result['newCandidates']}")
                return _send_json(self, 200, {"result":result,"stats":store.get_opening_stats()})
            if u.path == "/api/v2/admin/openings/ai-extract" and self.command == "POST":
                if not is_admin:
                    return _send_json(self, 403, {"error":{"code":"admin_required","message":"仅管理员可运行AI岗位提取"}})
                try: limit = max(1, min(int(p.get("limit", 30) or 30), 100))
                except (TypeError, ValueError): limit = 30
                parent_job_id = str(p.get("parentJobId", "") or "").strip() or None
                result = store.generate_ai_opening_candidates(limit=limit, parent_job_id=parent_job_id)
                if result["mode"] == "unavailable":
                    return _send_json(self, 503, {"error":{"code":"ai_not_configured","message":"AI提取服务尚未配置，未生成任何候选"}})
                if result["mode"] == "failed" and not result["validResponses"]:
                    return _send_json(self, 502, {"error":{"code":"ai_extraction_failed","message":"AI提取请求失败，未写入未经验证的结果"}})
                store.audit(uid, "admin", "opening_ai_extract",
                            detail=f"limit={limit} parent={parent_job_id or '*'} valid={result['validResponses']} new={result['newCandidates']} rejected={result['rejectedOutputs']}")
                return _send_json(self, 200, {"result":result,"stats":store.get_opening_stats()})
            if u.path.startswith("/api/v2/admin/openings/") and self.command == "PUT":
                if not is_admin:
                    return _send_json(self, 403, {"error":{"code":"admin_required","message":"仅管理员可审核岗位拆分"}})
                opening_id = urllib.parse.unquote(u.path[len("/api/v2/admin/openings/"):])
                status = str(p.get("reviewStatus", ""))
                fields = p.get("fields") if isinstance(p.get("fields"), dict) else {}
                result, opening = store.review_opening(opening_id, uid, status, fields)
                if result == "not_found":
                    return _send_json(self, 404, {"error":{"code":"opening_not_found","message":"候选岗位不存在"}})
                if result == "invalid_status":
                    return _send_json(self, 400, {"error":{"code":"invalid_review_status","message":"审核状态无效"}})
                if result == "missing_required":
                    return _send_json(self, 400, {"error":{"code":"missing_required_fields","message":"核验前必须补齐公司和岗位名称"}})
                if result == "duplicate":
                    return _send_json(self, 409, {"error":{"code":"duplicate_opening","message":"同一招聘信息下已存在相同岗位"}})
                # The startup preload covers the complete public catalog, but
                # an administrator can promote a new opening while this
                # process is already serving requests. Register only that
                # exact newly public target in the in-memory reverse map so
                # its freshly minted reference resolves without a catalog
                # scan. The raw ID never crosses the HTTP boundary.
                if status in ("structured", "verified"):
                    public_references.public_reference("job", opening_id)
                store.audit(uid, "admin", "opening_review", detail=f"opening={opening_id} status={status}")
                return _send_json(self, 200, {"opening":opening,"stats":store.get_opening_stats()})
            if u.path == "/api/v2/applications" and self.command == "POST":
                job_id = _resolve_public_reference(
                    "job", str(p.get("jobId", "")), hybrid=True)
                status = str(p.get("status", "intended"))
                if not job_id:
                    return _send_json(self, 404, {"error":{"code":"job_not_found",
                        "message":"岗位不存在"}})
                if not _public_job_target_visible(actor, is_superadmin, job_id):
                    return _send_json(self, 404, {"error":{"code":"job_not_found","message":"岗位不存在"}})
                target = (store.get_job(job_id) if is_admin else store.get_job_opportunity_target(job_id)) or store.get_opening_target(job_id)
                if not target: return _send_json(self, 404, {"error":{"code":"job_not_found","message":"岗位不存在"}})
                store.add_application(uid, job_id, status=status, note=str(p.get("note", "")))
                store.audit(uid,"user","application_add",target_user_id=uid,detail=f"job={job_id}")
                return _send_json(self, 201, {"application":_application_public(
                    store.get_application(uid, job_id))})
            if u.path.startswith("/api/v2/applications/") and self.command == "PUT":
                job_reference = urllib.parse.unquote(
                    u.path[len("/api/v2/applications/"):])
                job_id = _resolve_public_reference("job", job_reference, hybrid=True)
                if not job_id:
                    return _send_json(self, 404, {"error":{"code":"job_not_found",
                        "message":"岗位不存在"}})
                if not _public_job_target_visible(actor, is_superadmin, job_id):
                    return _send_json(self, 404, {"error":{"code":"job_not_found","message":"岗位不存在"}})
                target = (store.get_job(job_id) if is_admin else store.get_job_opportunity_target(job_id)) or store.get_opening_target(job_id)
                if not target: return _send_json(self, 404, {"error":{"code":"job_not_found","message":"岗位不存在"}})
                status = p.get("status"); note = p.get("note")
                if status is None and note is None: return _send_json(self, 400, {"error":{"code":"nothing_to_update","message":"没有可更新内容"}})
                if not store.update_application(uid,job_id,status=status,note=note): store.add_application(uid,job_id,status=status or "intended",note=note or "")
                store.audit(uid,"user","application_update",target_user_id=uid,detail=f"job={job_id} status={status}")
                return _send_json(self, 200, {"application":_application_public(
                    store.get_application(uid, job_id))})
            if u.path == "/api/v2/profile" and self.command == "PUT":
                if not is_vip:
                    return _send_json(self, 403, {"error":{"code":"vip_required","message":"求职画像与智能诊断为 VIP 专属功能"}})
                try:
                    fields = self._norm_profile_fields(_validated_profile_fields(
                        p, current=store.get_profile(uid)))
                except store.ProfileValidationError as exc:
                    return _send_json(self, 400, {"error":{"code":exc.code,
                        "message":exc.message,"field":exc.field}})
                pv = store.upsert_profile(uid, fields)
                store.queue_profile_analysis(uid, pv)
                store.audit(uid,"user","profile_update",target_user_id=uid,detail=f"profile_version={pv}")
                return _send_json(self, 200, _profile_payload(uid, is_vip))
            if u.path == "/api/profile/draft":
                if not is_vip:
                    return _send_json(self, 403, {"error":{"code":"vip_required","message":"求职画像为 VIP 专属功能"}})
                # 验收 #四.2: 仅生成画像草稿(4 分类), 持久化到 profile_drafts, 绝不写入正式画像; 需用户确认
                fields = {k: p.get(k) for k in
                    ["grad_year","degree","school_ug","major_ug","school_grad","major_grad",
                     "intent_positions","intent_industries","intent_cities","salary_floor",
                     "tech_tolerance","accept_sales","accept_travel","accept_onsite","accept_shift",
                     "excluded_positions","career_direction","self_intro","experiences","languages","pref_weights"]}
                fields = self._norm_profile_fields(fields)
                draft = scoring.draft_profile_from_self_intro(fields)
                draft_id = "pd_" + secrets.token_hex(16)
                store.save_profile_draft(uid, draft_id, draft["mode"], draft["raw_summary"], draft["structured"])
                store.audit(uid, "user", "profile_draft", target_user_id=uid, detail=f"draft={draft_id} mode={draft['mode']}")
                # v4.2.1: _rate 已消费 api_write 计数
                # 响应不携带 raw_self_intro 全文(DB 仅存截断摘要); 前端用 draft_id 复核
                return _send_json(self, 200, {"ok": True, "draft_id": draft_id,
                    "draft": {k: v for k, v in draft.items() if k != "raw_self_intro"}})
            if u.path == "/api/profile/draft/confirm":
                if not is_vip:
                    return _send_json(self, 403, {"error":{"code":"vip_required","message":"求职画像为 VIP 专属功能"}})
                # 验收 #四.4/#四.5: 仅把用户逐项确认的字段写入正式画像; 绝不接受“整份 raw form 顶替确认”
                draft_id = str(p.get("draft_id", ""))
                if not draft_id:
                    return _send_json(self, 400, {"error": "missing_draft_id"})
                confirmed_fields = p.get("confirmed_fields") or {}
                if not isinstance(confirmed_fields, dict):
                    return _send_json(self, 400, {"error": "bad_confirmed_fields"})
                res, pv = store.confirm_profile_draft(draft_id, uid, confirmed_fields)
                if res == "forbidden":
                    return _send_json(self, 403, {"error": "forbidden_draft"})
                if res == "notfound":
                    return _send_json(self, 404, {"error": "draft_not_found"})
                if res == "empty":
                    return _send_json(self, 400, {"error": "no_confirmed_fields"})
                store.audit(uid, "user", "profile_draft_confirm", target_user_id=uid, detail=f"draft={draft_id} version={pv}")
                store.queue_profile_analysis(uid, pv)
                return _send_json(self, 200, {"ok": True, "profile_version": pv,
                    "analysisStatus": store.get_profile_analysis(uid)})
            if u.path == "/api/profile/draft/cancel":
                if not is_vip:
                    return _send_json(self, 403, {"error":{"code":"vip_required","message":"求职画像为 VIP 专属功能"}})
                # 验收 #四.3: 用户取消草稿
                draft_id = str(p.get("draft_id", ""))
                if not draft_id:
                    return _send_json(self, 400, {"error": "missing_draft_id"})
                res = store.cancel_profile_draft(draft_id, uid)
                if res == "forbidden":
                    return _send_json(self, 403, {"error": "forbidden_draft"})
                if res == "notfound":
                    return _send_json(self, 404, {"error": "draft_not_found"})
                store.audit(uid, "user", "profile_draft_cancel", target_user_id=uid, detail=f"draft={draft_id}")
                # v4.2.1: _rate 已消费 api_write 计数
                return _send_json(self, 200, {"ok": True})
            if u.path == "/api/profile":
                if not is_vip:
                    return _send_json(self, 403, {"error":{"code":"vip_required","message":"求职画像为 VIP 专属功能"}})
                fields = {k: p.get(k) for k in
                    ["grad_year","degree","school_ug","major_ug","school_grad","major_grad",
                     "intent_positions","intent_industries","intent_cities","salary_floor",
                     "tech_tolerance","accept_sales","accept_travel","accept_onsite","accept_shift",
                     "excluded_positions","career_direction","self_intro","experiences","languages","pref_weights"]}
                fields = self._norm_profile_fields(fields)
                pv = store.upsert_profile(uid, fields)
                store.queue_profile_analysis(uid, pv)
                store.audit(uid, "user", "profile_update", target_user_id=uid, detail=f"profile_version={pv}")
                return _send_json(self, 200, {"ok": True, "profile_version": pv,
                    "analysisStatus": store.get_profile_analysis(uid)})
            if u.path == "/api/applications":
                job_id = _resolve_public_reference(
                    "job", str(p.get("job_id", "")),
                    hybrid=config.ENABLE_HYBRID_JOB_READ)
                if not job_id:
                    return _send_json(self, 404, {"error": "job_not_found"})
                if not _public_job_target_visible(actor, is_superadmin, job_id):
                    return _send_json(self, 404, {"error": "job_not_found"})
                target = (store.get_job_opportunity_target(job_id)
                          or store.get_opening_target(job_id))
                if not target and not config.ENABLE_HYBRID_JOB_READ:
                    target = store.get_job(job_id)
                if not target:
                    return _send_json(self, 404, {"error": "job_not_found"})
                if self.command == "PUT":
                    status = str(p.get("status", "")) or None
                    note = p.get("note")
                    if status is None and note is None:
                        return _send_json(self, 400, {"error": "nothing_to_update"})
                    updated = store.update_application(uid, job_id, status=status, note=note)
                    if not updated:
                        store.add_application(uid, job_id, status=status or "intended", note=note or "")
                    store.audit(uid, "user", "application_update", target_user_id=uid,
                                detail=f"job={job_id} status={status}")
                    # v4.2.1: _rate 已消费 api_write 计数
                    return _send_json(self, 200, {"ok": True})
                # POST: 新增投递(想投等)
                store.add_application(uid, job_id, status=str(p.get("status","intended")), note=str(p.get("note","")))
                store.audit(uid, "user", "application_add", target_user_id=uid, detail=f"job={job_id}")
                # v4.2.1: _rate 已消费 api_write 计数
                return _send_json(self, 200, {"ok": True})
            return _send_json(self, 404, {"error": "not_found"})
        except Exception as e:
            import traceback; traceback.print_exc()
            return _send_json(self, 500, {"error": f"server:{e}"})

    # ---- 客户端同步上传处理(验收 #一.4 / #三 / #六) ----
    # client_id / nonce 严格字符集与长度, 来源仅允许白名单, 显式时区感知的 nonce 过期。
    # Keep upload validation in lock-step with the single source registry in
    # config.py.  A duplicated literal here previously rejected the four newly
    # registered document feeds even though collectors/tasks accepted them.
    _ALLOWED_SOURCES = tuple(source["id"] for source in config.SOURCES)
    _CID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,40}$")          # client_id 字符集 + 长度上限
    _NONCE_RE = re.compile(r"^[A-Za-z0-9]{16,64}$")          # nonce 必须为 16~64 位十六进制(由 os.urandom().hex())
    _TZ = datetime.timezone(datetime.timedelta(hours=8))

    def _handle_sync_upload(self, raw, p, ip):
        # Serialize the short authenticate/reserve/stage section so concurrent
        # retries with the same explicit idempotency key reliably observe the
        # first immutable receipt. Database constraints remain the authority
        # across processes.
        with self._SYNC_UPLOAD_LOCK:
            return self._handle_sync_upload_locked(raw, p, ip)

    def _handle_sync_upload_locked(self, raw, p, ip):
        """处理 /api/sync/upload。已通过 Content-Length 预检 + 限流 + JSON 校验。"""
        if not isinstance(p, dict):
            return _send_json(self, 400, {"error": "bad_payload"})
        client_id = str(p.get("client_id", "")).strip()
        ts = p.get("timestamp")
        nonce = str(p.get("nonce", "")).strip()
        sig = str(p.get("signature", "")).strip()
        sources = p.get("sources")
        idempotency_key = str(p.get("idempotency_key") or "").strip()
        explicit_idempotency = bool(idempotency_key)
        dry_run = p.get("dry_run") is True
        sync_mode = str(p.get("sync_mode") or "FULL_SNAPSHOT").strip().upper()
        # 字段齐备 + 字符集/长度严格校验(验收 #六)
        if not client_id or not isinstance(ts, int) or not nonce or not isinstance(sources, dict) or not sig:
            return _send_json(self, 400, {"error": "missing_fields"})
        if not self._CID_RE.match(client_id):
            return _send_json(self, 400, {"error": "client_id_invalid"})
        if not self._NONCE_RE.match(nonce):
            return _send_json(self, 400, {"error": "nonce_invalid"})
        if not idempotency_key:
            # Backward-compatible clients receive deterministic idempotency
            # without weakening replay protection.
            idempotency_key = "legacy-" + hashlib.sha256(raw).hexdigest()
        if len(idempotency_key) > 160:
            return _send_json(self, 400, {"error": "idempotency_key_invalid"})
        if sync_mode not in ("FULL_SNAPSHOT", "INCREMENTAL"):
            return _send_json(self, 400, {"error": "sync_mode_invalid"})
        # 来源白名单(验收 #六: 只接收配置中明确登记的登录型文档源)
        for sid in sources.keys():
            if sid not in self._ALLOWED_SOURCES:
                return _send_json(self, 400, {"error": "unknown_source", "source": sid})
        # 时间戳新鲜度窗口(防过期重放)
        now = int(time.time())
        if abs(now - int(ts)) > config.SYNC_TS_TOLERANCE:
            return _send_json(self, 400, {"error": "timestamp_out_of_window"})
        # 签名校验(确定性规范化: 去除 signature 后 sort_keys 重序列化, 与客户端一致)
        payload = {k: v for k, v in p.items() if k != "signature"}
        canon = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        credential = config.sync_client_credential(client_id)
        existing_client = store.get_sync_client(client_id)
        if (not credential
                or (existing_client and existing_client.get("status") == "REVOKED")):
            store.audit(None, "system", "sync_upload_unknown_client",
                        detail=f"client={client_id} ip={ip}")
            return _send_json(self, 403, {"error": "client_not_active"})
        expect = hmac.new(credential["secret"].encode("utf-8"),
                          f"{client_id}|{ts}|{nonce}|{hashlib.sha256(canon.encode('utf-8')).hexdigest()}".encode("utf-8"),
                          hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expect, sig):
            # 严禁在日志中记录 SYNC_SECRET / Cookie / 快照全文
            store.audit(None, "system", "sync_upload_sigfail",
                        detail=f"client={client_id} nonce_prefix={nonce[:8]} ip={ip}")
            return _send_json(self, 403, {"error": "signature_mismatch"})
        request_hash = hashlib.sha256(canon.encode("utf-8")).hexdigest()
        data_canon = json.dumps(
            {"sync_mode": sync_mode, "sources": sources},
            sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        payload_hash = hashlib.sha256(data_canon.encode("utf-8")).hexdigest()
        previous = store.get_sync_upload_receipt(idempotency_key, client_id)
        if previous and explicit_idempotency:
            if previous.get("payload_hash") != payload_hash:
                return _send_json(self, 409, {"error": "idempotency_key_conflict"})
            try:
                response = json.loads(previous.get("response_json") or "{}")
            except Exception:
                response = {"ok": True, "status": previous.get("status")}
            response["replayed"] = True
            return _send_json(self, 200, response)
        # 签名通过 → 防重放(写入 nonce; 冲突即重放)。过期时间使用【显式时区感知】datetime(验收 #六)
        exp_at = (datetime.datetime.now(self._TZ) + datetime.timedelta(seconds=config.SYNC_NONCE_TTL)).strftime("%Y-%m-%dT%H:%M:%S+08:00")
        if not store.use_nonce(nonce, exp_at):
            return _send_json(self, 409, {"error": "replay_detected"})
        client = store.ensure_sync_client(
            client_id, credential["client_name"], credential["operator_name"],
            store.sync_client_secret_hash(credential["secret"]),
            allow_shared_secret=config.TEST_MODE)
        if not client:
            return _send_json(self, 403, {"error": "client_not_active"})
        accepted_records = 0
        for value in sources.values():
            if isinstance(value, list):
                accepted_records += len(value)
            elif isinstance(value, dict):
                jobs = value.get("jobs")
                accepted_records += (
                    len(jobs) if isinstance(jobs, list)
                    else int(value.get("record_count") or value.get("count") or 0))
        batch_id = str(p.get("batch_id") or (
            "syncb_" + hashlib.sha256(
                f"{sync_mode}\0{payload_hash}".encode("utf-8")
            ).hexdigest()[:24]))
        source_claims = {}
        for sid, spec in sources.items():
            source_canon = json.dumps(
                spec, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            source_claims[sid] = (
                hashlib.sha256(source_canon.encode("utf-8")).hexdigest(),
                sync_mode,
            )
        response = {
            "ok": True,
            "status": "DRY_RUN" if dry_run else "STAGED",
            "dryRun": dry_run,
            "idempotencyKey": idempotency_key,
            "payloadHash": payload_hash,
            "batchId": batch_id,
            "clientId": client_id,
            "operator": client["operator_name"],
            "syncMode": sync_mode,
            "acceptedSources": len(sources),
            "acceptedRecords": accepted_records,
            "new": 0,
            "changed": 0,
            "skipped": 0,
            "failed": 0,
            "anomaly": None,
        }
        reservation = store.reserve_sync_upload(
            client_id, client["operator_name"], idempotency_key,
            request_hash, payload_hash, batch_id, sync_mode, dry_run,
            response, source_claims)
        receipt = reservation["receipt"]
        if reservation["action"] in ("IDEMPOTENT", "DUPLICATE_PAYLOAD"):
            if receipt.get("payload_hash") != payload_hash:
                return _send_json(self, 409, {"error": "idempotency_key_conflict"})
            try:
                response = json.loads(receipt.get("response_json") or "{}")
            except Exception:
                response = {"ok": True, "status": receipt.get("status")}
            response["replayed"] = True
            response["duplicateBatch"] = True
            return _send_json(self, 200, response)
        claimed_sources = reservation["claimed_sources"]
        duplicate_sources = reservation["duplicate_sources"]
        response["duplicateSources"] = duplicate_sources
        response["acceptedSources"] = len(claimed_sources) if not dry_run else len(sources)
        response["receiptId"] = receipt["receipt_id"]
        if not dry_run and not claimed_sources:
            response["status"] = "DUPLICATE"
            response["replayed"] = True
            response["duplicateBatch"] = True
            store.complete_sync_upload_receipt(
                receipt["receipt_id"], "DUPLICATE", response)
        elif not dry_run:
            # 校验和数据库预留通过后再原子落 staged snapshot。只携带本次
            # 成功预留的来源，跨客户端重复来源不会再次进入入库事务。
            staged = {
                "client_id": client_id,
                "operator_name": client["operator_name"],
                "timestamp": ts,
                "generated_at": p.get("generated_at"),
                "sync_mode": sync_mode,
                "batch_id": batch_id,
                "receipt_id": receipt["receipt_id"],
                "idempotency_key": idempotency_key,
                "payload_hash": payload_hash,
                "sources": {sid: sources[sid] for sid in claimed_sources},
            }
            fname = (
                f"snapshot_{client_id}_{batch_id}_{nonce}.json"
                .replace("/", "_"))
            try:
                final = store.stage_snapshot(fname, staged)
            except Exception:
                store.complete_sync_upload_receipt(
                    receipt["receipt_id"], "FAILED",
                    {"ok": False, "status": "FAILED",
                     "error": "snapshot_stage_failed"},
                    source_status="FAILED")
                raise
            response["staged"] = os.path.basename(final)
            store.complete_sync_upload_receipt(
                receipt["receipt_id"], "STAGED", response)
        else:
            store.complete_sync_upload_receipt(
                receipt["receipt_id"], "DRY_RUN", response)
        # Mirror the old receipt table for backward-compatible reporting.  It
        # is no longer the concurrency authority.
        store.record_sync_upload_receipt(
            idempotency_key, client_id, payload_hash,
            response["status"], dry_run, response)
        store.audit(None, "system", "sync_upload_ok",
                    detail=f"client={client_id} ts={ts} nonce_prefix={nonce[:8]} "
                           f"operator={client['operator_name']} bytes={len(raw)} "
                           f"dry_run={dry_run} idempotency={idempotency_key[:24]}")
        return _send_json(self, 200, response)

    def _static(self, path):
        rel = path[len("/static/"):]
        full = os.path.normpath(os.path.join(os.path.dirname(__file__), "static", rel))
        base = os.path.normpath(os.path.join(os.path.dirname(__file__), "static"))
        if not full.startswith(base) or not os.path.isfile(full):
            return _send_json(self, 404, {"error": "not_found"})
        ct = {"css": "text/css", "js": "application/javascript", "png": "image/png",
              "svg": "image/svg+xml"}.get(full.rsplit(".",1)[-1], "application/octet-stream")
        with open(full, "rb") as f: data = f.read()
        self.send_response(200); self.send_header("Content-Type", ct)
        self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)

    def _next_app(self, csrf):
        index = os.path.join(config.PROJECT_DIR, "app", "static", "next", "index.html")
        if not os.path.isfile(index):
            return _send_html(self, pages._layout("JobRadar Next", "<h1>JobRadar Next 尚未构建</h1><p>请在 frontend 目录运行 npm install && npm run build。</p>"), code=503)
        with open(index, "r", encoding="utf-8") as fh: body = fh.read()
        body = body.replace("</head>", f"<meta name='csrf-token' content='{pages.esc(csrf)}'></head>")
        # Keep the legacy external interaction contract for CSP/CSRF checks;
        # the Vue bundle remains the authority for the landing UI.
        body = body.replace("</body>", "<script src='/static/app.js'></script></body>")
        return _send_html(self, body)

def check_schema_compatibility():
    """Read-only startup guard; preparation belongs to explicit CLI commands."""
    connection = store.conn()
    try:
        if connection.backend == "postgresql":
            rows = connection.execute("""
                SELECT table_name FROM information_schema.tables
                 WHERE table_schema='public'
                   AND table_name IN ('schema_migrations','system_meta','users','jobs')
            """).fetchall()
            required = {"schema_migrations", "system_meta", "users", "jobs"}
            migration_state = migration_status_read_only(connection)
        else:
            rows = connection.execute("""
                SELECT name AS table_name FROM sqlite_master
                 WHERE type='table' AND name IN ('system_meta','users','jobs')
            """).fetchall()
            # SQLite remains the self-contained compatibility/test backend.
            # Its explicit initdb path applies schema.sql directly and does
            # not use the PostgreSQL schema_migrations ledger.
            required = {"system_meta", "users", "jobs"}
            migration_state = []
        present = {row["table_name"] for row in rows}
    finally:
        connection.close()
    missing = sorted(required - present)
    pending = [item["version"] for item in migration_state if item["state"] != "APPLIED"]
    if missing or pending:
        raise RuntimeError(
            "database_schema_not_ready:" + json.dumps(
                {"missing_tables": missing, "pending_migrations": pending},
                ensure_ascii=False, sort_keys=True))
    return {"status": "ready", "migrations": len(migration_state)}


def serve():
    config.require_secrets()
    # Fail-fast: production must keep Secure cookies. SECURE_COOKIE=0 is a
    # development-only convenience for HTTP loopback (e.g. Safari on 127.0.0.1).
    if config.JOBRADAR_ENVIRONMENT == "production" and not SECURE_COOKIE:
        raise RuntimeError(
            "SECURE_COOKIE=0 is not allowed in production (JOBRADAR_ENVIRONMENT=production). "
            "Use SECURE_COOKIE=1 or set JOBRADAR_ENVIRONMENT=development for local HTTP."
        )
    compatibility = check_schema_compatibility()
    reference_metrics = store.preload_public_references(
        hybrid=config.ENABLE_HYBRID_JOB_READ)
    database_config = db.load_database_config(config.DB_PATH)
    if database_config.backend == "postgresql":
        database_identity = db.mask_database_url(database_config.database_url)
    else:
        database_identity = database_config.sqlite_path
    srv = ThreadingHTTPServer((config.APP_BIND_HOST, config.APP_PORT), Handler)
    print(f"[job-radar-beta] serving on {config.APP_BIND_HOST}:{config.APP_PORT} "
          f"backend={database_config.backend} database={database_identity} "
          f"schema={compatibility['status']} "
          f"public_reference_preload={reference_metrics['preload_count']}", flush=True)
    srv.serve_forever()
