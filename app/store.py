# -*- coding: utf-8 -*-
"""job-radar-beta v4 · SQLite 数据访问层(单文件库, 无外部依赖)。

所有跨用户查询强制绑定调用方 user_id, 不信任前端传入的 user 字段。
"""
import sqlite3, json, os, re, hashlib, secrets, datetime, base64, binascii, io, zipfile, urllib.parse, unicodedata, threading, time, copy
import xml.etree.ElementTree as ET

import config
import company_public_quality
import enterprise_access
import public_contracts
import public_references
import db
import opening_ai
import opening_normalization
import location_terms
import company_organization_contract as company_org
import governance_facts

TZ = datetime.timezone(datetime.timedelta(hours=8))
DB_PATH = config.DB_PATH
CATALOG_AGGREGATE_CACHE_TTL_SECONDS = config.CATALOG_AGGREGATE_CACHE_TTL_SECONDS
_CATALOG_AGGREGATE_CACHE = {}
_CATALOG_AGGREGATE_CACHE_LOCK = threading.RLock()
_FILTER_FACET_CACHE = {}
_FILTER_FACET_CACHE_LOCK = threading.RLock()
# Facets are catalog-wide aggregates. Keep them short lived and generation
# bound so a normal page load never repeats the same full projection scan.
_FILTER_FACET_CACHE_TTL_SECONDS = 45
_PUBLIC_OPPORTUNITY_TOTAL_CACHE = {}
_PUBLIC_OPPORTUNITY_TOTAL_CACHE_LOCK = threading.RLock()
_PUBLIC_OPPORTUNITY_QUALITY_ORDER_CACHE = {}
_PUBLIC_OPPORTUNITY_QUALITY_ORDER_CACHE_LOCK = threading.RLock()
_COMPANY_LIST_CACHE = {}
_COMPANY_LIST_INFLIGHT = {}
_COMPANY_LIST_CACHE_LOCK = threading.RLock()
_COMPANY_LIST_CACHE_TTL_SECONDS = min(CATALOG_AGGREGATE_CACHE_TTL_SECONDS, 30)
_PUBLIC_COMPANY_TOTAL_CACHE = {}

def now_iso():
    return datetime.datetime.now(TZ).strftime("%Y-%m-%dT%H:%M:%S+08:00")

def today_str():
    return datetime.datetime.now(TZ).strftime("%Y-%m-%d")

def _norm_ws(s):
    """归一化文本用于「变化比对」: 去除全部空白(与 canonical.norm_* 口径一致)。
    仅用于 upsert_job 的 diff 比较, 不影响存储的原始可读文本, 避免同一岗位跨来源
    仅有空格差异(如 '电力电子 电气工程' vs '电力电子电气工程')被误判 changed(验收 #四)。"""
    return re.sub(r"\s+", "", unicodedata.normalize(
        "NFKC", str(s if s is not None else "")))

def extract_company_nature(industry="", explicit=""):
    """仅从来源明示字段或现有行业分类文本中提取企业性质；不根据公司名猜测。"""
    value = (explicit or "").strip()
    if value:
        return value
    text = (industry or "").strip()
    for marker, label in (("央国企", "央国企"), ("中央企业", "央企"), ("央企", "央企"),
                          ("国有企业", "国企"), ("国企", "国企"), ("外资企业", "外企"),
                          ("外企", "外企"), ("事业单位", "事业单位"), ("中外合资", "合资企业"),
                          ("合资企业", "合资企业"), ("民营企业", "民营企业"), ("民企", "民营企业")):
        if marker in text:
            return label
    return ""

def clean_industry_label(industry=""):
    """从历史行业复合文本中移除已单独展示的企业性质词。"""
    text = (industry or "").strip()
    if not text:
        return ""
    nature_tokens = {"央国企", "央企", "中央企业", "国企", "国有企业", "外企", "外资企业",
                     "事业单位", "中外合资", "合资企业", "民企", "民营企业"}
    parts = [part.strip() for part in re.split(r"[/,，;；|]", text) if part.strip()]
    kept = [part for part in parts if part not in nature_tokens]
    return "/".join(kept)

def company_key(company=""):
    """Stable public identifier for a company group without exposing source IDs."""
    normalized = re.sub(r"[\s（）()·•\-—_]+", "", str(company or "")).lower()
    return "co_" + hashlib.sha1(normalized.encode("utf-8")).hexdigest()[:18]


def preload_public_references(hybrid=True):
    """Build the complete public reference index with two bounded batch reads.

    Detail routes must resolve a bookmarked public reference without scanning
    all public jobs or companies.  The identities remain process-local and
    only the HMAC references cross the public HTTP boundary.
    """
    c = conn()
    postgresql = db.database_backend(DB_PATH) == "postgresql"
    quality_rows = None
    try:
        if postgresql:
            c.execute("SET LOCAL work_mem='128MB'")
            c.execute("SET LOCAL jit=off")
            generation_row = c.execute(
                "SELECT value FROM system_meta WHERE key='catalog_data_generation'"
            ).fetchone()
            generation = str(generation_row["value"] if generation_row else "0")
            score_sql = _job_information_quality_score_sql()
            opportunity_rows = c.execute(
                _opportunity_cte(hybrid=hybrid, slim=True) + """,
            preload_rank_inputs AS MATERIALIZED (
                SELECT opp.job_id,opp.recruiting_organization_id,
                       opp.company,opp.deadline_status,opp.opening_quality,
                       opp.apply_url,opp.last_change_at,opp.first_seen_at,
                       opp.canonical_enterprise_nature,opp.enterprise_nature_status,
                       """ + score_sql + """ AS information_completeness,
                       company_key(opp.company) AS company_group_key
                  FROM opportunities opp
                  LEFT JOIN job_enrichments e
                    ON e.job_id=COALESCE(opp.parent_job_id,opp.job_id)
                  LEFT JOIN job_translations t ON t.job_id=opp.job_id
                  LEFT JOIN job_graduate_eligibility g ON g.job_id=opp.root_job_id
                  LEFT JOIN employer_entities job_company
                    ON job_company.employer_id=opp.canonical_employer_id
                 WHERE opp.opening_quality<>'unpublished'
                   AND TRIM(COALESCE(opp.position,''))<>''
            ), preload_ranked AS MATERIALIZED (
                SELECT preload_rank_inputs.*,
                       ROW_NUMBER() OVER (
                         PARTITION BY company_group_key
                         ORDER BY information_completeness DESC,
                                  COALESCE(last_change_at,first_seen_at,'') DESC,job_id
                       ) AS company_quality_rank
                  FROM preload_rank_inputs
            )
            SELECT job_id,recruiting_organization_id,information_completeness,
                   company_quality_rank,canonical_enterprise_nature,
                   enterprise_nature_status
              FROM preload_ranked
             ORDER BY """ + _job_quality_page_order_sql()).fetchall()
            quality_rows = opportunity_rows
        else:
            generation = get_catalog_data_generation()
            opportunity_rows = c.execute(_opportunity_cte(hybrid=hybrid) + """
                SELECT 'job' AS reference_kind,job_id AS internal_value
                  FROM opportunities
                 WHERE TRIM(COALESCE(job_id,''))<>''
                UNION
                SELECT 'organization' AS reference_kind,recruiting_organization_id AS internal_value
                  FROM opportunities
                 WHERE TRIM(COALESCE(recruiting_organization_id,''))<>''
            """).fetchall()
        company_where = " AND ".join(
            _public_company_predicates("e", jobs_alias="jobs"))
        company_rows = c.execute(_employer_catalog_cte(hybrid=hybrid) + """
            SELECT e.employer_id AS internal_value
              FROM employer_entities e
              LEFT JOIN company_job_aggregates jobs ON jobs.employer_id=e.employer_id
             WHERE """ + company_where).fetchall()
        if postgresql:
            final_generation_row = c.execute(
                "SELECT value FROM system_meta WHERE key='catalog_data_generation'"
            ).fetchone()
            final_generation = str(
                final_generation_row["value"] if final_generation_row else "0")
            if final_generation != generation:
                raise RuntimeError(
                    "catalog generation changed during public reference preload")
    finally:
        c.close()
    values = {
        "job": ([row["job_id"] for row in opportunity_rows] if postgresql else
                [row["internal_value"] for row in opportunity_rows
                 if row["reference_kind"] == "job"]),
        "organization": (list(dict.fromkeys(
            row["recruiting_organization_id"] for row in opportunity_rows
            if str(row["recruiting_organization_id"] or "").strip())) if postgresql else
            [row["internal_value"] for row in opportunity_rows
             if row["reference_kind"] == "organization"]),
        "company": [row["internal_value"] for row in company_rows],
    }
    metrics = public_references.replace_preloaded_references(values)
    # The same bounded startup read already knows the exact public job count.
    # Bind it to the catalog generation so the first list request does not
    # need a second COUNT(*) window over the full ranking projection.
    with _PUBLIC_OPPORTUNITY_TOTAL_CACHE_LOCK:
        _PUBLIC_OPPORTUNITY_TOTAL_CACHE[(str(generation), bool(hybrid))] = len(
            values["job"])
    if quality_rows is not None:
        quality_key = (str(generation), bool(hybrid))
        with _PUBLIC_OPPORTUNITY_QUALITY_ORDER_CACHE_LOCK:
            _PUBLIC_OPPORTUNITY_QUALITY_ORDER_CACHE[quality_key] = {
                "order": tuple(values["job"]),
                "metadata": {
                    row["job_id"]: (
                        {
                            "information_completeness": int(
                                row["information_completeness"] or 0),
                            "company_quality_rank": int(
                                row["company_quality_rank"] or 1),
                            "enterprise_nature": row["canonical_enterprise_nature"],
                            "enterprise_nature_status": row["enterprise_nature_status"],
                        }
                    ) for row in quality_rows
                },
            }
            stale_keys = [key for key in _PUBLIC_OPPORTUNITY_QUALITY_ORDER_CACHE
                          if key[1] == bool(hybrid) and key != quality_key]
            for key in stale_keys:
                _PUBLIC_OPPORTUNITY_QUALITY_ORDER_CACHE.pop(key, None)
    return metrics


def resolve_public_reference(kind, value, hybrid=True):
    """Resolve only a server-minted public reference from the in-memory index."""
    reference = str(value or "").strip()
    if not public_references.is_public_reference(reference, kind):
        return None
    return public_references.resolve_known_reference(kind, reference)

_TRACKING_QUERY_KEYS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term",
    "gh_src", "source", "src", "ref", "referrer", "tracking",
}


def canonical_job_url(value=""):
    """Normalize a public job URL while preserving the actual posting identity."""
    try:
        parsed = urllib.parse.urlsplit(str(value or "").strip())
    except ValueError:
        return ""
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        return ""
    query = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    kept = sorted(
        ((key, val) for key, val in query
         if key.lower() not in _TRACKING_QUERY_KEYS
         and not key.lower().startswith("utm_")),
        key=lambda pair: (pair[0].casefold(), pair[0], pair[1]),
    )
    host = parsed.hostname.lower().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    path = re.sub(r"/+", "/", parsed.path or "/").rstrip("/") or "/"
    return urllib.parse.urlunsplit(("https", host, path, urllib.parse.urlencode(kept), ""))


def company_domain(value=""):
    """Return a registrable-enough host label for source identity and joins."""
    try:
        raw = str(value or "").strip()
        parsed = urllib.parse.urlsplit(raw if "://" in raw else "//" + raw)
        host = (parsed.hostname or "").lower().rstrip(".")
    except ValueError:
        host = ""
    if host.startswith("www."):
        host = host[4:]
    return host


def normalize_job_location(value=""):
    return re.sub(r"\s+", " ", str(value or "")).strip(" ,，、;；|")


def job_body_fingerprint(*values):
    body = "\n".join(re.sub(r"\s+", " ", str(value or "")).strip().lower()
                     for value in values if str(value or "").strip())
    return hashlib.sha256(body.encode("utf-8")).hexdigest() if body else ""

# 这里仅判断“一条招聘信息是否足够清晰”，不据此统计岗位数量。
_RECORD_GENERIC = ("具体参见官网", "具体参见官方", "详情见官网", "详见官网", "不限专业",
                   "招聘项目", "见官方公告", "等专业", "相关专业", "招聘方向", "项目方向")
_RECORD_COLLECTION = ("岗位合集", "下属各部门岗位", "多个岗位", "各类岗位", "职位合集", "多职位")
# 完整职位后缀与业务类别分开计数：“产品经理”和“销售管培生”
# 各只是一个职位，不能因同时命中“产品/经理”或“销售/管培生”而判成合集。
_ROLE_TITLES = re.compile(
    r"工程师|经理|管培生|培训生|研究员|分析师|设计师|顾问|专员|助理|"
    r"教师|老师|教员|教练|职员|人员|实习生|博士后|客服|会计|律师|研究岗|投研岗|岗位|"
    r"管理|事务|运维|协调员"
)
_ROLE_CATEGORIES = re.compile(
    r"销售|运营|策划|开发|研发|算法|产品|量化|投研|"
    r"管理岗|技术岗|业务岗|财务岗|审计岗|法务岗|采购岗|行政岗|市场岗"
)

def classify_record_kind(position, company=""):
    """返回 atomic / collection / unresolved；分类对象始终是招聘信息。"""
    text = (position or "").strip()
    compact = re.sub(r"\s+", " ", text)
    if not text or len(re.sub(r"\W", "", text)) < 2 or text.lower().startswith(("http://", "https://")):
        return "unresolved"
    if any(marker in text for marker in _RECORD_COLLECTION):
        return "collection"
    if any(marker in text for marker in _RECORD_GENERIC):
        return "unresolved"
    # 优先使用可追溯拆分器判断边界，避免“多个职位只命中一个后缀”被误当单岗。
    if len(opening_normalization.split_position_candidates(text, "collection")) >= 2:
        return "collection"
    title_hits = len(_ROLE_TITLES.findall(text))
    category_hits = len(_ROLE_CATEGORIES.findall(text))
    has_list_delimiter = bool(re.search(r"[;；\n、，,|｜]", text))
    space_tokens = [token for token in compact.split(" ") if token]
    if (len(text) > 80 or text.count("岗") >= 2 or (has_list_delimiter and title_hits >= 2)
            or title_hits >= 2 or text.count("类") >= 3
            or (len(space_tokens) >= 3 and category_hits >= 2)
            or (len(space_tokens) >= 4 and len(text) > 28)):
        return "collection"
    # “实习教师（语文 数学…）”是一个岗位的学科范围，不因括号内空格降级。
    if re.search(r"(?:教师|老师|教员)\s*[（(]", text) and title_hits == 1:
        head = re.split(r"[（(]", text, maxsplit=1)[0]
        tail = re.split(r"[）)]", text)[-1]
        if not re.search(r"[;；\n、，,|｜]", head) and not tail.strip(" ;；、，,"):
            return "atomic"
    if not has_list_delimiter and title_hits == 1 and category_hits <= 1 and len(text) <= 36:
        return "atomic"
    if not has_list_delimiter and title_hits == 0 and category_hits == 1 and len(text) <= 24:
        return "atomic"
    if ((has_list_delimiter and (title_hits + category_hits) >= 2)
            or title_hits >= 2 or category_hits >= 2 or len(text) > 36):
        return "collection"
    return "unresolved"

def conn():
    return db.get_connection(
        sqlite_path=DB_PATH,
        functions=(
            ("is_single_position", 1,
             lambda value: 1 if opening_normalization.is_single_position(value) else 0),
            ("is_explicit_multi_position_scope", 1,
             lambda value: 1 if opening_normalization.is_explicit_multi_position_scope(value) else 0),
            ("company_key", 1, company_key),
        ),
    )


def _governance_facts_available(connection=None):
    """Return whether the additive fact layer is installed on this database."""
    owned = connection is None
    connection = connection or conn()
    try:
        if db.database_backend(DB_PATH) == "postgresql":
            row = connection.execute(
                "SELECT to_regclass('public.governance_facts') AS relation"
            ).fetchone()
            return bool(row and row["relation"])
        return bool(connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='governance_facts'"
        ).fetchone())
    except Exception:
        return False
    finally:
        if owned:
            connection.close()


def get_governance_facts(subject_type, subject_id, fields=None):
    """Read the current field-level projection; missing tables fail closed."""
    subject_type = str(subject_type or "").strip().lower()
    subject_id = str(subject_id or "").strip()
    requested = tuple(dict.fromkeys(str(field).strip() for field in (fields or ()) if str(field).strip()))
    if not subject_type or not subject_id:
        return {}
    c = conn()
    try:
        if not _governance_facts_available(c):
            return {}
        sql = ("SELECT field_name,normalized_value,display_value,status,decision,"
               "source_type,source_ref,evidence_hash,evidence_json,rule_version,version,"
               "last_verified_at,updated_at FROM governance_facts WHERE subject_type=? AND subject_id=?")
        params = [subject_type, subject_id]
        if requested:
            sql += " AND field_name IN (" + ",".join("?" for _ in requested) + ")"
            params.extend(requested)
        rows = c.execute(sql + " ORDER BY field_name", params).fetchall()
        result = {}
        for row in rows:
            item = dict(row)
            try:
                item["evidence"] = json.loads(item.pop("evidence_json") or "{}")
            except (TypeError, ValueError):
                item["evidence"] = {}
            result[item["field_name"]] = item
        return result
    finally:
        c.close()


def list_governance_facts(subject_type="", field_name="", status="", page=1, page_size=50):
    """Bounded governance read for admin review and export preparation."""
    page = max(1, int(page or 1)); page_size = max(1, min(int(page_size or 50), 200))
    clauses, params = [], []
    for key, value in (("subject_type", subject_type), ("field_name", field_name), ("status", status)):
        if str(value or "").strip():
            clauses.append(key + "=?"); params.append(str(value).strip())
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    c = conn()
    try:
        if not _governance_facts_available(c):
            return {"items": [], "page": page, "pageSize": page_size, "total": 0,
                    "totalPages": 0, "layerAvailable": False}
        total = int(c.execute("SELECT COUNT(*) FROM governance_facts" + where, params).fetchone()[0] or 0)
        rows = c.execute("SELECT fact_id,subject_type,subject_id,field_name,normalized_value,"
                         "display_value,status,decision,source_type,source_ref,evidence_hash,"
                         "evidence_json,rule_version,version,last_verified_at,updated_at "
                         "FROM governance_facts" + where +
                         " ORDER BY field_name,subject_id LIMIT ? OFFSET ?",
                         params + [page_size, (page - 1) * page_size]).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            try:
                item["evidence"] = json.loads(item.pop("evidence_json") or "{}")
            except (TypeError, ValueError):
                item["evidence"] = {}
            items.append(item)
        return {"items": items, "page": page, "pageSize": page_size, "total": total,
                "totalPages": max(1, (total + page_size - 1) // page_size), "layerAvailable": True,
                "ruleVersion": governance_facts.RULE_VERSION}
    finally:
        c.close()


def upsert_governance_fact(subject_type, subject_id, field_name, value="", *, status=None,
                           source_type="unknown", source_ref="", evidence=None,
                           decision="", review_required=False, conflict=False,
                           verified_at=None):
    """Idempotently persist one field fact and append changed evidence.

    This is a service-level primitive; no public user endpoint calls it.
    """
    subject_type = str(subject_type or "").strip().lower()
    subject_id = str(subject_id or "").strip()
    field_name = str(field_name or "").strip()
    if subject_type not in ("company", "job") or field_name not in governance_facts.ALL_FIELDS:
        raise ValueError("invalid governance fact identity")
    if governance_facts.FIELD_SUBJECT[field_name] != subject_type:
        raise ValueError("field does not belong to subject type")
    normalized = governance_facts.normalize_field(field_name, value)
    evidence = evidence if isinstance(evidence, (dict, list)) else {"value": str(evidence or "")}
    ev_hash = governance_facts.evidence_hash(source_type, source_ref, evidence)
    c = conn()
    try:
        if not _governance_facts_available(c):
            raise RuntimeError("governance fact layer is not installed")
        now = verified_at or now_iso()
        existing = c.execute("SELECT fact_id,normalized_value,status,evidence_hash,version FROM governance_facts "
                             "WHERE subject_type=? AND subject_id=? AND field_name=?",
                             (subject_type, subject_id, field_name)).fetchone()
        decision = decision or governance_facts.reuse_decision(
            subject_exists=bool(existing), existing_status=(existing["status"] if existing else ""),
            existing_value=(existing["normalized_value"] if existing else ""),
            existing_evidence_hash=(existing["evidence_hash"] if existing else ""),
            candidate_value=normalized, candidate_evidence_hash=ev_hash,
            conflict=conflict)
        status = status or governance_facts.status_for(
            normalized, conflict=conflict, review_required=review_required)
        fact_id = existing["fact_id"] if existing else governance_facts.stable_fact_id(
            subject_type, subject_id, field_name)
        version = (int(existing["version"] or 0)
                   + (1 if existing["evidence_hash"] != ev_hash else 0)) if existing else 1
        c.execute("""INSERT INTO governance_facts(
            fact_id,subject_type,subject_id,field_name,normalized_value,display_value,status,
            decision,source_type,source_ref,evidence_hash,evidence_json,rule_version,version,
            last_verified_at,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(subject_type,subject_id,field_name) DO UPDATE SET
              normalized_value=excluded.normalized_value,display_value=excluded.display_value,
              status=excluded.status,decision=excluded.decision,source_type=excluded.source_type,
              source_ref=excluded.source_ref,evidence_hash=excluded.evidence_hash,
              evidence_json=excluded.evidence_json,rule_version=excluded.rule_version,
              version=excluded.version,last_verified_at=excluded.last_verified_at,updated_at=excluded.updated_at""",
            (fact_id, subject_type, subject_id, field_name, normalized, normalized, status, decision,
             str(source_type or "unknown"), str(source_ref or ""), ev_hash,
             json.dumps(evidence, ensure_ascii=False, sort_keys=True), governance_facts.RULE_VERSION,
             version, now, now, now))
        if not existing or existing["evidence_hash"] != ev_hash:
            c.execute("""INSERT INTO governance_fact_evidence(
                evidence_id,fact_id,evidence_hash,source_type,source_ref,evidence_json,
                material_change,captured_at)
                VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(fact_id,evidence_hash) DO NOTHING""",
                ("gfe_" + hashlib.sha256((fact_id + "\x1f" + ev_hash).encode()).hexdigest()[:24], fact_id, ev_hash, str(source_type or "unknown"),
                 str(source_ref or ""), json.dumps(evidence, ensure_ascii=False, sort_keys=True),
                 bool(existing and existing["evidence_hash"] != ev_hash), now))
        if status in (governance_facts.STATUS_PENDING, governance_facts.STATUS_CONFLICT,
                      governance_facts.STATUS_UNRESOLVED):
            review_reason = decision if decision in (governance_facts.NEW_UNRESOLVED_FIELD,
                governance_facts.MATERIAL_EVIDENCE_CHANGED, governance_facts.CONFLICT_DETECTED) else governance_facts.NEW_UNRESOLVED_FIELD
            review_id = "gr_" + hashlib.sha256(("\x1f".join((subject_type, subject_id, field_name, review_reason))).encode()).hexdigest()[:24]
            c.execute("""INSERT INTO governance_review_queue(
                review_id,subject_type,subject_id,field_name,reason,payload_json,status,created_at,updated_at)
                VALUES(?,?,?,?,?,?, 'OPEN',?,?) ON CONFLICT(subject_type,subject_id,field_name,reason,status)
                DO UPDATE SET payload_json=excluded.payload_json,updated_at=excluded.updated_at""",
                (review_id, subject_type, subject_id, field_name, review_reason,
                 json.dumps({"value": normalized, "sourceRef": source_ref}, ensure_ascii=False), now, now))
        c.commit()
        return {"factId": fact_id, "decision": decision, "status": status,
                "normalizedValue": normalized, "version": version, "evidenceHash": ev_hash}
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()


def _location_terms_index_available(connection):
    """Return whether the additive PostgreSQL location relation is installed."""
    if db.database_backend(DB_PATH) != "postgresql":
        return False
    try:
        row = connection.execute(
            "SELECT to_regclass('public.job_location_terms') AS relation"
        ).fetchone()
    except Exception:
        return False
    return bool(row and row["relation"])


POSITION_CLASSIFICATION_VERSION = "position-class-v1"

def init_db():
    """建表(若不存在) + 版本标记 + 数据目录与子目录确保存在。"""
    if db.database_backend(DB_PATH) == "sqlite":
        os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    for d in (config.BACKUP_DIR, config.UPLOAD_DIR, config.REPORTS_DIR, config.LOGS_DIR):
        os.makedirs(d, exist_ok=True)
    if db.database_backend(DB_PATH) == "postgresql":
        from db.migrations.runner import apply_migrations
        postgres_connection = conn()
        try:
            apply_migrations(postgres_connection)
            postgres_connection.execute(
                """INSERT INTO system_meta(key,value) VALUES('schema_version','19')
                   ON CONFLICT(key) DO UPDATE SET value=excluded.value""")
            postgres_connection.execute(
                """INSERT INTO system_meta(key,value) VALUES('deploy_kind',?)
                   ON CONFLICT(key) DO NOTHING""", (config.DEPLOY_KIND,))
            postgres_connection.execute(
                """INSERT INTO system_meta(key,value) VALUES('model_version',?)
                   ON CONFLICT(key) DO NOTHING""", (config.MODEL_VERSION,))
            postgres_connection.commit()
        except Exception:
            postgres_connection.rollback()
            raise
        finally:
            postgres_connection.close()
        refresh_company_public_summaries()
        return
    c = conn()
    # SQLite remains server-local and is written only through this process/API.
    # WAL allows ordinary-user readers to continue while BEGIN IMMEDIATE
    # serializes sync commits; busy_timeout supplies bounded retry semantics.
    try:
        c.execute("PRAGMA journal_mode=WAL")
    except sqlite3.OperationalError:
        pass
    # 兼容旧库：schema.sql 会在 company_source_registry 后立即创建
    # 来源质量索引，而旧生产库可能尚未有这些增量列。先补列，避免
    # executescript 因索引依赖缺列而整段回滚；所有操作均为 additive。
    try:
        existing = {
            row["name"] for row in c.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name='company_source_registry'"
            ).fetchall()
        }
        if existing:
            for col, ctype in (
                ("source_quality_score", "REAL NOT NULL DEFAULT 0"),
                ("field_completeness_score", "REAL NOT NULL DEFAULT 0"),
                ("stability_score", "REAL NOT NULL DEFAULT 0"),
                ("source_quality_factors", "TEXT NOT NULL DEFAULT '{}'"),
                ("source_quality_status", "TEXT NOT NULL DEFAULT 'WARNING'"),
            ):
                try:
                    c.execute(f"ALTER TABLE company_source_registry ADD COLUMN {col} {ctype}")
                except sqlite3.OperationalError:
                    pass
    except sqlite3.OperationalError:
        pass
    # schema.sql creates indexes that reference these additive columns.  Add
    # them before executescript when upgrading an existing database.
    try:
        existing = c.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' "
            "AND name='job_source_records'"
        ).fetchone()
        if existing:
            for col, ctype in (
                ("source_record_key", "TEXT"),
                ("content_hash", "TEXT"),
                ("source_updated_at", "TEXT"),
                ("last_uploaded_by", "TEXT"),
                ("revision_number", "INTEGER NOT NULL DEFAULT 1"),
            ):
                try:
                    c.execute(
                        f"ALTER TABLE job_source_records ADD COLUMN {col} {ctype}")
                except sqlite3.OperationalError:
                    pass
        queue_exists = c.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' "
            "AND name='data_enrichment_queue'"
        ).fetchone()
        if queue_exists:
            for col, ctype in (
                ("source_id", "TEXT"),
                ("claimed_by", "TEXT"),
                ("claimed_at", "TEXT"),
                ("lease_expires_at", "TEXT"),
                ("completed_at", "TEXT"),
            ):
                try:
                    c.execute(
                        f"ALTER TABLE data_enrichment_queue ADD COLUMN {col} {ctype}")
                except sqlite3.OperationalError:
                    pass
    except sqlite3.OperationalError:
        pass
    c.executescript(open(config.schema_path()).read())
    # 增量迁移: 已有库补列
    try:
        c.execute("ALTER TABLE users ADD COLUMN membership_tier TEXT NOT NULL DEFAULT 'free'")
    except Exception:
        pass
    try:
        c.execute("ALTER TABLE users ADD COLUMN membership_expires_at TEXT")
    except Exception:
        pass
    for col, ctype in (("quiet_start", "TEXT NOT NULL DEFAULT '22:00'"),
                       ("quiet_end", "TEXT NOT NULL DEFAULT '08:00'"),
                       ("daily_recommendations_enabled", "INTEGER NOT NULL DEFAULT 1")):
        try:
            c.execute(f"ALTER TABLE notification_preferences ADD COLUMN {col} {ctype}")
        except Exception:
            pass
    try:
        c.execute("""ALTER TABLE user_recommendation_preferences
                     ADD COLUMN pending_json TEXT NOT NULL DEFAULT '{}'""")
    except Exception:
        pass
    for col, ctype in (
        ("communication_preference", "TEXT"),
        ("work_style_preference", "TEXT"),
        ("value_priorities", "TEXT"),
        ("risk_appetite", "TEXT"),
        ("graduation_status", "TEXT NOT NULL DEFAULT 'UNKNOWN'"),
        ("actual_graduation_date", "TEXT"),
        ("expected_graduation_date", "TEXT"),
        ("graduation_date_source", "TEXT"),
        ("graduation_date_confidence", "REAL NOT NULL DEFAULT 0"),
        ("graduation_cohort_year", "INTEGER"),
        ("months_since_graduation", "INTEGER"),
        ("work_experience_months", "INTEGER"),
        ("current_employment_status", "TEXT"),
        ("accepts_internship", "INTEGER"),
        ("accepts_public_sector", "INTEGER"),
        ("accepts_enterprise_roles", "INTEGER"),
        ("accepts_fixed_term_programs", "INTEGER"),
    ):
        try:
            c.execute(f"ALTER TABLE user_profiles ADD COLUMN {col} {ctype}")
        except Exception:
            pass
    c.execute("""CREATE TABLE IF NOT EXISTS profile_analysis_jobs (
      user_id TEXT PRIMARY KEY,
      profile_version INTEGER NOT NULL,
      profile_hash TEXT NOT NULL DEFAULT '',
      status TEXT NOT NULL,
      steps_json TEXT NOT NULL DEFAULT '[]',
      error_code TEXT,
      queued_at TEXT NOT NULL,
      started_at TEXT,
      completed_at TEXT,
      updated_at TEXT NOT NULL,
      FOREIGN KEY(user_id) REFERENCES users(user_id)
    )""")
    c.execute("""CREATE INDEX IF NOT EXISTS idx_profile_analysis_status
                 ON profile_analysis_jobs(status,updated_at,user_id)""")
    try:
        c.execute("ALTER TABLE profile_analysis_jobs ADD COLUMN profile_hash TEXT NOT NULL DEFAULT ''")
    except Exception:
        pass
    c.execute("""CREATE TABLE IF NOT EXISTS company_public_summaries (
      company_key TEXT PRIMARY KEY,
      summary_text TEXT NOT NULL,
      summary_source TEXT NOT NULL,
      source_url TEXT,
      source_record TEXT,
      generated_at TEXT NOT NULL,
      confidence REAL NOT NULL DEFAULT 0,
      generated_by_ai INTEGER NOT NULL DEFAULT 0,
      verification_status TEXT NOT NULL DEFAULT 'SOURCE_BACKED',
      last_verified_at TEXT,
      FOREIGN KEY(company_key) REFERENCES employer_entities(employer_id)
    )""")
    c.execute("""CREATE INDEX IF NOT EXISTS idx_company_public_summaries_source
                 ON company_public_summaries(summary_source,generated_at DESC,company_key)""")
    c.execute("""CREATE TABLE IF NOT EXISTS company_public_profile_evidence (
      profile_id TEXT PRIMARY KEY,
      company_key TEXT NOT NULL,
      summary_text TEXT NOT NULL,
      source_type TEXT NOT NULL,
      source_url TEXT NOT NULL,
      source_record TEXT NOT NULL DEFAULT '{}',
      fetched_at TEXT NOT NULL,
      confidence REAL NOT NULL DEFAULT 0,
      verification_status TEXT NOT NULL DEFAULT 'PENDING',
      published_at TEXT,
      published_by TEXT,
      content_hash TEXT NOT NULL,
      created_at TEXT NOT NULL,
      UNIQUE(company_key,source_url,content_hash),
      FOREIGN KEY(company_key) REFERENCES employer_entities(employer_id)
    )""")
    c.execute("""CREATE INDEX IF NOT EXISTS idx_company_profile_evidence_company
                 ON company_public_profile_evidence(company_key,fetched_at DESC)""")
    for col, ctype in (("deadline_raw", "TEXT"), ("deadline_evidence", "TEXT"),
                       ("recruit_status", "TEXT"), ("job_collection", "INTEGER DEFAULT 0"),
                       ("record_kind", "TEXT DEFAULT 'unresolved'"),
                       ("apply_instruction", "TEXT"), ("company_nature", "TEXT"),
                       ("company_nature_basis", "TEXT"), ("industry_basis", "TEXT"),
                       ("source_job_id", "TEXT"), ("requisition_id", "TEXT"),
                       ("canonical_url", "TEXT"), ("company_domain", "TEXT"),
                       ("normalized_position", "TEXT"), ("normalized_location", "TEXT"),
                       ("body_fingerprint", "TEXT"), ("discovery_sources", "TEXT"),
                       ("verification_sources", "TEXT"),
                       ("position_is_single", "INTEGER"),
                       ("position_is_multi_scope", "INTEGER"),
                       ("position_classification_version", "TEXT"),
                       ("position_classified_at", "TEXT"),
                       ("enterprise_nature", "TEXT NOT NULL DEFAULT 'UNKNOWN'"),
                       ("enterprise_nature_evidence_type", "TEXT"),
                       ("enterprise_nature_evidence_url", "TEXT"),
                       ("enterprise_nature_evidence_detail", "TEXT"),
                       ("enterprise_nature_evidence_captured_at", "TEXT"),
                       ("enterprise_nature_evidence_confidence", "REAL NOT NULL DEFAULT 0"),
                       ("enterprise_nature_rule_version", "TEXT NOT NULL DEFAULT 'enterprise-nature-v1'")):
        try:
            c.execute(f"ALTER TABLE jobs ADD COLUMN {col} {ctype}")
        except Exception:
            pass
    for col, ctype in (
        ("user_display_status", "TEXT NOT NULL DEFAULT 'STATUS_UNKNOWN'"),
        ("user_display_status_version", "TEXT NOT NULL DEFAULT 'job-display-v1'"),
        ("user_display_status_updated_at", "TEXT"),
    ):
        try:
            c.execute(f"ALTER TABLE jobs ADD COLUMN {col} {ctype}")
        except Exception:
            pass
    try:
        rows = c.execute("""SELECT job_id,position FROM jobs
            WHERE position_is_single IS NULL OR position_is_multi_scope IS NULL
               OR COALESCE(position_classification_version,'')<>?""",
                         (POSITION_CLASSIFICATION_VERSION,)).fetchall()
        classified_at = now_iso()
        c.executemany("""UPDATE jobs SET position_is_single=?,position_is_multi_scope=?,
            position_classification_version=?,position_classified_at=? WHERE job_id=?""", [
            (1 if opening_normalization.is_single_position(row["position"]) else 0,
             1 if opening_normalization.is_explicit_multi_position_scope(row["position"]) else 0,
             POSITION_CLASSIFICATION_VERSION, classified_at, row["job_id"])
            for row in rows
        ])
    except Exception:
        pass
    # Company public-quality state is additive and deliberately not part of
    # schema.sql because PostgreSQL migration 0001 checksums that file.
    for col, ctype in (
        ("public_quality_status", "TEXT NOT NULL DEFAULT 'NAME_AND_LOCATION_PENDING'"),
        ("public_quality_reasons", "TEXT NOT NULL DEFAULT '[\"NAME_UNSUPPORTED\",\"LOCATION_UNVERIFIED\"]'"),
        ("public_quality_rule_version", "TEXT NOT NULL DEFAULT 'unassessed'"),
        ("public_quality_evidence", "TEXT NOT NULL DEFAULT '{}'"),
        ("public_quality_updated_at", "TEXT"),
        ("public_tier", "TEXT NOT NULL DEFAULT 'Q'"),
        ("public_tier_reasons", "TEXT NOT NULL DEFAULT '[]'"),
        ("public_tier_evidence", "TEXT NOT NULL DEFAULT '{}'"),
        ("public_tier_rule_version", "TEXT NOT NULL DEFAULT 'unassessed'"),
        ("public_tier_updated_at", "TEXT"),
        ("profile_completeness_score", "REAL NOT NULL DEFAULT 0"),
        ("source_reliability_score", "REAL NOT NULL DEFAULT 0"),
    ):
        try:
            c.execute(f"ALTER TABLE employer_entities ADD COLUMN {col} {ctype}")
        except Exception:
            pass
    # SQLite fixtures use the same v0026 read contract as PostgreSQL. These
    # objects are additive compatibility schema only; formal PostgreSQL remains
    # governed by the immutable v0026 migration and its ledger checksum.
    for col, ctype in (
        ("enterprise_nature", "TEXT"),
        ("enterprise_nature_status", "TEXT NOT NULL DEFAULT 'PENDING_REVIEW'"),
        ("enterprise_nature_source_type", "TEXT"),
        ("enterprise_nature_evidence_id", "TEXT"),
        ("enterprise_nature_review_batch_id", "TEXT"),
        ("enterprise_nature_conflict_reason", "TEXT"),
    ):
        try:
            c.execute(f"ALTER TABLE employer_entities ADD COLUMN {col} {ctype}")
        except Exception:
            pass
    c.execute("""CREATE TABLE IF NOT EXISTS recruiting_organizations (
      recruiting_organization_id TEXT PRIMARY KEY,
      canonical_employer_id TEXT NOT NULL,
      full_name TEXT NOT NULL,
      organization_type TEXT NOT NULL DEFAULT 'OTHER',
      job_display_name TEXT NOT NULL,
      manual_confirmation_status TEXT NOT NULL DEFAULT 'PENDING_REVIEW',
      raw_source_name TEXT NOT NULL,
      source_evidence_id TEXT,
      review_id TEXT,
      review_batch_id TEXT NOT NULL,
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL,
      UNIQUE(canonical_employer_id,full_name),
      FOREIGN KEY(canonical_employer_id) REFERENCES employer_entities(employer_id)
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS job_subject_assignments (
      assignment_id TEXT PRIMARY KEY,
      canonical_employer_id TEXT NOT NULL,
      recruiting_organization_id TEXT,
      job_display_subject TEXT NOT NULL,
      raw_source_name TEXT NOT NULL,
      raw_record_id TEXT,
      source_record_id TEXT,
      fusion_canonical_job_id TEXT,
      canonical_job_id TEXT NOT NULL,
      root_job_id TEXT NOT NULL,
      review_id TEXT NOT NULL,
      review_batch_id TEXT NOT NULL,
      assignment_status TEXT NOT NULL DEFAULT 'CONFIRMED',
      idempotency_key TEXT NOT NULL UNIQUE,
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL,
      FOREIGN KEY(canonical_employer_id) REFERENCES employer_entities(employer_id),
      FOREIGN KEY(recruiting_organization_id)
        REFERENCES recruiting_organizations(recruiting_organization_id)
    )""")
    c.execute("""CREATE INDEX IF NOT EXISTS idx_sqlite_subject_assignment_root
                 ON job_subject_assignments(root_job_id,canonical_job_id,assignment_status)""")
    for col, ctype in (
        ("company_location", "TEXT"),
        ("company_location_type", "TEXT"),
        ("company_location_source", "TEXT"),
        ("company_location_verified_at", "TEXT"),
        ("recruitment_regions", "TEXT NOT NULL DEFAULT '[]'"),
    ):
        try:
            c.execute(f"ALTER TABLE employer_entities ADD COLUMN {col} {ctype}")
        except Exception:
            pass
    try:
        c.execute("""CREATE INDEX IF NOT EXISTS idx_employer_public_quality
                     ON employer_entities(public_quality_status,
                         public_quality_rule_version,canonical_name,employer_id)""")
        c.execute("""CREATE TABLE IF NOT EXISTS employer_public_quality_audit (
          audit_id TEXT PRIMARY KEY,
          employer_id TEXT NOT NULL,
          action TEXT NOT NULL,
          before_json TEXT NOT NULL,
          after_json TEXT NOT NULL,
          reason_codes TEXT NOT NULL DEFAULT '[]',
          rule_version TEXT NOT NULL,
          actor TEXT NOT NULL,
          created_at TEXT NOT NULL,
          FOREIGN KEY(employer_id) REFERENCES employer_entities(employer_id)
        )""")
        c.execute("""CREATE INDEX IF NOT EXISTS idx_employer_public_quality_audit_entity
                     ON employer_public_quality_audit(employer_id,created_at DESC)""")
        c.execute("""CREATE INDEX IF NOT EXISTS idx_employer_public_tier
                     ON employer_entities(public_tier,source_reliability_score DESC,
                         profile_completeness_score DESC,canonical_name,employer_id)""")
        c.execute("""CREATE TABLE IF NOT EXISTS company_public_tier_audit (
          audit_id TEXT PRIMARY KEY,
          employer_id TEXT NOT NULL,
          action TEXT NOT NULL,
          before_json TEXT NOT NULL,
          after_json TEXT NOT NULL,
          reason_codes TEXT NOT NULL DEFAULT '[]',
          rule_version TEXT NOT NULL,
          actor TEXT NOT NULL,
          created_at TEXT NOT NULL,
          FOREIGN KEY(employer_id) REFERENCES employer_entities(employer_id)
        )""")
        c.execute("""CREATE INDEX IF NOT EXISTS idx_company_public_tier_audit_entity
                     ON company_public_tier_audit(employer_id,created_at DESC,audit_id)""")
        c.execute("""CREATE TABLE IF NOT EXISTS company_field_evidence (
          evidence_id TEXT PRIMARY KEY,
          company_key TEXT NOT NULL,
          field_name TEXT NOT NULL,
          field_value TEXT NOT NULL,
          source_type TEXT NOT NULL,
          source_ref TEXT NOT NULL,
          confidence REAL NOT NULL,
          verification_status TEXT NOT NULL,
          verified_at TEXT NOT NULL,
          rule_version TEXT NOT NULL,
          created_at TEXT NOT NULL,
          UNIQUE(company_key,field_name,rule_version),
          FOREIGN KEY(company_key) REFERENCES employer_entities(employer_id)
        )""")
        c.execute("""CREATE INDEX IF NOT EXISTS idx_company_field_evidence_lookup
                     ON company_field_evidence(company_key,field_name,verified_at DESC)""")
        # SQLite compatibility for PostgreSQL migration 0030.  The formal
        # PostgreSQL schema remains the deployment authority; local SQLite
        # fixtures need the same additive contract for deterministic tests.
        c.execute("""CREATE TABLE IF NOT EXISTS governance_facts (
          fact_id TEXT PRIMARY KEY, subject_type TEXT NOT NULL, subject_id TEXT NOT NULL,
          field_name TEXT NOT NULL, normalized_value TEXT NOT NULL DEFAULT '',
          display_value TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'PENDING_REVIEW',
          decision TEXT NOT NULL DEFAULT 'NEW_UNRESOLVED_FIELD', source_type TEXT NOT NULL DEFAULT 'unknown',
          source_ref TEXT NOT NULL DEFAULT '', evidence_hash TEXT NOT NULL DEFAULT '',
          evidence_json TEXT NOT NULL DEFAULT '{}', rule_version TEXT NOT NULL DEFAULT 'governance-fact-v1',
          version INTEGER NOT NULL DEFAULT 1, last_verified_at TEXT, created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL, UNIQUE(subject_type,subject_id,field_name)
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS governance_fact_evidence (
          evidence_id TEXT PRIMARY KEY, fact_id TEXT NOT NULL, evidence_hash TEXT NOT NULL,
          source_type TEXT NOT NULL, source_ref TEXT NOT NULL DEFAULT '', evidence_json TEXT NOT NULL DEFAULT '{}',
          material_change INTEGER NOT NULL DEFAULT 0, captured_at TEXT NOT NULL,
          UNIQUE(fact_id,evidence_hash), FOREIGN KEY(fact_id) REFERENCES governance_facts(fact_id)
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS governance_review_queue (
          review_id TEXT PRIMARY KEY, subject_type TEXT NOT NULL, subject_id TEXT NOT NULL,
          field_name TEXT NOT NULL, reason TEXT NOT NULL, payload_json TEXT NOT NULL DEFAULT '{}',
          status TEXT NOT NULL DEFAULT 'OPEN', created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
          UNIQUE(subject_type,subject_id,field_name,reason,status)
        )""")
        c.execute("CREATE INDEX IF NOT EXISTS idx_governance_facts_subject ON governance_facts(subject_type,subject_id,field_name)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_governance_facts_field_status ON governance_facts(field_name,status,updated_at,subject_id)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_governance_review_queue ON governance_review_queue(status,field_name,updated_at,subject_id)")
        c.execute("""CREATE TABLE IF NOT EXISTS company_brand_priorities (
          company_key TEXT PRIMARY KEY,
          priority INTEGER NOT NULL DEFAULT 0,
          rationale TEXT NOT NULL,
          source TEXT NOT NULL,
          verified_by TEXT NOT NULL,
          verified_at TEXT NOT NULL,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          FOREIGN KEY(company_key) REFERENCES employer_entities(employer_id)
        )""")
        c.execute("""CREATE INDEX IF NOT EXISTS idx_company_brand_priority
                     ON company_brand_priorities(priority DESC,company_key)""")
    except Exception:
        pass
    for statement in (
        "CREATE INDEX IF NOT EXISTS idx_jobs_canonical_url ON jobs(canonical_url)",
        "CREATE INDEX IF NOT EXISTS idx_jobs_requisition ON jobs(company_domain,requisition_id)",
        "CREATE INDEX IF NOT EXISTS idx_jobs_source_job ON jobs(company_domain,source_job_id)",
    ):
        try:
            c.execute(statement)
        except Exception:
            pass
    # job_source_records 表(验收 #一.3: 来源级原始字段)由 schema.sql CREATE IF NOT EXISTS 建立;
    # 此处确保旧库也有(若 schema.sql 未含则补建)。
    try:
        c.execute("""CREATE TABLE IF NOT EXISTS job_source_records (
  source_id     TEXT NOT NULL, job_id TEXT NOT NULL,
  company TEXT, position TEXT, location TEXT, industry TEXT, company_nature TEXT, batch TEXT,
  jiebie_years TEXT, requirements TEXT, apply_url TEXT, apply_instruction TEXT, notice_url TEXT,
  deadline_at TEXT, deadline_raw TEXT, recruit_status TEXT,
  first_seen_at TEXT, last_seen_at TEXT, raw_json TEXT,
  PRIMARY KEY (source_id, job_id))""")
    except Exception:
        pass
    try:
        c.execute("ALTER TABLE job_source_records ADD COLUMN apply_instruction TEXT")
    except Exception:
        pass
    try:
        c.execute("ALTER TABLE job_source_records ADD COLUMN company_nature TEXT")
    except Exception:
        pass
    for col, ctype in (
        ("import_batch_id", "TEXT"),
        ("source_filename", "TEXT"),
        ("source_row_number", "INTEGER"),
        ("imported_at", "TEXT"),
        ("provenance_quality", "TEXT NOT NULL DEFAULT 'captured'"),
        ("source_record_key", "TEXT"),
        ("content_hash", "TEXT"),
        ("source_updated_at", "TEXT"),
        ("last_uploaded_by", "TEXT"),
        ("revision_number", "INTEGER NOT NULL DEFAULT 1"),
    ):
        try:
            c.execute(f"ALTER TABLE job_source_records ADD COLUMN {col} {ctype}")
        except Exception:
            pass
    try:
        c.execute("""CREATE INDEX IF NOT EXISTS idx_job_source_records_batch
                     ON job_source_records(source_id,import_batch_id,source_row_number)""")
    except Exception:
        pass
    try:
        c.execute("""CREATE UNIQUE INDEX IF NOT EXISTS idx_job_source_record_stable_key
                     ON job_source_records(source_id,source_record_key)""")
    except Exception:
        pass
    for col, ctype in (
        ("source_id", "TEXT"),
        ("claimed_by", "TEXT"),
        ("claimed_at", "TEXT"),
        ("lease_expires_at", "TEXT"),
        ("completed_at", "TEXT"),
    ):
        try:
            c.execute(f"ALTER TABLE data_enrichment_queue ADD COLUMN {col} {ctype}")
        except Exception:
            pass
    for col, ctype in (
        ("source_file_hash", "TEXT"),
        ("sheet_name", "TEXT"),
        ("failure_count", "INTEGER NOT NULL DEFAULT 0"),
        ("importer_version", "TEXT"),
        ("raw_file_reference", "TEXT"),
    ):
        try:
            c.execute(f"ALTER TABLE source_import_batches ADD COLUMN {col} {ctype}")
        except Exception:
            pass
    for col, ctype in (
        ("raw_requirement_text", "TEXT"),
        ("raw_eligibility_text", "TEXT"),
        ("raw_announcement_text", "TEXT"),
    ):
        try:
            c.execute(f"ALTER TABLE job_graduate_eligibility ADD COLUMN {col} {ctype}")
        except Exception:
            pass
    for col, ctype in (
        ("eligibility_status", "TEXT NOT NULL DEFAULT 'UNKNOWN'"),
        ("fresh_graduate_status", "TEXT NOT NULL DEFAULT 'UNKNOWN'"),
        ("previous_graduate_status", "TEXT NOT NULL DEFAULT 'UNKNOWN'"),
        ("current_student_status", "TEXT NOT NULL DEFAULT 'UNKNOWN'"),
        ("eligibility_rule_version", "TEXT NOT NULL DEFAULT 'graduate-eligibility-v2'"),
    ):
        try:
            c.execute(f"ALTER TABLE job_graduate_eligibility ADD COLUMN {col} {ctype}")
        except Exception:
            pass
    for col, ctype in (
        ("actual_graduation_date", "TEXT"),
        ("expected_graduation_date", "TEXT"),
        ("graduation_status", "TEXT NOT NULL DEFAULT 'UNKNOWN'"),
        ("graduation_date_source", "TEXT"),
        ("graduation_date_confidence", "REAL NOT NULL DEFAULT 0"),
        ("graduation_cohort_year", "INTEGER"),
        ("months_since_graduation", "INTEGER"),
        ("accepted_graduation_date_from", "TEXT"),
        ("accepted_graduation_date_to", "TEXT"),
        ("recruitment_cohort_labels", "TEXT NOT NULL DEFAULT '[]'"),
        ("min_experience_months", "INTEGER"),
        ("max_experience_months", "INTEGER"),
        ("accepts_current_students", "INTEGER"),
        ("accepts_fresh_graduates", "INTEGER"),
        ("accepts_past_graduates", "INTEGER"),
        ("eligibility_evidence", "TEXT NOT NULL DEFAULT '{}'"),
        ("eligibility_result", "TEXT NOT NULL DEFAULT 'UNKNOWN'"),
        ("eligibility_reason", "TEXT NOT NULL DEFAULT ''"),
    ):
        try:
            c.execute(f"ALTER TABLE job_graduate_eligibility ADD COLUMN {col} {ctype}")
        except Exception:
            pass
    for statement in (
        "CREATE INDEX IF NOT EXISTS idx_employer_public_location ON employer_entities(public_quality_status,company_location_type,employer_id)",
        "CREATE INDEX IF NOT EXISTS idx_jobs_user_display_status ON jobs(user_display_status,user_display_status_version,job_id)",
        "CREATE INDEX IF NOT EXISTS idx_job_graduate_v2_status ON job_graduate_eligibility(eligibility_status,eligibility_rule_version,job_id)",
        "CREATE INDEX IF NOT EXISTS idx_job_graduate_v2_dates ON job_graduate_eligibility(graduation_status,graduation_cohort_year,job_id)",
        "CREATE INDEX IF NOT EXISTS idx_job_graduate_v2_acceptance ON job_graduate_eligibility(accepts_fresh_graduates,accepts_past_graduates,accepts_current_students,job_id)",
    ):
        try:
            c.execute(statement)
        except Exception:
            pass
    # 旧数据只在行业文本明确写出企业性质时才回填，不通过公司名猜测。
    try:
        rows = c.execute("SELECT job_id,industry,company_nature FROM jobs WHERE TRIM(COALESCE(company_nature,''))='' ").fetchall()
        for row in rows:
            nature = extract_company_nature(row["industry"] or "")
            if nature:
                c.execute("UPDATE jobs SET company_nature=? WHERE job_id=?", (nature, row["job_id"]))
    except Exception:
        pass
    # 同一公司的来源记录只在“公司名完全一致 + 所有已知性质无冲突”时传播。
    # 这不是从公司名猜性质，而是同一主体的来源证据归并。
    try:
        c.execute("""UPDATE jobs SET industry_basis='source_explicit'
                     WHERE TRIM(COALESCE(industry,''))<>'' AND TRIM(COALESCE(industry_basis,''))=''""")
        c.execute("""UPDATE jobs SET company_nature_basis='source_explicit'
                     WHERE TRIM(COALESCE(company_nature,''))<>'' AND TRIM(COALESCE(company_nature_basis,''))=''""")
        consensus = c.execute("""SELECT TRIM(company) AS company,MIN(TRIM(company_nature)) AS nature
            FROM jobs WHERE TRIM(COALESCE(company,''))<>'' AND TRIM(COALESCE(company_nature,''))<>''
            GROUP BY TRIM(company) HAVING COUNT(DISTINCT TRIM(company_nature))=1""").fetchall()
        for evidence in consensus:
            c.execute("""UPDATE jobs SET company_nature=?,company_nature_basis='same_company_source_consensus'
                         WHERE TRIM(company)=? AND TRIM(COALESCE(company_nature,''))=''""",
                      (evidence["nature"], evidence["company"]))
    except Exception:
        pass
    try:
        c.execute("ALTER TABLE job_openings ADD COLUMN duplicate_key TEXT")
    except Exception:
        pass
    try:
        c.execute("ALTER TABLE job_translations ADD COLUMN location_zh TEXT")
    except Exception:
        pass
    try:
        c.execute("""ALTER TABLE source_authorization_sessions
                     ADD COLUMN interaction_mode TEXT NOT NULL DEFAULT 'qr'""")
    except Exception:
        pass
    try:
        c.execute("ALTER TABLE resumes ADD COLUMN selected_template_id TEXT NOT NULL DEFAULT 'classic'")
    except Exception:
        pass
    for col, ctype in (("source_resume_id", "TEXT"), ("target_job_id", "TEXT"),
                       ("target_company", "TEXT"), ("target_position", "TEXT"),
                       ("variant_kind", "TEXT NOT NULL DEFAULT 'base'")):
        try:
            c.execute(f"ALTER TABLE resumes ADD COLUMN {col} {ctype}")
        except Exception:
            pass
    for col, ctype in (
        ("processing_status", "TEXT NOT NULL DEFAULT 'ready'"),
        ("next_poll_at", "TEXT"),
        ("retry_after_at", "TEXT"),
        ("last_run_duration_ms", "INTEGER NOT NULL DEFAULT 0"),
        ("last_error_code", "TEXT"),
    ):
        try:
            c.execute(f"ALTER TABLE company_source_registry ADD COLUMN {col} {ctype}")
        except Exception:
            pass
    for col, ctype in (
        ("trigger_kind", "TEXT NOT NULL DEFAULT 'scheduler'"),
        ("adapter_type", "TEXT"),
        ("duration_ms", "INTEGER NOT NULL DEFAULT 0"),
        ("attempt_number", "INTEGER NOT NULL DEFAULT 1"),
    ):
        try:
            c.execute(f"ALTER TABLE company_source_sync_runs ADD COLUMN {col} {ctype}")
        except Exception:
            pass
    # 旧库首次升级时回填保守的跨父记录重复提示键；只做审核提示，不自动合并。
    try:
        opening_rows = c.execute("SELECT opening_id,company,normalized_position,location FROM job_openings").fetchall()
        for opening_row in opening_rows:
            c.execute("UPDATE job_openings SET duplicate_key=? WHERE opening_id=?", (
                opening_duplicate_key(opening_row["company"], opening_row["normalized_position"], opening_row["location"]),
                opening_row["opening_id"],
            ))
        c.execute("CREATE INDEX IF NOT EXISTS idx_openings_duplicate_key ON job_openings(duplicate_key)")
    except Exception:
        pass
    c.execute("""INSERT INTO system_meta(key,value) VALUES('schema_version','19')
                 ON CONFLICT(key) DO UPDATE SET value=excluded.value""")
    c.execute("""INSERT INTO system_meta(key,value) VALUES('deploy_kind',?)
                 ON CONFLICT(key) DO NOTHING""", (config.DEPLOY_KIND,))
    c.execute("""INSERT INTO system_meta(key,value) VALUES('model_version',?)
                 ON CONFLICT(key) DO NOTHING""", (config.MODEL_VERSION,))
    c.commit(); c.close()
    refresh_company_public_summaries()


def migrate_db():
    """Apply schema migrations only; never import or refresh business data."""
    if db.database_backend(DB_PATH) == "sqlite":
        # SQLite compatibility fixtures still use the historical schema builder.
        # Formal PostgreSQL runtime uses the branch below, which is migration-only.
        init_db()
        return {"backend": "sqlite", "applied": []}
    from db.migrations.runner import apply_migrations, migration_status
    connection = conn()
    try:
        applied = apply_migrations(connection)
        status = migration_status(connection)
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
    return {"backend": "postgresql", "applied": applied,
            "pending": [item["version"] for item in status if item["state"] != "APPLIED"]}

def set_meta(key, value):
    c = conn()
    c.execute("""INSERT INTO system_meta(key,value) VALUES(?,?)
                 ON CONFLICT(key) DO UPDATE SET value=excluded.value""",
              (key, str(value)))
    c.commit(); c.close()

def get_meta(key, default=None):
    c = conn()
    r = c.execute("SELECT value FROM system_meta WHERE key=?", (key,)).fetchone()
    c.close()
    return r["value"] if r else default


def get_catalog_data_generation():
    return str(get_meta("catalog_data_generation", "0") or "0")


def _connection_catalog_data_generation(connection):
    row = connection.execute(
        "SELECT value FROM system_meta WHERE key='catalog_data_generation'"
    ).fetchone()
    return str(row["value"] if row else "0")


def bump_catalog_data_generation(connection=None):
    """Invalidate catalog aggregates in the same transaction as a data write.

    Keep the last generated value in-process.  A list request may present that
    value as explicitly stale while a dedicated aggregate request recomputes
    it.  Clearing it here would turn the first post-write page request into a
    full catalog scan, which is exactly the pagination stall this cache avoids.
    """
    own = connection is None
    c = connection or conn()
    c.execute("""INSERT INTO system_meta(key,value)
        VALUES('catalog_data_generation','1')
        ON CONFLICT(key) DO UPDATE SET
          value=CAST(CAST(system_meta.value AS INTEGER)+1 AS TEXT)""")
    if own:
        c.commit()
        c.close()
def _cached_catalog_aggregate(kind, hybrid, producer, allow_stale=False,
                              recompute=True):
    """Return a catalog-wide aggregate with generation-aware freshness.

    ``allow_stale`` is deliberately for page payloads only.  It never claims a
    stale value is current and it never causes a request to rebuild the full
    Hybrid CTE.  The standalone aggregate endpoints use the default behavior
    and recalculate after a data-generation change or TTL expiry.
    """
    generation = get_catalog_data_generation()
    key = (str(kind), bool(hybrid))
    now = time.monotonic()
    with _CATALOG_AGGREGATE_CACHE_LOCK:
        cached = _CATALOG_AGGREGATE_CACHE.get(key)
        if (cached and cached["generation"] == generation
                and now - cached["created_monotonic"]
                <= CATALOG_AGGREGATE_CACHE_TTL_SECONDS):
            return dict(cached["value"]), {
                "cached": True,
                "stale": False,
                "generation": generation,
                "generatedAt": cached["generated_at"],
                "ttlSeconds": CATALOG_AGGREGATE_CACHE_TTL_SECONDS,
            }
        if cached and allow_stale:
            return dict(cached["value"]), {
                "cached": True,
                "stale": True,
                "generation": generation,
                "generatedAt": cached["generated_at"],
                "sourceGeneration": cached["generation"],
                "ttlSeconds": CATALOG_AGGREGATE_CACHE_TTL_SECONDS,
            }
    if not recompute:
        return None, {
            "cached": False,
            "stale": False,
            "available": False,
            "generation": generation,
            "ttlSeconds": CATALOG_AGGREGATE_CACHE_TTL_SECONDS,
        }
    value = producer(hybrid=hybrid)
    generated_at = now_iso()
    with _CATALOG_AGGREGATE_CACHE_LOCK:
        _CATALOG_AGGREGATE_CACHE[key] = {
            "generation": generation,
            "created_monotonic": time.monotonic(),
            "generated_at": generated_at,
            "value": dict(value),
        }
    return dict(value), {
        "cached": False,
        "stale": False,
        "generation": generation,
        "generatedAt": generated_at,
        "ttlSeconds": CATALOG_AGGREGATE_CACHE_TTL_SECONDS,
    }


def _cached_public_filter_facets(kind, hybrid, producer):
    """Cache public facet aggregates briefly without persisting a snapshot."""
    generation = get_catalog_data_generation()
    key = (str(kind), bool(hybrid), str(generation))
    now = time.monotonic()
    with _FILTER_FACET_CACHE_LOCK:
        cached = _FILTER_FACET_CACHE.get(key)
        if cached and now - cached["created_monotonic"] <= _FILTER_FACET_CACHE_TTL_SECONDS:
            return copy.deepcopy(cached["value"])

    value = producer(hybrid=hybrid)
    with _FILTER_FACET_CACHE_LOCK:
        # A generation-specific key prevents stale facets after any catalog write.
        _FILTER_FACET_CACHE[key] = {
            "created_monotonic": time.monotonic(),
            "value": copy.deepcopy(value),
        }
        stale_keys = [cache_key for cache_key in _FILTER_FACET_CACHE
                      if cache_key[:2] == key[:2] and cache_key != key]
        for stale_key in stale_keys:
            _FILTER_FACET_CACHE.pop(stale_key, None)
    return copy.deepcopy(value)

# ============ 截止日期重算(每日 / 导入时) ============
# 滚动招聘证据关键字: 仅当来源原始文本命中其中之一, 才将「无明确日期」判为 ROLLING(验收 #三.2)。
# 覆盖要求明示的「长期有效/招满即止/滚动招聘」及其明确等价变体(招满为止/招满即停/招满既止 均意为「招满即止」)。
ROLLING_EVIDENCE = ["长期有效", "招满即止", "招满为止", "招满即停", "招满既止", "滚动招聘", "长期招聘", "常年招聘", "长期开放", "无固定截止"]
CLOSED_RECRUITMENT_EVIDENCE = [
    "已截止", "已结束", "停止招聘", "停止投递", "暂停招聘", "不再招聘",
    "不招了", "已下线", "岗位关闭", "招聘关闭", "closed", "expired", "ended",
]

def detect_rolling_evidence(text):
    """从来源原始截止文本中探测滚动招聘证据; 命中返回关键字, 否则返回空串。"""
    if not text:
        return ""
    t = str(text)
    for kw in ROLLING_EVIDENCE:
        if kw in t:
            return kw
    return ""

def detect_closed_recruitment_evidence(*values):
    """Return explicit upstream evidence that recruitment has closed."""
    text = " ".join(str(value or "").strip().lower() for value in values)
    for keyword in CLOSED_RECRUITMENT_EVIDENCE:
        if keyword.lower() in text:
            return keyword
    return ""


def classify_deadline(deadline_at, deadline_raw=None, deadline_evidence=None, ref_date=None,
                      recruit_status=None):
    """根据 deadline_at / 来源原始文本 重新计算状态与剩余天数。

    返回 (status, days_left)。状态语义(验收 #三):
      已截止(EXPIRED) / 今日截止(DUE_TODAY) / 3天内截止(CLOSING_SOON) /
      正常开放(OPEN) / 长期有效(ROLLING, 仅当来源文本有滚动证据) / 截止未知(UNKNOWN)
    关键修正(验收 #三.1/#三.2/#三.3):
      * deadline_at 空, 不再一律判 ROLLING;
      * 仅当 deadline_raw/deadline_evidence 命中「长期有效/招满即止/滚动招聘」等 → ROLLING;
      * 无日期且无滚动证据 → UNKNOWN(诚实未知, 不并入 ROLLING)。
    """
    if detect_closed_recruitment_evidence(recruit_status, deadline_raw):
        return "OFFICIAL_CLOSED", 0
    da = (deadline_at or "").strip().replace("/", "-")
    dt = None
    if da:
        # 兼容多种日期格式(注意: 不能用 len(fmt) 截断, "%Y-%m-%d" 长度为 8 而日期串长 10)
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
            try:
                dt = datetime.datetime.strptime(da, fmt)
                break
            except Exception:
                dt = None
        if dt is None:
            # 兜底: 仅取前 10 位日期部分(处理带备注/多余后缀的脏数据)
            try:
                dt = datetime.datetime.strptime(da[:10], "%Y-%m-%d")
            except Exception:
                dt = None
    if dt is not None:
        ref = ref_date or datetime.datetime.now(TZ).date()
        if isinstance(ref, str):
            ref = datetime.datetime.strptime(ref, "%Y-%m-%d").date()
        d_left = (dt.date() - ref).days
        if d_left < 0:
            return "EXPIRED", d_left
        if d_left == 0:
            return "DUE_TODAY", 0
        if d_left <= 3:
            return "CLOSING_SOON", d_left
        return "OPEN", d_left
    # 无明确日期: 仅当有滚动证据才 ROLLING; 否则诚实 UNKNOWN
    ev = (deadline_evidence or "").strip() or detect_rolling_evidence(deadline_raw)
    if ev:
        return "ROLLING", None
    return "UNKNOWN", None

def recompute_deadlines():
    """对所有岗位依据 deadline_at + 来源原始文本重算 days_left / deadline_status。返回更新条数。
    保留 deadline_raw / deadline_evidence(不丢失来源证据, 验收 #三.4)。
    """
    c = conn()
    rows = c.execute(
        "SELECT job_id,deadline_at,deadline_raw,deadline_evidence,recruit_status FROM jobs"
    ).fetchall()
    n = 0
    ts = now_iso()
    for r in rows:
        st, dl = classify_deadline(
            r["deadline_at"], r["deadline_raw"], r["deadline_evidence"],
            recruit_status=r["recruit_status"])
        c.execute("UPDATE jobs SET deadline_status=?, days_left=? WHERE job_id=?",
                  (st, dl, r["job_id"]))
        c.execute("""UPDATE job_openings SET deadline_status=?,deadline_at=?,updated_at=?
                     WHERE parent_job_id=?""",
                  (st, r["deadline_at"] or "", ts, r["job_id"]))
        n += 1
    c.commit(); c.close()
    return n

def flag_web_clue_jobs():
    """标记数据质量(验收 #四.1 / v4.2 #一.4):
    - 缺公司/岗位/无 http 投递链接 → 「网页线索｜待核验」(不得进入高优先级推荐);
    - 多岗位合集 → 「多岗位招聘信息｜待拆分」;
    - 无法确定为单岗位或合集 → 「待结构化招聘信息」;
    - requirements 为空 → 信息充分度低(能力匹配不得输出确定性结论, 由 scoring 层降低置信)。
    返回标记条数。多个标记以分号合并。
    """
    c = conn()
    rows = c.execute("SELECT job_id,company,position,apply_url,requirements,job_collection,record_kind,data_quality FROM jobs").fetchall()
    n = 0
    for r in rows:
        if r["data_quality"] == "verified_public_platform_single_job":
            c.execute("UPDATE jobs SET record_kind='atomic',job_collection=0 WHERE job_id=?", (r["job_id"],))
            continue
        record_kind = classify_record_kind(r["position"], r["company"])
        tags = []
        if not (r["company"] or "").strip(): tags.append("公司")
        if not (r["position"] or "").strip(): tags.append("岗位")
        if not (r["apply_url"] or "").lower().startswith("http"): tags.append("网页线索｜待核验")
        if record_kind == "collection":
            tags.append("多岗位招聘信息｜待拆分")
        elif record_kind == "unresolved":
            tags.append("待结构化招聘信息")
        if not (r["requirements"] or "").strip():
            tags.append("信息充分度低")
        if tags:
            label = "网页线索｜待核验" if "网页线索｜待核验" in tags else ("；".join(tags))
            c.execute("UPDATE jobs SET data_quality=?,record_kind=?,job_collection=? WHERE job_id=?",
                      (label, record_kind, 1 if record_kind == "collection" else 0, r["job_id"]))
            n += 1
        else:
            cur2 = c.execute("SELECT data_quality FROM jobs WHERE job_id=?", (r["job_id"],)).fetchone()
            if (cur2["data_quality"] or ""):
                c.execute("UPDATE jobs SET data_quality=NULL,record_kind=?,job_collection=0 WHERE job_id=?",
                          (record_kind, r["job_id"]))
            else:
                c.execute("UPDATE jobs SET record_kind=?,job_collection=0 WHERE job_id=?",
                          (record_kind, r["job_id"]))
    c.commit(); c.close()
    return n


# ============ 招聘信息→独立岗位候选 ============
OPENING_REVIEW_STATUSES = ("candidate", "structured", "verified", "rejected")


def _duplicate_text(value):
    return re.sub(r"[\s·•・,，、;；/\\()（）\-_]+", "", str(value or "")).lower()


def opening_duplicate_key(company, normalized_position, location=""):
    """跨父记录的保守疑似重复键。空公司/岗位不分组，也不自动改变审核状态。"""
    company_key = _duplicate_text(company)
    position_key = _duplicate_text(normalized_position)
    if not company_key or not position_key:
        return ""
    location_parts = sorted({p for p in re.split(r"[\s,，、;；/]+", str(location or "")) if p})
    location_key = _duplicate_text("|".join(location_parts))
    raw = f"{company_key}\0{position_key}\0{location_key}".encode("utf-8")
    return "dup_" + hashlib.sha256(raw).hexdigest()[:24]


def _upsert_opening_candidate(c, record, candidate, extraction_version, ts):
    existing = c.execute("SELECT review_status FROM job_openings WHERE opening_id=?",
                         (candidate["opening_id"],)).fetchone()
    evidence_payload = dict(candidate["evidence"])
    source_lineage = []
    for source_row in c.execute(
            """SELECT source_id,source_record_key,import_batch_id,
                      source_row_number,raw_json
                 FROM job_source_records WHERE job_id=?
                 ORDER BY source_id,source_record_key""",
            (record["job_id"],)).fetchall():
        try:
            source_raw = json.loads(source_row["raw_json"] or "{}")
        except (TypeError, ValueError):
            source_raw = {}
        source_lineage.append({
            "source_id": source_row["source_id"],
            "source_record_key": source_row["source_record_key"] or "",
            "document_key": source_raw.get("_source_document_key") or "",
            "sheet_key": source_raw.get("_source_sheet_key") or "",
            "snapshot_id": source_raw.get("_source_snapshot_id") or "",
            "row_coordinate": (source_raw.get("_source_row_coordinate")
                               or source_row["source_row_number"] or ""),
            "import_batch_id": source_row["import_batch_id"] or "",
        })
    evidence_payload["source_lineage"] = source_lineage
    evidence = json.dumps(evidence_payload, ensure_ascii=False)
    duplicate_key = opening_duplicate_key(record.get("company"), candidate["normalized_position"], record.get("location"))
    inherited = (
        record.get("company") or "", candidate["position"], candidate["normalized_position"],
        record.get("location") or "", record.get("industry") or "", record.get("batch") or "",
        record.get("jiebie_years") or "[]", record.get("requirements") or "",
        record.get("apply_url") or "", record.get("deadline_status") or "",
        record.get("deadline_at") or "", candidate["method"], extraction_version,
        float(candidate["confidence"]), evidence, duplicate_key,
    )
    if existing is None:
        c.execute("""INSERT INTO job_openings(
            opening_id,parent_job_id,company,position,normalized_position,location,industry,batch,
            jiebie_years,requirements,apply_url,deadline_status,deadline_at,extraction_method,
            extraction_version,confidence,evidence,duplicate_key,review_status,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'candidate',?,?)""",
            (candidate["opening_id"], record["job_id"], *inherited, ts, ts))
        return "inserted"
    if existing["review_status"] == "candidate":
        c.execute("""UPDATE job_openings SET company=?,position=?,normalized_position=?,location=?,industry=?,
            batch=?,jiebie_years=?,requirements=?,apply_url=?,deadline_status=?,deadline_at=?,
            extraction_method=?,extraction_version=?,confidence=?,evidence=?,duplicate_key=?,updated_at=?
            WHERE opening_id=?""", (*inherited, ts, candidate["opening_id"]))
        return "updated"
    return "preserved"


def generate_opening_candidates(limit=0, parent_job_id=None):
    """为结构清晰/多岗位合集生成可追溯候选，从不自动 verified。"""
    c = conn(); ts = now_iso()
    where = ["record_kind IN ('atomic','collection','unresolved')"]
    params = []
    if parent_job_id:
        where.append("job_id=?"); params.append(parent_job_id)
    sql = "SELECT * FROM jobs WHERE " + " AND ".join(where) + " ORDER BY job_id"
    if limit and int(limit) > 0:
        sql += " LIMIT ?"; params.append(min(int(limit), 5000))
    rows = c.execute(sql, params).fetchall()
    generated = parents_with_candidates = unchanged_reviewed = 0
    for row in rows:
        record = dict(row)
        candidates = opening_normalization.candidates_for_record(record)
        if candidates:
            parents_with_candidates += 1
        for candidate in candidates:
            outcome = _upsert_opening_candidate(c, record, candidate,
                                                opening_normalization.EXTRACTION_VERSION, ts)
            if outcome == "inserted": generated += 1
            elif outcome == "preserved":
                unchanged_reviewed += 1
    c.commit(); c.close()
    return {"processedRecords": len(rows), "parentsWithCandidates": parents_with_candidates,
            "newCandidates": generated, "preservedReviewed": unchanged_reviewed,
            "extractionVersion": opening_normalization.EXTRACTION_VERSION}


def ensure_opening_candidates():
    """按岗位池版本指纹维护岗位级索引；只运行保守规则，不自动核验、不调用外部 AI。"""
    c = conn()
    row = c.execute("SELECT COUNT(*) AS n,COALESCE(SUM(job_version),0) AS versions FROM jobs").fetchone()
    fingerprint = f"{opening_normalization.EXTRACTION_VERSION}:{row['n']}:{row['versions']}"
    previous = c.execute("SELECT value FROM system_meta WHERE key='opening_normalization_fingerprint'").fetchone()
    c.close()
    if previous and previous["value"] == fingerprint:
        return {"processedRecords": 0, "newCandidates": 0, "cached": True,
                "extractionVersion": opening_normalization.EXTRACTION_VERSION}
    result = generate_opening_candidates()
    set_meta("opening_normalization_fingerprint", fingerprint)
    result["cached"] = False
    return result


def verify_deterministic_openings(limit=0):
    """发布可由原文逐字证明的单岗位拆分。

    v9 的四种规则都只从原职位字段抽取原文连续片段；这里再次校验原文位置、
    单岗位语义、企业字段依据和跨来源重复键。这样可以覆盖表格空格、丢失分隔符
    等历史格式，而不是把模糊原记录删除或永久藏起来。
    """
    c = conn(); ts = now_iso()
    rows = c.execute("""SELECT o.*,p.industry AS parent_industry,p.industry_basis,
               p.company_nature,p.company_nature_basis,p.position AS parent_position
        FROM job_openings o JOIN jobs p ON p.job_id=o.parent_job_id
        WHERE o.review_status IN ('candidate','structured') AND o.extraction_version=?
          AND o.extraction_method IN ('delimiter_rule','whitespace_rule','grouped_whitespace_rule','concatenated_role_rule')
          AND o.confidence>=0.82
          AND TRIM(COALESCE(o.company,''))<>'' AND TRIM(COALESCE(o.position,''))<>''
        ORDER BY o.confidence DESC,o.updated_at DESC,o.opening_id""",
        (opening_normalization.EXTRACTION_VERSION,)).fetchall()
    existing_keys = {row["duplicate_key"]: row["opening_id"] for row in c.execute(
        "SELECT opening_id,duplicate_key FROM job_openings WHERE review_status IN ('structured','verified') AND TRIM(COALESCE(duplicate_key,''))<>''"
    ).fetchall()}
    verified = structured = invalid = duplicates = 0
    for row in rows:
        if limit and verified + structured >= max(1, int(limit)):
            break
        try:
            evidence = json.loads(row["evidence"] or "{}")
        except Exception:
            evidence = {}
        quote = str(evidence.get("quote") or "").strip()
        source_text = str(evidence.get("source_text") or "")
        exact = quote and quote in source_text
        same_title = opening_normalization.normalize_position(quote) == row["normalized_position"]
        if not exact or not same_title or not opening_normalization.is_single_position(row["position"]):
            invalid += 1
            continue
        duplicate_key = row["duplicate_key"] or ""
        if duplicate_key and duplicate_key in existing_keys and existing_keys[duplicate_key] != row["opening_id"]:
            duplicates += 1
            continue
        industry = clean_industry_label(row["industry"] or row["parent_industry"] or "")
        nature = extract_company_nature(industry, row["company_nature"] or "")
        facts_complete = bool(industry and nature and str(row["industry_basis"] or "").strip()
                              and str(row["company_nature_basis"] or "").strip())
        target_status = "verified" if facts_complete else "structured"
        if row["review_status"] == target_status:
            if duplicate_key:
                existing_keys[duplicate_key] = row["opening_id"]
            continue
        reviewer = "system:deterministic-v9"
        c.execute("""UPDATE job_openings SET review_status=?,reviewed_by=?,reviewed_at=?,updated_at=?
            WHERE opening_id=? AND review_status IN ('candidate','structured')""",
            (target_status, reviewer, ts, ts, row["opening_id"]))
        c.execute("""INSERT INTO opening_review_logs(opening_id,parent_job_id,actor_user_id,old_status,
            new_status,changed_fields,reviewed_at) VALUES(?,?,?,?,?,?,?)""",
            (row["opening_id"], row["parent_job_id"], reviewer, row["review_status"],
             target_status, json.dumps({"basis": "exact_source_span_single_job",
                "companyFacts": "complete" if facts_complete else "enrichment_pending"}, ensure_ascii=False), ts))
        if duplicate_key:
            existing_keys[duplicate_key] = row["opening_id"]
        if target_status == "verified": verified += 1
        else: structured += 1
    c.commit(); c.close()
    return {"eligible": len(rows), "verified": verified, "structured": structured, "invalidEvidence": invalid,
            "duplicateHeldForReview": duplicates, "extractionVersion": opening_normalization.EXTRACTION_VERSION}


def generate_ai_opening_candidates(limit=50, parent_job_id=None, transport=None):
    """对规则无法安全拆分的合集/待整理记录执行受约束 AI 提取。"""
    if transport is None and not config.DEEPSEEK_API_KEY:
        return {"mode": "unavailable", "processedRecords": 0, "validResponses": 0,
                "newCandidates": 0, "rejectedOutputs": 0, "preservedReviewed": 0,
                "extractionVersion": opening_ai.EXTRACTION_VERSION}
    c = conn(); ts = now_iso()
    where = ["record_kind IN ('collection','unresolved')"]
    params = []
    if parent_job_id:
        where.append("job_id=?"); params.append(parent_job_id)
    rows = c.execute("SELECT * FROM jobs WHERE " + " AND ".join(where) +
                     " ORDER BY job_id LIMIT ?", params + [max(1, min(int(limit or 50), 100))]).fetchall()
    processed = valid_responses = generated = rejected = preserved = 0
    mode = "deepseek"
    for row in rows:
        record = dict(row)
        # 已能由保守规则拆分的记录无需消耗模型预算。
        if opening_normalization.candidates_for_record(record):
            continue
        processed += 1
        result = opening_ai.extract_candidates(record, transport=transport)
        if result["mode"] != "deepseek":
            mode = "failed"
            continue
        valid_responses += 1
        rejected += int(result.get("rejected") or 0)
        for candidate in result["candidates"]:
            outcome = _upsert_opening_candidate(c, record, candidate, opening_ai.EXTRACTION_VERSION, ts)
            if outcome == "inserted": generated += 1
            elif outcome == "preserved": preserved += 1
    c.commit(); c.close()
    if valid_responses:
        set_meta("opening_ai_proven", "1")
    elif mode != "deepseek":
        set_meta("opening_ai_proven", "0")
    return {"mode": "deepseek" if valid_responses else mode, "processedRecords": processed,
            "validResponses": valid_responses, "newCandidates": generated,
            "rejectedOutputs": rejected, "preservedReviewed": preserved,
            "extractionVersion": opening_ai.EXTRACTION_VERSION}


def get_opening_stats():
    c = conn()
    status_rows = c.execute("SELECT review_status,COUNT(*) AS n FROM job_openings GROUP BY review_status").fetchall()
    by_status = {r["review_status"]: r["n"] for r in status_rows}
    parent_count = c.execute("SELECT COUNT(DISTINCT parent_job_id) FROM job_openings").fetchone()[0]
    total_records = c.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    duplicate_groups = c.execute("""SELECT COUNT(*) FROM (
        SELECT duplicate_key FROM job_openings WHERE duplicate_key<>''
        GROUP BY duplicate_key HAVING COUNT(*)>1)""").fetchone()[0]
    duplicate_candidates = c.execute("""SELECT COALESCE(SUM(n),0) FROM (
        SELECT COUNT(*) AS n FROM job_openings WHERE duplicate_key<>''
        GROUP BY duplicate_key HAVING COUNT(*)>1)""").fetchone()[0]
    c.close()
    return {"recruitmentRecords": total_records, "parentsWithCandidates": parent_count,
            "candidates": by_status.get("candidate", 0), "structured": by_status.get("structured", 0),
            "verified": by_status.get("verified", 0),
            "rejected": by_status.get("rejected", 0), "duplicateGroups": duplicate_groups,
            "candidatesInDuplicateGroups": duplicate_candidates,
            "aiAvailable": bool(config.DEEPSEEK_API_KEY),
            "aiMode": "deepseek" if get_meta("opening_ai_proven") == "1" else "unavailable",
            "verifiedCountUnit": "job_opening"}


def list_opening_candidates(status="candidate", keyword="", page=1, page_size=30, duplicates_only=False):
    page = max(1, int(page)); page_size = max(1, min(int(page_size), 50))
    where, params = [], []
    if status in OPENING_REVIEW_STATUSES:
        where.append("o.review_status=?"); params.append(status)
    if keyword:
        term = "%" + keyword + "%"
        where.append("(o.company LIKE ? OR o.position LIKE ? OR j.position LIKE ?)")
        params += [term, term, term]
    if duplicates_only:
        where.append("o.duplicate_key<>'' AND (SELECT COUNT(*) FROM job_openings d WHERE d.duplicate_key=o.duplicate_key)>1")
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    c = conn()
    total = c.execute("SELECT COUNT(*) FROM job_openings o JOIN jobs j ON j.job_id=o.parent_job_id" + where_sql,
                      params).fetchone()[0]
    rows = c.execute("""SELECT o.*,j.position AS parent_position,j.record_kind AS parent_record_kind,
        CASE WHEN o.duplicate_key='' OR o.duplicate_key IS NULL THEN 1 ELSE
        (SELECT COUNT(*) FROM job_openings d WHERE d.duplicate_key=o.duplicate_key) END AS duplicate_count
        FROM job_openings o JOIN jobs j ON j.job_id=o.parent_job_id""" + where_sql +
        " ORDER BY CASE o.review_status WHEN 'candidate' THEN 0 WHEN 'verified' THEN 1 ELSE 2 END,"
        " o.confidence DESC,o.company,o.position LIMIT ? OFFSET ?",
        params + [page_size, (page - 1) * page_size]).fetchall()
    c.close()
    items = []
    for row in rows:
        item = dict(row)
        for key, fallback in (("evidence", {}), ("jiebie_years", [])):
            if isinstance(item.get(key), str):
                try: item[key] = json.loads(item[key] or ("{}" if isinstance(fallback, dict) else "[]"))
                except Exception: item[key] = fallback
        items.append(item)
    return items, total, page, page_size


def review_opening(opening_id, actor_user_id, new_status, fields=None):
    if new_status not in OPENING_REVIEW_STATUSES:
        return "invalid_status", None
    fields = fields or {}
    allowed = {k: str(fields[k]).strip() for k in
               ("company", "position", "location", "industry", "batch", "requirements", "apply_url", "deadline_at")
               if k in fields and fields[k] is not None}
    c = conn(); current = c.execute("SELECT * FROM job_openings WHERE opening_id=?", (opening_id,)).fetchone()
    if not current:
        c.close(); return "not_found", None
    company = allowed.get("company", current["company"] or "")
    position = allowed.get("position", current["position"] or "")
    if new_status == "verified" and (not company or not position):
        c.close(); return "missing_required", None
    ts = now_iso(); assignments = ["review_status=?", "reviewed_by=?", "reviewed_at=?", "updated_at=?"]
    values = [new_status, actor_user_id, ts, ts]
    for key, value in allowed.items():
        assignments.append(f"{key}=?"); values.append(value)
    if "position" in allowed:
        assignments.append("normalized_position=?"); values.append(opening_normalization.normalize_position(position))
    resulting_position = opening_normalization.normalize_position(position)
    resulting_location = allowed.get("location", current["location"] or "")
    assignments.append("duplicate_key=?")
    values.append(opening_duplicate_key(company, resulting_position, resulting_location))
    values.append(opening_id)
    try:
        c.execute("UPDATE job_openings SET " + ",".join(assignments) + " WHERE opening_id=?", values)
    except Exception as exc:
        if not db.is_integrity_error(exc):
            c.close()
            raise
        c.rollback(); c.close(); return "duplicate", None
    c.execute("""INSERT INTO opening_review_logs(opening_id,parent_job_id,actor_user_id,old_status,
        new_status,changed_fields,reviewed_at) VALUES(?,?,?,?,?,?,?)""",
        (opening_id, current["parent_job_id"], actor_user_id, current["review_status"], new_status,
         json.dumps(allowed, ensure_ascii=False), ts))
    bump_catalog_data_generation(c)
    c.commit()
    updated = c.execute("SELECT * FROM job_openings WHERE opening_id=?", (opening_id,)).fetchone()
    c.close()
    return "ok", dict(updated)


def get_verified_openings(parent_job_id):
    c = conn()
    rows = c.execute("""SELECT opening_id,parent_job_id,company,position,location,industry,batch,jiebie_years,
        requirements,apply_url,deadline_status,deadline_at,review_status
        FROM job_openings WHERE parent_job_id=? AND review_status='verified' ORDER BY position""",
        (parent_job_id,)).fetchall()
    c.close()
    items = []
    for row in rows:
        item = dict(row)
        try: item["jiebie_years"] = json.loads(item.get("jiebie_years") or "[]")
        except Exception: item["jiebie_years"] = []
        # Opening summaries are returned from a direct SQL path rather than
        # the normal job serializer.  Keep their company subject behind the
        # same public contract and retain all raw values only in the database.
        item = public_contracts.sanitize_public_subject_fields(item)
        items.append(item)
    return items


def mark_verified_public_single_job(job_id):
    """仅用于权威公开平台已证明“一个上游职位 ID = 一个岗位”的记录。"""
    c = conn()
    changed = c.execute("""UPDATE jobs
        SET record_kind='atomic',job_collection=0,data_quality='verified_public_platform_single_job'
        WHERE job_id=? AND TRIM(COALESCE(company,''))<>'' AND TRIM(COALESCE(position,''))<>''
          AND TRIM(COALESCE(industry,''))<>'' AND TRIM(COALESCE(company_nature,''))<>''
          AND TRIM(COALESCE(industry_basis,''))<>'' AND TRIM(COALESCE(company_nature_basis,''))<>''""",
        (job_id,)).rowcount
    if changed:
        bump_catalog_data_generation(c)
    c.commit(); c.close()
    return bool(changed)


def is_publishable_atomic_job(job):
    """用户端可见边界。

    明确单岗位直接可见；无法形成具体岗位的上游记录继续保留在
    治理层，但不混入用户岗位库。已有子岗位的父合集不再重复公开。
    """
    if not job:
        return False
    job_id = str(job.get("job_id") or "")
    return bool(job_id and get_job_opportunity_target(job_id))


def migration_job_is_visible(job_id):
    """Hide official-only promoted jobs after a company-level legacy rollback."""
    c = conn()
    row = c.execute(
        """SELECT b.was_legacy_present,m.migration_state
             FROM company_migration_job_baselines b
             JOIN company_source_migrations m ON m.company_id=b.company_id
            WHERE b.job_id=? AND b.was_legacy_present=0
            LIMIT 1""",
        (job_id,),
    ).fetchone()
    c.close()
    return not row or row["migration_state"] in (
        "OFFICIAL_PRIMARY", "FALLBACK_ACTIVE", "ROLLBACK_REQUIRED")


def with_company_organization_contract(target, formal_hybrid=False):
    """Attach the v0026 public subject contract to one job/detail row."""
    if not target:
        return target
    item = dict(target)
    source_display = str(item.get("source_display_subject")
                         or item.get("company") or "").strip()
    job_id = str(item.get("job_id") or "").strip()
    root_job_id = str(item.get("parent_job_id") or job_id).strip()
    assignment = entity = organization = None
    employer_id = ""
    c = conn()
    try:
        if formal_hybrid and job_id:
            # Detail reads start from the legacy target row, while list reads
            # already carry the Hybrid subject projection.  Reuse that same
            # public row for the source subject so punctuation/normalization
            # differences in raw source fields cannot split the API contract.
            projected = c.execute(
                _opportunity_cte(hybrid=True)
                + " SELECT source_display_subject,job_display_subject "
                  "FROM opportunities WHERE job_id=? LIMIT 1",
                (job_id,),
            ).fetchone()
            if projected:
                source_display = str(
                    projected["source_display_subject"] or source_display).strip()
        assignment = c.execute("""SELECT canonical_employer_id,
                recruiting_organization_id,job_display_subject,raw_source_name
              FROM job_subject_assignments
             WHERE assignment_status='CONFIRMED'
               AND (canonical_job_id=? OR root_job_id=?)
             ORDER BY CASE WHEN canonical_job_id=? THEN 0 ELSE 1 END,assignment_id
             LIMIT 1""", (job_id, root_job_id, job_id)).fetchone()
        employer_id = str((assignment or {}).get("canonical_employer_id") or "")
        if not employer_id and formal_hybrid:
            fallback = c.execute("""SELECT MIN(canonical_employer_id) AS employer_id,
                    MAX(canonical_employer_id) AS employer_id_max
                  FROM fusion_canonical_jobs
                 WHERE production_job_id=?
                   AND TRIM(COALESCE(canonical_employer_id,''))<>''""",
                                 (root_job_id,)).fetchone()
            if ((fallback or {}).get("employer_id")
                    == (fallback or {}).get("employer_id_max")):
                employer_id = str(fallback["employer_id"] or "")
        elif not employer_id:
            employer_id = company_key(source_display)
        entity_where = " AND ".join(_company_identity_predicates(
            "employer", include_non_public=False))
        entity = c.execute("""SELECT employer_id,canonical_name,entity_type,
                enterprise_nature,enterprise_nature_status
              FROM employer_entities employer WHERE employer_id=? AND (?
                OR (""" + entity_where + "))", (employer_id, bool(assignment))).fetchone()
        organization_id = str((assignment or {}).get(
            "recruiting_organization_id") or "")
        if organization_id:
            organization = c.execute("""SELECT recruiting_organization_id,full_name,
                    organization_type FROM recruiting_organizations
                  WHERE recruiting_organization_id=?""",
                                     (organization_id,)).fetchone()
    except Exception:
        assignment = entity = organization = None
    finally:
        c.close()
    status = str((entity or {}).get("enterprise_nature_status")
                 or "PENDING_REVIEW")
    nature = ((entity or {}).get("enterprise_nature")
              if status in company_org.EXPLICIT_STATUSES else None)
    if "enterprise_nature" in item and "legacy_enterprise_nature" not in item:
        item["legacy_enterprise_nature"] = item.get("enterprise_nature")
    provenance = {
        "employer_id": (entity or {}).get("employer_id") or employer_id,
        "canonical_employer_id": (assignment or {}).get("canonical_employer_id"),
        "recruiting_organization_id": (assignment or {}).get(
            "recruiting_organization_id"),
        "job_id": job_id,
        "root_job_id": root_job_id,
    }
    canonical_subject = public_contracts.validate_public_subject_name(
        (entity or {}).get("canonical_name"), provenance, "canonical")
    source_subject = public_contracts.validate_public_subject_name(
        source_display, provenance, "source")
    assignment_subject = public_contracts.validate_public_subject_name(
        (assignment or {}).get("job_display_subject"), provenance, "job_display")
    organization_subject = public_contracts.validate_public_subject_name(
        (organization or {}).get("full_name"), provenance, "recruiting_organization")
    if public_contracts.is_resolved_public_subject(assignment_subject):
        job_subject_value = assignment_subject["display_value"]
    elif public_contracts.is_resolved_public_subject(organization_subject):
        job_subject_value = organization_subject["display_value"]
    elif public_contracts.is_resolved_public_subject(source_subject):
        job_subject_value = source_subject["display_value"]
    else:
        job_subject_value = public_contracts.validate_public_subject_name(
            "", provenance, "job_display")["display_value"]
    item.update({
        "canonical_employer_id": ((entity or {}).get("employer_id")),
        "canonical_employer_name": canonical_subject["display_value"],
        "entity_type": str((entity or {}).get("entity_type") or "OTHER"),
        "enterprise_nature": nature,
        "enterprise_nature_status": status,
        "enterprise_nature_display": company_org.display_enterprise_nature(nature, status),
        "recruiting_organization_id": ((organization or {}).get(
            "recruiting_organization_id")),
        "recruiting_organization_name": (
            organization_subject["display_value"]
            if organization_subject["is_public_safe"] else None),
        "recruiting_organization_type": ((organization or {}).get("organization_type")),
        "job_display_subject": job_subject_value,
        "source_display_subject": source_subject["display_value"],
    })
    return public_contracts.sanitize_public_subject_fields(item, provenance)


def _with_opportunity_visibility_fields(target):
    """Attach the same incompleteness and uncertainty flags used by list SQL."""
    if not target:
        return target
    target = with_company_organization_contract(target)
    root_job_id = str(target.get("parent_job_id") or target.get("job_id") or "")
    c = conn()
    eligibility = c.execute(
        "SELECT audience_type,eligibility_status,fresh_graduate_status,"
        "previous_graduate_status,current_student_status,actual_graduation_date,"
        "expected_graduation_date,graduation_status,graduation_date_source,"
        "graduation_date_confidence,graduation_cohort_year,months_since_graduation,"
        "accepted_graduation_date_from,accepted_graduation_date_to,recruitment_cohort_labels,"
        "min_experience_months,max_experience_months,accepts_current_students,"
        "accepts_fresh_graduates,accepts_past_graduates,eligibility_evidence,"
        "eligibility_result,eligibility_reason FROM job_graduate_eligibility WHERE job_id=?",
        (root_job_id,),
    ).fetchone()
    c.close()
    audience_type = str((eligibility or {}).get("audience_type") or "UNCERTAIN")
    target["qualification_status"] = audience_type
    target["qualification_unknown"] = audience_type in ("UNCERTAIN", "UNKNOWN")
    target["status_unknown"] = str(target.get("deadline_status") or "UNKNOWN") == "UNKNOWN"
    target["needs_information"] = any(
        not str(target.get(field) or "").strip()
        for field in ("location", "apply_url", "requirements")
    ) or str(target.get("company") or "").strip() in ("", "企业未公开")
    target["user_display_status"] = str(
        target.get("user_display_status") or
        public_contracts.compute_user_display_status(target, audience_type))
    v2 = public_contracts.classify_eligibility_statuses(audience_type)
    if eligibility:
        for key in ("fresh_graduate_status", "previous_graduate_status", "current_student_status"):
            if str(eligibility.get(key) or "") in public_contracts.ELIGIBILITY_STATUSES:
                v2[key] = str(eligibility[key])
        if str(eligibility.get("eligibility_status") or "") in public_contracts.ELIGIBILITY_STATUSES:
            target["eligibility_status"] = str(eligibility["eligibility_status"])
    target.update(v2)
    if eligibility:
        for key in (
            "actual_graduation_date", "expected_graduation_date", "graduation_status",
            "graduation_date_source", "graduation_date_confidence", "graduation_cohort_year",
            "months_since_graduation", "accepted_graduation_date_from",
            "accepted_graduation_date_to", "recruitment_cohort_labels",
            "min_experience_months", "max_experience_months", "accepts_current_students",
            "accepts_fresh_graduates", "accepts_past_graduates", "eligibility_evidence",
            "eligibility_result", "eligibility_reason",
        ):
            target[key] = eligibility[key]
    return target


def refresh_job_user_display_status(connection, job_id, updated_at=None):
    """Persist the deterministic user display status for one job.

    This is an additive cache.  The SQL read path still has a deterministic
    fallback, so an old snapshot or a failed backfill cannot hide a job.
    """
    row = connection.execute(
        """SELECT j.*,COALESCE(NULLIF(j.requirements,''),e.description,'') AS public_requirements,
                  COALESCE(g.audience_type,'UNCERTAIN') AS audience_type
             FROM jobs j LEFT JOIN job_enrichments e ON e.job_id=j.job_id
             LEFT JOIN job_graduate_eligibility g ON g.job_id=j.job_id
            WHERE j.job_id=?""", (job_id,)).fetchone()
    if not row:
        return ""
    payload = dict(row)
    audience = payload.pop("audience_type", "UNCERTAIN")
    if not str(payload.get("requirements") or "").strip():
        payload["requirements"] = payload.get("public_requirements") or ""
    payload.pop("public_requirements", None)
    status = public_contracts.compute_user_display_status(payload, audience)
    stamp = updated_at or now_iso()
    connection.execute(
        """UPDATE jobs SET user_display_status=?,user_display_status_version=?,
                  user_display_status_updated_at=? WHERE job_id=?""",
        (status, public_contracts.USER_DISPLAY_STATUS_VERSION, stamp, job_id),
    )
    return status


def get_job_opportunity_target(job_id):
    """返回直接单岗位或有明确岗位范围的待细分招聘信息。"""
    if not migration_job_is_visible(job_id):
        return None
    job = get_job(job_id)
    if not job:
        return None
    c = conn()
    child = c.execute("""SELECT 1 FROM job_openings
        WHERE parent_job_id=? AND review_status IN ('structured','verified')
          AND TRIM(COALESCE(position,''))<>'' LIMIT 1""",
        (job_id,)).fetchone()
    c.close()
    if child:
        return None
    target = dict(job)
    if not str(target.get("requirements") or "").strip() and target.get("enriched_requirements"):
        target["requirements"] = target["enriched_requirements"]
    original_position = str(job.get("position") or "").strip()
    single = (opening_normalization.is_single_position(original_position)
              or job.get("data_quality") == "verified_public_platform_single_job")
    pending_scope = opening_normalization.is_explicit_multi_position_scope(original_position)
    if not single and not pending_scope:
        return None
    target.update({
        "company": str(job.get("company") or "").strip() or "企业未公开",
        "position": original_position,
        "position_scope": original_position,
        "record_kind": "atomic" if single else "collection",
        "job_collection": 0 if single else 1,
        "recommendation_target": "atomic" if single else "scope",
        "opening_quality": "verified_record" if single else "pending_split",
        "opening_confidence": 1.0 if single else 0.0,
        "information_status": "partially_public" if single else "position_scope_published",
        "information_reason": (
            "企业未公开的字段正在持续核验" if single
            else "上游已公开多个岗位方向，正在按原文证据继续拆分"
        ),
        "data_quality": (
            job.get("data_quality") if single
            else "真实招聘信息已保留，岗位范围待继续细分"
        ),
    })
    return _with_opportunity_visibility_fields(target)


def get_opening_target(opening_id):
    """把一个可追溯岗位候选与父招聘信息合成为岗位级详情，不暴露内部来源证据。"""
    c = conn()
    row = c.execute("SELECT * FROM job_openings WHERE opening_id=? AND review_status IN ('structured','verified')",
                    (opening_id,)).fetchone()
    c.close()
    if not row:
        return None
    opening = dict(row)
    parent = get_job(opening["parent_job_id"])
    if not parent:
        return None
    target = dict(parent)
    c = conn()
    translation_row = c.execute("""SELECT company_zh,position_zh,location_zh,requirements_zh,translation_mode
        FROM job_translations WHERE job_id=?""", (opening_id,)).fetchone()
    c.close()
    target.update({
        "job_id": opening["opening_id"],
        "parent_job_id": opening["parent_job_id"],
        "company": opening.get("company") or parent.get("company") or "企业未公开",
        "position": opening.get("position") or "",
        "position_scope": parent.get("position") or "",
        "location": opening.get("location") or parent.get("location") or "",
        "industry": opening.get("industry") or parent.get("industry") or "",
        "batch": opening.get("batch") or parent.get("batch") or "",
        "jiebie_years": opening.get("jiebie_years") or parent.get("jiebie_years") or "[]",
        "requirements": (opening.get("requirements") or parent.get("requirements")
                         or parent.get("enriched_requirements") or ""),
        "apply_url": opening.get("apply_url") or parent.get("apply_url") or "",
        "deadline_status": opening.get("deadline_status") or parent.get("deadline_status") or "UNKNOWN",
        "deadline_at": opening.get("deadline_at") or parent.get("deadline_at") or "",
        "recommendation_target": "opening",
        "opening_quality": "verified" if opening.get("review_status") == "verified" else "structured",
        "opening_confidence": float(opening.get("confidence") or 0),
        "information_status": "partially_public",
        "information_reason": "已按原招聘信息拆分为单岗位；未公开字段持续核验",
        "record_kind": "atomic",
    })
    if translation_row:
        target.update(dict(translation_row))
    return _with_opportunity_visibility_fields(target)

# ============ 一次性邀请 ============
def create_invite(email):
    code = "JR-" + secrets.token_hex(8).upper()
    c = conn(); ts = now_iso()
    c.execute("""INSERT INTO invites(invite_code,email,created_at) VALUES(?,?,?)
                 ON CONFLICT(invite_code) DO UPDATE SET
                   email=excluded.email,created_at=excluded.created_at""",
              (code, email.strip().lower(), ts))
    c.commit(); c.close()
    return code

def get_invite(code):
    c = conn(); r = c.execute("SELECT * FROM invites WHERE invite_code=?", (code,)).fetchone(); c.close()
    return dict(r) if r else None

# ============ 限流(存入当前数据库后端, 无 Redis) ============
def rate_count(bucket, key, window_seconds):
    """返回 key 在最近 window_seconds 内的事件数。"""
    cutoff = (datetime.datetime.now(TZ) - datetime.timedelta(seconds=window_seconds)).strftime("%Y-%m-%dT%H:%M:%S+08:00")
    c = conn()
    n = c.execute("SELECT COUNT(*) FROM rate_limits WHERE bucket=? AND key=? AND ts>=?",
                  (bucket, key, cutoff)).fetchone()[0]
    c.close(); return n

def rate_record(bucket, key):
    """记录一次限流事件(用于滑动窗口计数)。"""
    c = conn()
    c.execute("INSERT INTO rate_limits(bucket,key,ts) VALUES(?,?,?)", (bucket, key, now_iso()))
    # 清理 7 天前旧记录, 防止无限增长
    old = (datetime.datetime.now(TZ) - datetime.timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%S+08:00")
    c.execute("DELETE FROM rate_limits WHERE ts<?", (old,))
    c.commit(); c.close()

def rate_allowed(bucket, key):
    """检查 bucket+key 是否仍在滑动窗口额度内。返回 (allowed:bool, retry_after:int)。"""
    cfg = config.RATE_LIMITS.get(bucket)
    if not cfg:
        return True, 0
    n = rate_count(bucket, key, cfg["window"])
    if n >= cfg["max"]:
        return False, cfg["window"]
    return True, 0

def rate_note_failure(bucket, key, ip=""):
    """记录一次超限/失败审计；不驱动账号冻结。"""
    audit(None, None, f"rate_fail_{bucket}", detail=f"key={key}", ip=ip)


def rate_reset(bucket, key, ip=""):
    """Reset one limiter key while preserving an auditable reset boundary."""
    c = conn()
    c.execute("DELETE FROM rate_limits WHERE bucket=? AND key=?", (bucket, key))
    c.commit()
    c.close()
    audit(None, None, f"rate_reset_{bucket}", detail=f"key={key}", ip=ip)

def job_browse_allowed(uid, scope, page, page_size, filters, is_vip=False, is_admin=False):
    """限制登录账号短时间枚举大量不同列表页。

    这里只保存不可逆筛选指纹、页码和时间，不保存用户的搜索词。重复查看同一页不重复
    占用额度；管理员用于数据治理，不受产品侧遍历额度限制。
    """
    if is_admin:
        return True, 0
    window = config.JOB_BROWSE_WINDOW_SECONDS
    limit = (config.JOB_BROWSE_DISTINCT_LIMIT_VIP if is_vip
             else config.JOB_BROWSE_DISTINCT_LIMIT_FREE)
    normalized = {key: str(value or "").strip() for key, value in sorted((filters or {}).items())
                  if not key.startswith("_") and key not in ("selected",)}
    filter_hash = hashlib.sha256(
        json.dumps(normalized, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()[:20]
    cutoff = (datetime.datetime.now(TZ) - datetime.timedelta(seconds=window)).strftime("%Y-%m-%dT%H:%M:%S+08:00")
    old = (datetime.datetime.now(TZ) - datetime.timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%S+08:00")
    c = conn()
    try:
        exists = c.execute("""SELECT 1 FROM job_browse_events
            WHERE user_id=? AND scope=? AND filter_hash=? AND page=? AND page_size=? AND created_at>=?
            LIMIT 1""", (uid, scope, filter_hash, int(page), int(page_size), cutoff)).fetchone()
        distinct_reads = c.execute("""SELECT COUNT(*) FROM (
            SELECT scope,filter_hash,page,page_size FROM job_browse_events
            WHERE user_id=? AND created_at>=?
            GROUP BY scope,filter_hash,page,page_size)""", (uid, cutoff)).fetchone()[0]
        if not exists and distinct_reads >= limit:
            c.close()
            audit(uid, "user", "bulk_browse_blocked", target_user_id=uid,
                  detail=f"scope={scope} distinct_pages={distinct_reads} limit={limit}")
            return False, window
        if not exists:
            c.execute("""INSERT INTO job_browse_events(user_id,scope,filter_hash,page,page_size,created_at)
                         VALUES(?,?,?,?,?,?)""", (uid, scope, filter_hash, int(page), int(page_size), now_iso()))
        c.execute("DELETE FROM job_browse_events WHERE created_at<?", (old,))
        c.commit(); c.close()
        return True, 0
    except Exception:
        c.close()
        # 保护表不可用时仍由全局限流和最大页容量兜底，避免影响正常岗位访问。
        return True, 0

# ============ 一次性邀请: 原子赎回(单一事务) ============
def redeem_invite_atomic(code, email, display_name, pwd_hash, pwd_salt, role="user", membership_tier="free"):
    """邀请校验 + 用户创建 + 标记已用, 必须在同一个 DB 事务内完成(防并发重复赎回)。
    成功返回 (uid, True); 失败返回 (None, False) 并回滚。
    """
    email = (email or "").strip().lower()
    c = conn()
    try:
        c.execute("BEGIN IMMEDIATE")
        inv = c.execute("SELECT * FROM invites WHERE invite_code=?", (code,)).fetchone()
        if inv is None or inv["redeemed_at"]:
            c.rollback(); c.close(); return None, False
        if inv["email"] and inv["email"] != email:
            c.rollback(); c.close(); return None, False
        uid = uid_of(email)
        existing = c.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone()
        if existing:
            c.rollback(); c.close(); return None, False
        ts = now_iso()
        c.execute("""INSERT INTO users(user_id,email,display_name,role,membership_tier,account_status,pwd_hash,pwd_salt,created_at)
                     VALUES(?,?,?,?,?,?,?,?,?)""",
                  (uid, email, display_name or email, role, membership_tier, "active", pwd_hash, pwd_salt, ts))
        c.execute("UPDATE invites SET redeemed_at=?, redeemed_by=? WHERE invite_code=?", (ts, uid, code))
        c.commit(); c.close()
        return uid, True
    except Exception:
        try: c.rollback()
        except Exception: pass
        c.close()
        return None, False

# ============ 用户 ============
def uid_of(email):
    return "u_" + hashlib.sha1(email.strip().lower().encode()).hexdigest()[:16]

def create_user(email, display_name, pwd_hash, pwd_salt, role="user", membership_tier="free"):
    uid = uid_of(email)
    c = conn(); ts = now_iso()
    c.execute("""INSERT INTO users(user_id,email,display_name,role,membership_tier,account_status,pwd_hash,pwd_salt,created_at)
                 VALUES(?,?,?,?,?,?,?,?,?)""",
              (uid, email.strip().lower(), display_name or email, role, membership_tier, "active", pwd_hash, pwd_salt, ts))
    c.commit(); c.close()
    return uid


def create_public_user_atomic(email, display_name, pwd_hash, pwd_salt):
    """Create an open-registration account with no caller-controlled privileges."""
    email = (email or "").strip().lower()
    c = conn()
    try:
        with db.transaction(c, immediate=True):
            existing = c.execute(
                "SELECT 1 FROM users WHERE email=?", (email,)).fetchone()
            if existing:
                return None, "email_taken"
            uid = uid_of(email)
            c.execute(
                """INSERT INTO users(user_id,email,display_name,role,membership_tier,
                                       account_status,pwd_hash,pwd_salt,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?)""",
                (uid, email, display_name or email, "user", "free", "active",
                 pwd_hash, pwd_salt, now_iso()))
        return uid, "ok"
    except Exception as error:
        if db.is_integrity_error(error):
            return None, "email_taken"
        raise
    finally:
        c.close()

def get_user_by_email(email):
    c = conn(); r = c.execute("SELECT * FROM users WHERE email=?", (email.strip().lower(),)).fetchone(); c.close()
    return dict(r) if r else None

def get_user_by_id(uid):
    c = conn(); r = c.execute("SELECT * FROM users WHERE user_id=?", (uid,)).fetchone(); c.close()
    return dict(r) if r else None

def update_own_display_name(uid, display_name):
    display_name = re.sub(r"\s+", " ", str(display_name or "")).strip()
    if not display_name:
        return "empty_display_name", None
    if len(display_name) > 80 or any(ord(char) < 32 for char in display_name):
        return "invalid_display_name", None
    c = conn()
    row = c.execute(
        "SELECT user_id,email,display_name,role FROM users "
        "WHERE user_id=? AND account_status='active'", (uid,)).fetchone()
    if not row:
        c.close(); return "not_found", None
    c.execute("UPDATE users SET display_name=? WHERE user_id=?", (display_name, uid))
    c.commit()
    updated = c.execute(
        "SELECT user_id,email,display_name,role FROM users WHERE user_id=?", (uid,)).fetchone()
    c.close()
    return "ok", dict(updated)

def is_vip_user(user):
    """管理员默认包含 VIP；其他角色必须会员有效且未到期。"""
    if not user or user.get("account_status") != "active":
        return False
    if user.get("role") in ("admin", "superadmin"):
        return True
    if user.get("membership_tier") != "vip":
        return False
    expires = str(user.get("membership_expires_at") or "").strip()
    if not expires:
        return True
    try:
        return datetime.datetime.fromisoformat(expires) > datetime.datetime.now(TZ)
    except Exception:
        return False


def list_users_for_admin(keyword="", page=1, page_size=30):
    """管理员用户清单：只返回账号与权限管理所需字段，不返回密码材料或画像正文。"""
    page = max(1, int(page)); page_size = max(1, min(int(page_size), 100))
    where, params = ["u.account_status<>'deleted'"], []
    if keyword:
        term = "%" + str(keyword).strip() + "%"
        where.append("(u.email LIKE ? OR u.display_name LIKE ? OR u.user_id LIKE ?)")
        params += [term, term, term]
    where_sql = " WHERE " + " AND ".join(where)
    c = conn()
    total = c.execute("SELECT COUNT(*) FROM users u" + where_sql, params).fetchone()[0]
    rows = c.execute("""SELECT u.user_id,u.email,u.display_name,u.role,u.membership_tier,
            u.membership_expires_at,u.account_status,u.created_at,
            (SELECT COUNT(*) FROM applications a WHERE a.user_id=u.user_id) AS application_count,
            (SELECT COUNT(*) FROM resumes r WHERE r.user_id=u.user_id AND r.archived=0) AS resume_count,
            (SELECT MAX(s.last_seen_at) FROM sessions s WHERE s.user_id=u.user_id AND s.revoked=0) AS last_active_at
        FROM users u""" + where_sql +
        " ORDER BY CASE u.role WHEN 'superadmin' THEN 0 WHEN 'admin' THEN 1 WHEN 'operator' THEN 2 ELSE 3 END,u.created_at,u.email LIMIT ? OFFSET ?",
        params + [page_size, (page - 1) * page_size]).fetchall()
    c.close()
    items = []
    for row in rows:
        item = dict(row)
        item["membership_active"] = is_vip_user({**item, "account_status": item.get("account_status")})
        items.append(item)
    return items, total, page, page_size


def update_user_access(actor_user_id, target_user_id, role=None, account_status=None,
                       grant_days=None, revoke_vip=False, permanent_vip=False,
                       actor_is_superadmin=False):
    """更新用户角色/账号状态，或按天延长 VIP。返回 (status, user)。"""
    c = conn()
    target = c.execute("SELECT * FROM users WHERE user_id=? AND account_status<>'deleted'", (target_user_id,)).fetchone()
    if not target:
        c.close(); return "not_found", None
    role = str(role).strip() if role is not None else None
    account_status = str(account_status).strip() if account_status is not None else None
    if role is not None and role not in ("user", "operator", "admin"):
        c.close(); return "invalid_role", None
    if account_status is not None and account_status not in ("active", "disabled"):
        c.close(); return "invalid_status", None
    if target["role"] == "superadmin":
        c.close(); return "superadmin_protected", None
    if role is not None and not actor_is_superadmin:
        c.close(); return "superadmin_required", None
    removing_admin = target["role"] == "admin" and (
        (role is not None and role != "admin") or account_status == "disabled")
    if removing_admin:
        admin_count = c.execute("SELECT COUNT(*) FROM users WHERE role='admin' AND account_status='active'").fetchone()[0]
        if admin_count <= 1:
            c.close(); return "last_admin", None
    assignments, values = [], []
    if role is not None:
        assignments.append("role=?"); values.append(role)
    if account_status is not None:
        assignments.append("account_status=?"); values.append(account_status)
    if revoke_vip:
        assignments += ["membership_tier=?", "membership_expires_at=?"]
        values += ["free", None]
    elif permanent_vip:
        assignments += ["membership_tier=?", "membership_expires_at=?"]
        values += ["vip", None]
    elif grant_days is not None:
        try:
            days = int(grant_days)
        except (TypeError, ValueError):
            c.close(); return "invalid_days", None
        if days < 1 or days > 3650:
            c.close(); return "invalid_days", None
        base = datetime.datetime.now(TZ)
        current_expiry = str(target["membership_expires_at"] or "").strip()
        if target["membership_tier"] == "vip" and current_expiry:
            try:
                current_dt = datetime.datetime.fromisoformat(current_expiry)
                if current_dt > base:
                    base = current_dt
            except Exception:
                pass
        expires = (base + datetime.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S+08:00")
        assignments += ["membership_tier=?", "membership_expires_at=?"]
        values += ["vip", expires]
    if not assignments:
        c.close(); return "nothing_to_update", None
    values.append(target_user_id)
    c.execute("UPDATE users SET " + ",".join(assignments) + " WHERE user_id=?", values)
    if account_status == "disabled":
        c.execute("UPDATE sessions SET revoked=1 WHERE user_id=?", (target_user_id,))
    c.commit()
    updated = c.execute("SELECT * FROM users WHERE user_id=?", (target_user_id,)).fetchone()
    c.close()
    public = dict(updated)
    for key in ("pwd_hash", "pwd_salt", "deleted_at"):
        public.pop(key, None)
    public["membership_active"] = is_vip_user(public)
    return "ok", public

def verify_password(uid, pwd):
    c = conn(); r = c.execute("SELECT pwd_hash,pwd_salt FROM users WHERE user_id=?", (uid,)).fetchone(); c.close()
    if not r: return False
    exp = hashlib.pbkdf2_hmac("sha256", pwd.encode("utf-8"), bytes.fromhex(r["pwd_salt"]), 200000).hex()
    return secrets.compare_digest(exp, r["pwd_hash"])

# ============ 会话 ============
def create_session(uid, device_id, ip, ua, ttl_seconds=86400):
    import auth
    sid = "s_" + secrets.token_hex(16)
    csrf = secrets.token_hex(24)
    ts = now_iso()
    exp = (datetime.datetime.now(TZ) + datetime.timedelta(seconds=ttl_seconds)).strftime("%Y-%m-%dT%H:%M:%S+08:00")
    c = conn()
    c.execute("""INSERT INTO sessions(session_id,user_id,device_id,ip,user_agent,csrf_token,created_at,last_seen_at,expires_at,revoked)
                 VALUES(?,?,?,?,?,?,?,?,?,0)""",
              (sid, uid, device_id, ip, ua, csrf, ts, ts, exp))
    c.commit(); c.close()
    return auth.sign_session(sid), csrf

def get_session(sid):
    raw = sid.split(".", 1)[0] if sid else ""
    import auth
    if not sid or not auth.verify_session(sid):
        return None
    c = conn(); r = c.execute("SELECT * FROM sessions WHERE session_id=?", (raw,)).fetchone(); c.close()
    if not r: return None
    if r["revoked"]: return None
    if r["expires_at"] and r["expires_at"] < now_iso(): return None
    return dict(r)

def revoke_session(sid):
    c = conn(); c.execute("UPDATE sessions SET revoked=1 WHERE session_id=?", (sid.split(".",1)[0],)); c.commit(); c.close()

def list_user_sessions(uid, current_session_id=""):
    c = conn()
    rows = c.execute("""SELECT session_id,device_id,ip,user_agent,created_at,last_seen_at,expires_at
        FROM sessions WHERE user_id=? AND revoked=0 AND (expires_at IS NULL OR expires_at>=?)
        ORDER BY last_seen_at DESC,created_at DESC""", (uid, now_iso())).fetchall()
    c.close()
    items = []
    for row in rows:
        item = dict(row)
        agent = str(item.pop("user_agent", "") or "")
        if "Mobile" in agent:
            device_name = "移动设备"
        elif "Macintosh" in agent or "Mac OS" in agent:
            device_name = "Mac"
        elif "Windows" in agent:
            device_name = "Windows"
        elif "Linux" in agent:
            device_name = "Linux"
        else:
            device_name = item.get("device_id") or "网页设备"
        item.update({
            "sessionId": item.pop("session_id"),
            "deviceName": device_name,
            "deviceId": item.pop("device_id") or "web",
            "ipAddress": str(item.pop("ip", "") or ""),
            "createdAt": item.pop("created_at"),
            "lastSeenAt": item.pop("last_seen_at"),
            "expiresAt": item.pop("expires_at"),
        })
        item["current"] = item["sessionId"] == current_session_id
        items.append(item)
    return items

def revoke_user_session(uid, session_id, current_session_id=""):
    session_id = str(session_id or "").strip()
    if not session_id:
        return "not_found"
    if session_id == current_session_id:
        return "current_session"
    c = conn()
    row = c.execute("SELECT 1 FROM sessions WHERE user_id=? AND session_id=? AND revoked=0",
                    (uid, session_id)).fetchone()
    if not row:
        c.close(); return "not_found"
    c.execute("UPDATE sessions SET revoked=1 WHERE user_id=? AND session_id=?", (uid, session_id))
    c.commit(); c.close()
    return "ok"

def change_own_password(uid, current_password, new_password, current_session_id=""):
    if not verify_password(uid, str(current_password or "")):
        return "invalid_password"
    new_password = str(new_password or "")
    if len(new_password) < 8:
        return "password_too_short"
    import auth
    pwd_hash, pwd_salt = auth.hash_password(new_password)
    c = conn()
    c.execute("UPDATE users SET pwd_hash=?,pwd_salt=? WHERE user_id=?",
              (pwd_hash, pwd_salt, uid))
    if current_session_id:
        c.execute("UPDATE sessions SET revoked=1 WHERE user_id=? AND session_id<>?",
                  (uid, current_session_id))
    else:
        c.execute("UPDATE sessions SET revoked=1 WHERE user_id=?", (uid,))
    c.commit(); c.close()
    return "ok"

def export_user_data(uid):
    c = conn()
    def rows(table, columns="*"):
        return [dict(row) for row in c.execute(
            f"SELECT {columns} FROM {table} WHERE user_id=?", (uid,)).fetchall()]
    user = c.execute("""SELECT user_id,email,display_name,role,membership_tier,
        membership_expires_at,account_status,created_at FROM users WHERE user_id=?""", (uid,)).fetchone()
    profile = c.execute("SELECT * FROM user_profiles WHERE user_id=?", (uid,)).fetchone()
    payload = {
        "generatedAt": now_iso(),
        "account": dict(user) if user else {},
        "profile": dict(profile) if profile else None,
        "applications": rows("applications"),
        "resumes": rows("resumes", """resume_id,user_id,name,file_name,file_type,file_size,
            content_text,parse_status,selected_template_id,source_resume_id,target_job_id,
            target_company,target_position,variant_kind,is_primary,archived,created_at,updated_at"""),
        "resumeAnalyses": rows("resume_job_analyses"),
        "companyWatches": rows("company_watches"),
        "recommendationPreferences": rows("user_recommendation_preferences"),
        "recommendationMessages": rows("recommendation_messages"),
        "jobFeedback": rows("user_job_feedback"),
        "notificationPreferences": rows("notification_preferences"),
        "privacyPreferences": rows("user_privacy_preferences"),
        "notificationHistory": rows(
            "notification_queue",
            "notification_id,user_id,channel,template_key,subject,status,attempts,available_at,sent_at,created_at"),
    }
    c.close()
    return payload

def delete_own_account(uid, password):
    user = get_user_by_id(uid)
    if not user:
        return "not_found"
    if user.get("role") == "superadmin":
        return "protected_role"
    if not verify_password(uid, str(password or "")):
        return "invalid_password"
    c = conn()
    storage_paths = [row["storage_path"] for row in c.execute(
        "SELECT storage_path FROM resumes WHERE user_id=? AND storage_path IS NOT NULL", (uid,)).fetchall()]
    for table in (
        "job_browse_events", "profile_drafts", "user_profiles", "user_job_matches",
        "applications", "resume_job_analyses", "resumes", "company_watches",
        "user_recommendation_preferences", "recommendation_messages", "user_job_feedback",
        "notification_preferences", "user_privacy_preferences", "notification_queue", "sessions",
    ):
        c.execute(f"DELETE FROM {table} WHERE user_id=?", (uid,))
    c.execute("""UPDATE users SET email=?,display_name='已注销用户',account_status='deleted',
        membership_tier='free',membership_expires_at=NULL,deleted_at=? WHERE user_id=?""",
        (f"deleted+{uid}@local.invalid", now_iso(), uid))
    c.commit(); c.close()
    upload_root = os.path.realpath(config.UPLOAD_DIR)
    for path in storage_paths:
        full = os.path.realpath(str(path or ""))
        if full.startswith(upload_root + os.sep) and os.path.isfile(full):
            try:
                os.remove(full)
            except OSError:
                pass
    return "ok"

# ============ 画像(按 user_id 隔离) ============
REQUIRED_PROFILE_FIELDS = [
    "grad_year","degree","school_ug","major_ug","school_grad","major_grad",
    "experiences","languages","intent_positions","intent_industries","intent_cities",
    "salary_floor","tech_tolerance","accept_sales","accept_travel","accept_onsite",
    "accept_shift","excluded_positions","career_direction","self_intro",
    "graduation_status","actual_graduation_date","expected_graduation_date",
    "graduation_date_source","graduation_date_confidence",
    "graduation_cohort_year","months_since_graduation",
    "work_experience_months","current_employment_status",
    "accepts_internship","accepts_public_sector","accepts_enterprise_roles",
    "accepts_fixed_term_programs",
    "communication_preference","work_style_preference","value_priorities",
    "risk_appetite",
]

PROFILE_PREFERENCE_OPTIONS = {
    "communication_preference": {"高频沟通", "适度沟通", "偏独立"},
    "work_style_preference": {"独立推进", "团队协作", "跨部门协调", "混合"},
    "risk_appetite": {"保守", "平衡", "进取"},
}
PROFILE_VALUE_PRIORITIES = ("收入", "成长", "自由", "稳定")

PROFILE_GRADUATION_STATUSES = {
    "studying": "CURRENT_STUDENT",
    "current_student": "CURRENT_STUDENT",
    "expected": "CURRENT_STUDENT",
    "graduated": "GRADUATED",
    "fresh_graduate": "GRADUATED",
    "previous_graduate": "GRADUATED",
    "unknown": "UNKNOWN",
}


class ProfileValidationError(ValueError):
    def __init__(self, code, message, field=""):
        super().__init__(message)
        self.code = code
        self.message = message
        self.field = field


def normalize_profile_preferences(fields, current=None):
    """Validate confirmed phase-one preferences without inventing defaults."""
    result = dict(fields or {})
    for field, options in PROFILE_PREFERENCE_OPTIONS.items():
        if field not in result:
            continue
        value = result.get(field)
        if value is None or not str(value).strip():
            result[field] = None
            continue
        value = str(value).strip()
        if value not in options:
            raise ProfileValidationError(
                "invalid_profile_preference", f"{field} 的选项无效", field)
        result[field] = value
    if "value_priorities" in result:
        values = result.get("value_priorities")
        if values is None or values == "":
            result["value_priorities"] = None
        else:
            if isinstance(values, str):
                values = [item.strip() for item in re.split(r"[,，、/]+", values) if item.strip()]
            elif isinstance(values, (list, tuple)):
                values = [str(item).strip() for item in values]
            if (not isinstance(values, (list, tuple)) or len(values) != 4
                    or len(set(values)) != 4 or set(values) != set(PROFILE_VALUE_PRIORITIES)):
                raise ProfileValidationError(
                    "invalid_value_priorities",
                    "价值优先级必须完整排序收入、成长、自由、稳定，且不能重复",
                    "value_priorities")
            result["value_priorities"] = list(values)
    return result


def _profile_date(value, field):
    if value is None:
        return None
    if isinstance(value, datetime.datetime):
        raise ProfileValidationError(
            "date_only_required", "毕业日期必须使用 YYYY-MM-DD，不能包含时间", field)
    if isinstance(value, datetime.date):
        return value
    text = str(value).strip()
    if not text:
        raise ProfileValidationError(
            "empty_date", "毕业日期不能为空；如暂不填写，请清除该日期", field)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        raise ProfileValidationError(
            "invalid_date_format", "毕业日期必须使用 YYYY-MM-DD", field)
    try:
        return datetime.date.fromisoformat(text)
    except ValueError:
        raise ProfileValidationError("invalid_date", "毕业日期不是有效日期", field)


def _complete_months(start, end):
    months = (end.year - start.year) * 12 + end.month - start.month
    if end.day < start.day:
        months -= 1
    return max(0, months)


def normalize_profile_graduation(fields, current=None, strict=False,
                                 reference_date=None):
    """Normalize confirmed date-only facts without guessing a graduation date."""
    result = dict(fields or {})
    current = current or {}
    supplied_status = "graduation_status" in result
    raw_status = result.get("graduation_status", current.get("graduation_status", "UNKNOWN"))
    status_key = str(raw_status or "unknown").strip().lower()
    status = PROFILE_GRADUATION_STATUSES.get(status_key)
    if status is None:
        raise ProfileValidationError(
            "invalid_graduation_status",
            "毕业状态仅支持目前在读、已经毕业或暂未填写",
            "graduation_status")

    actual_supplied = "actual_graduation_date" in result
    expected_supplied = "expected_graduation_date" in result
    actual_value = result.get("actual_graduation_date") if actual_supplied else current.get("actual_graduation_date")
    expected_value = result.get("expected_graduation_date") if expected_supplied else current.get("expected_graduation_date")
    actual = _profile_date(actual_value, "actual_graduation_date") if actual_value is not None else None
    expected = _profile_date(expected_value, "expected_graduation_date") if expected_value is not None else None
    today = reference_date or datetime.date.today()

    if (not supplied_status and status == "UNKNOWN"
            and (actual_supplied or expected_supplied)):
        status = "GRADUATED" if actual else "CURRENT_STUDENT" if expected else "UNKNOWN"

    if strict and (supplied_status or actual_supplied or expected_supplied):
        if status == "GRADUATED" and not actual:
            raise ProfileValidationError(
                "actual_graduation_date_required",
                "选择已经毕业后，请填写实际毕业日期",
                "actual_graduation_date")
        if status == "CURRENT_STUDENT" and not expected:
            raise ProfileValidationError(
                "expected_graduation_date_required",
                "选择目前在读后，请填写预计毕业日期",
                "expected_graduation_date")
        if status == "CURRENT_STUDENT" and actual:
            raise ProfileValidationError(
                "graduation_status_conflict",
                "目前在读不能同时填写实际毕业日期；如已毕业，请修改毕业状态",
                "graduation_status")
        if status == "UNKNOWN" and (actual or expected):
            raise ProfileValidationError(
                "graduation_status_conflict",
                "暂未填写状态不能同时保存具体毕业日期",
                "graduation_status")
    if status == "GRADUATED" and actual and actual > today:
        raise ProfileValidationError(
            "future_actual_graduation_date",
            "实际毕业日期不能晚于今天",
            "actual_graduation_date")
    if status == "CURRENT_STUDENT" and expected and expected < today:
        raise ProfileValidationError(
            "past_expected_graduation_date",
            "预计毕业日期不能早于今天；如已毕业，请修改毕业状态",
            "expected_graduation_date")

    effective = actual or expected
    if supplied_status or actual_supplied or expected_supplied:
        result["graduation_status"] = status
        result["actual_graduation_date"] = actual.isoformat() if actual else None
        result["expected_graduation_date"] = expected.isoformat() if expected else None
        result["graduation_date_source"] = "user_confirmed" if effective else None
        result["graduation_date_confidence"] = 1.0 if effective else 0.0
        result["graduation_cohort_year"] = effective.year if effective else None
        result["months_since_graduation"] = (
            _complete_months(actual, today) if actual and actual <= today else None)
        # Keep the legacy score input synchronized with the confirmed effective date.
        if effective:
            result["grad_year"] = effective.year
        elif supplied_status and status == "UNKNOWN":
            result["grad_year"] = None
    return result

def extract_languages_from_text(text):
    """从自我介绍等自由文本中结构化抽取语言能力(雅思/托福/CET/日语等)。

    返回 {语言: "证书描述"} 字典; 无匹配时返回 {}。用于在客户端未显式提交
    languages 时, 仍能从 self_intro 中提取结构化语言信息, 供评分/展示使用。
    """
    if not text or not isinstance(text, str):
        return {}
    out = {}
    # 雅思 IELTS
    m = re.search(r"雅思\s*([0-9]+(?:\.[0-9]+)?)", text)
    if m:
        out["英语"] = (out.get("英语", "") + " 雅思" + m.group(1)).strip()
    # 托福 TOEFL
    m = re.search(r"托福\s*([0-9]+)", text)
    if m:
        out["英语"] = (out.get("英语", "") + " 托福" + m.group(1)).strip()
    # 大学英语四/六级
    for label, pat in (("CET4", r"CET-?4"), ("CET6", r"CET-?6")):
        if re.search(pat, text, re.I):
            out["英语"] = (out.get("英语", "") + " " + label).strip()
    m = re.search(r"英语(?:四级|六级|四六级)", text)
    if m:
        out["英语"] = (out.get("英语", "") + " " + m.group(0)).strip()
    # 日语 JLPT
    m = re.search(r"日语\s*N?[0-9]|JLPT\s*N?[0-9]", text, re.I)
    if m:
        out["日语"] = m.group(0).strip()
    # 清理多余空格
    for k in list(out.keys()):
        out[k] = re.sub(r"\s+", " ", out[k]).strip(" ")
    return {k: v for k, v in out.items() if v}

def upsert_profile(uid, fields):
    """仅更新传入的字段; 其余保持原值。profile_version 自增。所有写入强制绑定 uid。"""
    c = conn(); ts = now_iso()
    # 客户端未显式提交 languages 时, 尝试从 self_intro 结构化抽取
    if "languages" not in fields and fields.get("self_intro"):
        fields = dict(fields)
        fields["languages"] = extract_languages_from_text(fields["self_intro"])
    cur = c.execute("SELECT * FROM user_profiles WHERE user_id=?", (uid,)).fetchone()
    fields = normalize_profile_preferences(fields, current=dict(cur) if cur else None)
    fields = normalize_profile_graduation(
        fields, current=dict(cur) if cur else None, strict=False)
    if cur is None:
        pv = 1
        cols = {"user_id": uid, "profile_version": pv, "preference_version": 1, "updated_at": ts}
        for k in REQUIRED_PROFILE_FIELDS:
            cols[k] = fields.get(k)
        # The graduate-employment extension made this column NOT NULL.  Older
        # profile clients do not send it, so inserting an explicit None would
        # bypass the database default and fail the whole profile save.
        cols["graduation_status"] = cols.get("graduation_status") or "UNKNOWN"
        cols["graduation_date_confidence"] = (
            0.0 if cols.get("graduation_date_confidence") is None
            else cols["graduation_date_confidence"])
        # JSON 字段默认空
        for jk in ("experiences","languages","intent_positions","intent_industries","intent_cities","excluded_positions"):
            if cols.get(jk) is None: cols[jk] = "[]"
        if cols.get("pref_weights") is None: cols["pref_weights"] = "{}"
        keys = list(cols.keys()); ph = ",".join("?"*len(keys))
        c.execute(f"INSERT INTO user_profiles({','.join(keys)}) VALUES({ph})",
                  [json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v for v in cols.values()])
    else:
        pv = cur["profile_version"] + 1
        sets = ["profile_version=?","updated_at=?"]
        vals = [pv, ts]
        for k, v in fields.items():
            if k in REQUIRED_PROFILE_FIELDS or k == "pref_weights":
                if k == "graduation_status":
                    v = v or cur["graduation_status"] or "UNKNOWN"
                sets.append(f"{k}=?")
                vals.append(json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v)
        vals.append(uid)
        c.execute(f"UPDATE user_profiles SET {','.join(sets)} WHERE user_id=?", vals)
    c.commit(); c.close()
    return pv

def get_profile(uid):
    c = conn(); r = c.execute("SELECT * FROM user_profiles WHERE user_id=?", (uid,)).fetchone(); c.close()
    if not r: return None
    d = dict(r)
    for key in ("actual_graduation_date", "expected_graduation_date"):
        value = d.get(key)
        if isinstance(value, (datetime.date, datetime.datetime)):
            d[key] = value.date().isoformat() if isinstance(value, datetime.datetime) else value.isoformat()
    for jk in ("experiences","languages","intent_positions","intent_industries","intent_cities","excluded_positions"):
        d[jk] = json.loads(d[jk] or "[]")
    d["value_priorities"] = json.loads(d.get("value_priorities") or "null")
    d["pref_weights"] = json.loads(d["pref_weights"] or "{}")
    return d


def profile_hash(profile):
    """Stable digest of scoring inputs; metadata/version counters are excluded."""
    if not profile:
        return ""
    payload = {
        key: profile.get(key)
        for key in REQUIRED_PROFILE_FIELDS + ["pref_weights"]
    }
    return hashlib.sha256(json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        default=str,
    ).encode("utf-8")).hexdigest()


def recommendation_input_hash(uid):
    """Digest every persisted input that can change final recommendations."""
    profile = get_profile(uid)
    if not profile:
        return ""
    preferences = get_recommendation_preferences(uid).get("structured") or {}
    resume_text = get_primary_resume_text(uid)
    payload = {
        "profile": profile_hash(profile),
        "preferences": preferences,
        "primary_resume": hashlib.sha256(
            str(resume_text or "").encode("utf-8")).hexdigest(),
        "model_version": config.MODEL_VERSION,
    }
    return hashlib.sha256(json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        default=str,
    ).encode("utf-8")).hexdigest()


def queue_profile_analysis(uid, profile_version):
    digest = recommendation_input_hash(uid)
    if not digest:
        return {"queued": False, "reason": "profile_missing", "profileHash": ""}
    ts = now_iso()
    steps = [{"key": "saved", "label": "资料已保存", "status": "completed"},
             {"key": "matching", "label": "更新岗位匹配", "status": "pending"}]
    c = conn()
    c.execute("""INSERT INTO profile_analysis_jobs(
        user_id,profile_version,profile_hash,status,steps_json,error_code,queued_at,
        started_at,completed_at,updated_at)
        VALUES(?,?,?,'queued',?,NULL,?,NULL,NULL,?)
        ON CONFLICT(user_id) DO UPDATE SET
          profile_version=excluded.profile_version,profile_hash=excluded.profile_hash,status='queued',
          steps_json=excluded.steps_json,error_code=NULL,queued_at=excluded.queued_at,
          started_at=NULL,completed_at=NULL,updated_at=excluded.updated_at
        WHERE profile_analysis_jobs.profile_hash<>excluded.profile_hash""",
        (uid, int(profile_version), digest, json.dumps(steps, ensure_ascii=False), ts, ts))
    changed = c._last_rowcount
    c.commit(); c.close()
    return {"queued": changed > 0, "reason": "queued" if changed > 0 else "unchanged", "profileHash": digest}


def update_profile_analysis(uid, profile_version, status, error_code=None):
    ts = now_iso()
    labels = {
        "queued": ("pending", None, None),
        "running": ("running", ts, None),
        "completed": ("completed", None, ts),
        "failed": ("failed", None, ts),
    }
    step_status, started_at, completed_at = labels[status]
    steps = [{"key": "saved", "label": "资料已保存", "status": "completed"},
             {"key": "matching", "label": "更新岗位匹配", "status": step_status}]
    c = conn()
    c.execute("""UPDATE profile_analysis_jobs SET status=?,steps_json=?,error_code=?,
        started_at=COALESCE(?,started_at),completed_at=?,updated_at=?
        WHERE user_id=? AND profile_version=?""",
        (status, json.dumps(steps, ensure_ascii=False), error_code,
         started_at, completed_at, ts, uid, int(profile_version)))
    changed = c._last_rowcount
    c.commit(); c.close()
    return changed > 0


def get_profile_analysis(uid):
    c = conn()
    row = c.execute("""SELECT profile_version,profile_hash,status,steps_json,error_code,
        queued_at,started_at,completed_at,updated_at
        FROM profile_analysis_jobs WHERE user_id=?""", (uid,)).fetchone()
    c.close()
    if not row:
        return {"status": "idle", "profileVersion": None, "profileHash": "", "steps": [],
                "errorCode": None, "updatedAt": None}
    item = dict(row)
    return {
        "status": item["status"], "profileVersion": item["profile_version"],
        "profileHash": item.get("profile_hash") or "",
        "steps": json.loads(item.get("steps_json") or "[]"),
        "errorCode": item.get("error_code"), "queuedAt": item.get("queued_at"),
        "startedAt": item.get("started_at"),
        "completedAt": item.get("completed_at"), "updatedAt": item.get("updated_at"),
    }


def claim_profile_analysis_job():
    """Atomically claim one queued profile job for the external worker."""
    c = conn()
    postgres = db.database_backend(DB_PATH) == "postgresql"
    try:
        c.begin(immediate=not postgres)
        query = ("SELECT user_id,profile_version,profile_hash FROM profile_analysis_jobs "
                 "WHERE status='queued' ORDER BY queued_at,user_id LIMIT 1")
        if postgres:
            query = ("SELECT user_id,profile_version,profile_hash FROM profile_analysis_jobs "
                     "WHERE status='queued' ORDER BY queued_at,user_id LIMIT 1 FOR UPDATE SKIP LOCKED")
        row = c.execute(query).fetchone()
        if not row:
            c.commit(); c.close()
            return None
        ts = now_iso()
        c.execute("""UPDATE profile_analysis_jobs
            SET status='running',started_at=COALESCE(started_at,?),updated_at=?
            WHERE user_id=? AND profile_version=? AND status='queued'""",
                  (ts, ts, row["user_id"], int(row["profile_version"])))
        if c._last_rowcount != 1:
            c.rollback(); c.close()
            return None
        c.commit()
        return {"user_id": row["user_id"], "profile_version": row["profile_version"],
                "profile_hash": row.get("profile_hash") or ""}
    except Exception:
        c.rollback(); c.close()
        raise


def get_profile_recommendation_preview(uid, limit=40):
    """Return a cheap cached preview; profile reads never run full scoring."""
    rows, _, _, _ = search_completed_recommendations(
        uid, page=1, page_size=max(1, min(int(limit), 40)))
    return [{"job": public_contracts.sanitize_public_subject_fields({
                          "job_id": item["job"].get("job_id"),
                          "company": item["job"].get("company"),
                          "position": item["job"].get("position")}),
             "match": {"overall_score": item["match"].get("overall_score"),
                       "rec_level": item["match"].get("rec_level")}}
            for item in rows]

# ============ VIP 简历管理（按 user_id 隔离） ============
RESUME_MAX_BYTES = 5 * 1024 * 1024
RESUME_MAX_TEXT = 200000
RESUME_TYPES = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt": "text/plain",
    ".md": "text/markdown",
}

RESUME_TEMPLATES = [
    {
        "id": "classic", "name": "经典单栏", "accent": "ink", "density": "balanced",
        "description": "信息层级最稳定，适合大多数校招、职能与综合岗位。",
        "recommendedFor": ["管培生", "职能", "咨询", "金融"],
        "sections": ["基本信息", "教育背景", "实习经历", "项目经历", "技能与证书"],
    },
    {
        "id": "product", "name": "产品与运营", "accent": "teal", "density": "story",
        "description": "突出用户问题、方案、协作范围和量化结果。",
        "recommendedFor": ["产品经理", "产品运营", "市场运营", "增长"],
        "sections": ["职业摘要", "核心能力", "产品/运营经历", "项目与作品", "教育背景"],
    },
    {
        "id": "technical", "name": "技术工程", "accent": "violet", "density": "evidence",
        "description": "把技术栈、项目责任、性能指标与工程结果放在首屏。",
        "recommendedFor": ["开发工程师", "算法", "数据", "测试", "研发"],
        "sections": ["技术摘要", "技术栈", "项目经历", "实习/工作经历", "教育与开源成果"],
    },
    {
        "id": "research", "name": "研究与分析", "accent": "amber", "density": "academic",
        "description": "优先呈现研究问题、方法、数据与结论，适合研究型岗位。",
        "recommendedFor": ["研究员", "分析师", "投研", "量化", "行业研究"],
        "sections": ["研究方向", "教育背景", "研究/论文", "分析项目", "工具与语言"],
    },
]


def get_resume_templates():
    return [dict(template) for template in RESUME_TEMPLATES]


def _resume_public(row):
    if not row:
        return None
    out = dict(row)
    out.pop("storage_path", None)
    out.pop("user_id", None)
    out["is_primary"] = bool(out.get("is_primary"))
    out["archived"] = bool(out.get("archived"))
    out["has_text"] = bool(str(out.get("content_text") or "").strip())
    out["text_length"] = len(str(out.get("content_text") or ""))
    # 列表不返回大段隐私正文，详情接口才显式返回。
    out.pop("content_text", None)
    return out


def list_resumes(uid, include_archived=False):
    c = conn()
    rows = c.execute(
        "SELECT * FROM resumes WHERE user_id=?" + ("" if include_archived else " AND archived=0")
        + " ORDER BY is_primary DESC,updated_at DESC", (uid,)
    ).fetchall()
    c.close()
    return [_resume_public(row) for row in rows]


def get_resume(uid, resume_id, include_text=False):
    c = conn()
    row = c.execute("SELECT * FROM resumes WHERE user_id=? AND resume_id=?", (uid, resume_id)).fetchone()
    c.close()
    if not row:
        return None
    out = _resume_public(row)
    if include_text:
        out["content_text"] = row["content_text"] or ""
    return out


def get_primary_resume_text(uid):
    """只在当前用户的评分流程内部读取主简历正文，不经列表或画像 API 返回。"""
    c = conn()
    row = c.execute("""SELECT content_text FROM resumes
        WHERE user_id=? AND archived=0 AND is_primary=1 AND parse_status='ready'
        ORDER BY updated_at DESC LIMIT 1""", (uid,)).fetchone()
    c.close()
    return str(row["content_text"] or "") if row else ""


def _extract_docx_text(data):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            xml = archive.read("word/document.xml")
        root = ET.fromstring(xml)
        namespace = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        paragraphs = []
        for paragraph in root.iter(namespace + "p"):
            line = "".join(node.text or "" for node in paragraph.iter(namespace + "t")).strip()
            if line:
                paragraphs.append(line)
        return "\n".join(paragraphs)[:RESUME_MAX_TEXT]
    except Exception:
        return ""


def _decode_resume_file(file_name, encoded):
    safe_name = os.path.basename(str(file_name or "").strip())[:160]
    extension = os.path.splitext(safe_name)[1].lower()
    if extension not in RESUME_TYPES:
        return "unsupported_type", None
    try:
        data = base64.b64decode(str(encoded or ""), validate=True)
    except (ValueError, binascii.Error):
        return "invalid_file", None
    if not data or len(data) > RESUME_MAX_BYTES:
        return ("file_too_large" if len(data) > RESUME_MAX_BYTES else "invalid_file"), None
    if extension == ".pdf" and not data.startswith(b"%PDF-"):
        return "invalid_file", None
    if extension == ".docx" and not data.startswith(b"PK"):
        return "invalid_file", None
    if extension in (".txt", ".md"):
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            try: text = data.decode("gb18030")
            except UnicodeDecodeError: return "invalid_file", None
    elif extension == ".docx":
        text = _extract_docx_text(data)
    else:
        # 纯标准库服务端不对 PDF 做不可靠的文字猜测。
        text = ""
    return "ok", {"safe_name": safe_name, "extension": extension, "mime": RESUME_TYPES[extension],
                  "data": data, "text": text[:RESUME_MAX_TEXT]}


def create_resume(uid, name, file_name, encoded, content_text="", selected_template_id="classic"):
    c = conn()
    active_count = c.execute("SELECT COUNT(*) FROM resumes WHERE user_id=? AND archived=0", (uid,)).fetchone()[0]
    c.close()
    if active_count >= 10:
        return "resume_limit", None
    status, decoded = _decode_resume_file(file_name, encoded)
    if status != "ok":
        return status, None
    explicit_text = str(content_text or "").strip()[:RESUME_MAX_TEXT]
    extracted_text = explicit_text or decoded["text"]
    parse_status = "ready" if extracted_text else "needs_text"
    resume_id = "cv_" + secrets.token_hex(14)
    user_dir = os.path.join(config.UPLOAD_DIR, "resumes", uid)
    os.makedirs(user_dir, mode=0o700, exist_ok=True)
    storage_path = os.path.join(user_dir, resume_id + decoded["extension"])
    temporary = storage_path + ".tmp"
    with open(temporary, "wb") as handle:
        handle.write(decoded["data"])
    os.replace(temporary, storage_path)
    try: os.chmod(storage_path, 0o600)
    except OSError: pass
    c = conn(); ts = now_iso()
    has_primary = c.execute("SELECT 1 FROM resumes WHERE user_id=? AND archived=0 AND is_primary=1", (uid,)).fetchone()
    template_ids = {item["id"] for item in RESUME_TEMPLATES}
    template_id = selected_template_id if selected_template_id in template_ids else "classic"
    c.execute("""INSERT INTO resumes(resume_id,user_id,name,file_name,file_type,file_size,storage_path,
        content_text,parse_status,selected_template_id,is_primary,archived,created_at,updated_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,0,?,?)""",
        (resume_id, uid, str(name or "").strip()[:80] or os.path.splitext(decoded["safe_name"])[0],
         decoded["safe_name"], decoded["mime"], len(decoded["data"]), storage_path,
         extracted_text, parse_status, template_id, 0 if has_primary else 1, ts, ts))
    c.commit(); c.close()
    return "ok", get_resume(uid, resume_id, include_text=True)


def update_resume(uid, resume_id, fields):
    current = get_resume(uid, resume_id, include_text=True)
    if not current:
        return "not_found", None
    allowed = []
    values = []
    if "name" in fields:
        name = str(fields.get("name") or "").strip()[:80]
        if not name: return "invalid_name", None
        allowed.append("name=?"); values.append(name)
    if "contentText" in fields:
        content = str(fields.get("contentText") or "").strip()[:RESUME_MAX_TEXT]
        allowed += ["content_text=?", "parse_status=?"]
        values += [content, "ready" if content else "needs_text"]
    if "selectedTemplateId" in fields:
        template_id = str(fields.get("selectedTemplateId") or "")
        if template_id not in {item["id"] for item in RESUME_TEMPLATES}:
            return "invalid_template", None
        allowed.append("selected_template_id=?"); values.append(template_id)
    if "archived" in fields:
        allowed.append("archived=?"); values.append(1 if fields.get("archived") else 0)
    c = conn()
    if fields.get("isPrimary"):
        c.execute("UPDATE resumes SET is_primary=0 WHERE user_id=?", (uid,))
        allowed.append("is_primary=1")
    if not allowed:
        c.close(); return "empty", current
    allowed.append("updated_at=?"); values.append(now_iso())
    values += [uid, resume_id]
    c.execute("UPDATE resumes SET " + ",".join(allowed) + " WHERE user_id=? AND resume_id=?", values)
    # 归档主简历后，自动选择最新的未归档简历，避免帐号无主版本。
    if fields.get("archived") and current.get("is_primary"):
        fallback = c.execute("SELECT resume_id FROM resumes WHERE user_id=? AND archived=0 ORDER BY updated_at DESC LIMIT 1", (uid,)).fetchone()
        if fallback:
            c.execute("UPDATE resumes SET is_primary=1 WHERE user_id=? AND resume_id=?", (uid, fallback["resume_id"]))
    c.commit(); c.close()
    return "ok", get_resume(uid, resume_id, include_text=True)


def create_resume_variant(uid, source_resume_id, job_id, name="", selected_template_id=""):
    """Create an editable company/job-specific copy without modifying the base CV.

    The copy contains only facts already present in the user's source resume.  The
    analysis can recommend edits, but this operation never invents or auto-applies
    claims to the document.
    """
    source = get_resume(uid, source_resume_id, include_text=True)
    if not source or source.get("archived"):
        return "resume_not_found", None
    text = str(source.get("content_text") or "").strip()
    if len(text) < 20:
        return "resume_text_required", None
    job = get_job_opportunity_target(str(job_id or "")) or get_opening_target(str(job_id or ""))
    if not job:
        return "job_not_found", None
    position = str(job.get("position") or "").strip()
    if not position or position == "具体岗位未公开":
        return "job_not_specific", None
    c = conn()
    active_count = c.execute("SELECT COUNT(*) FROM resumes WHERE user_id=? AND archived=0", (uid,)).fetchone()[0]
    if active_count >= 10:
        c.close()
        return "resume_limit", None
    template_ids = {item["id"] for item in RESUME_TEMPLATES}
    recommended = _resume_template_for(job)
    template_id = selected_template_id if selected_template_id in template_ids else recommended
    company = str(job.get("company") or "企业未公开").strip()
    resume_id = "cv_" + secrets.token_hex(14)
    ts = now_iso()
    variant_name = str(name or "").strip()[:80] or f"{company}·{position}定制版"
    c.execute("""INSERT INTO resumes(
        resume_id,user_id,name,file_name,file_type,file_size,storage_path,content_text,parse_status,
        selected_template_id,source_resume_id,target_job_id,target_company,target_position,variant_kind,
        is_primary,archived,created_at,updated_at)
        VALUES(?,?,?,?,?,?,NULL,?,?,?,?,?,?,?,'targeted',0,0,?,?)""",
        (resume_id, uid, variant_name, "在线创建", "text/plain", 0, text, "ready",
         template_id, source_resume_id, str(job_id), company, position, ts, ts))
    c.commit(); c.close()
    return "ok", get_resume(uid, resume_id, include_text=True)


_RESUME_SKILLS = (
    "Python", "Java", "JavaScript", "TypeScript", "SQL", "Excel", "Tableau", "Power BI", "Figma",
    "Axure", "Photoshop", "PPT", "数据分析", "用户研究", "需求分析", "竞品分析", "产品设计", "项目管理",
    "运营", "增长", "市场", "销售", "供应链", "财务", "审计", "咨询", "英语", "日语", "机器学习",
    "深度学习", "大模型", "算法", "前端", "后端", "测试", "云计算", "嵌入式", "半导体", "量化", "投研",
)

_RESUME_SKILL_ALIASES = (
    ("PPT", ("powerpoint", "slide deck", "presentation deck")),
    ("Excel", ("excel", "spreadsheet model")),
    ("英语", ("english",)),
    ("数据分析", ("data analysis", "analyzing data", "analytics")),
    ("沟通表达", ("communication skills", "verbal and written", "communicate complex")),
    ("逻辑分析", ("logical reasoning", "problem solving", "problem-solving")),
    ("组织与独立推进", ("organization capabilities", "initiate tasks independently", "autonomous work environment")),
    ("时间管理", ("time management",)),
    ("研究与访谈", ("research", "interviews")),
    ("出差适应", ("ability to travel", "willingness to travel")),
)


def resume_required_skills(requirement_text):
    """Map explicit Chinese/English JD wording to stable Chinese capability labels."""
    text = str(requirement_text or "").lower()
    result = []
    for skill in _RESUME_SKILLS:
        if skill.lower() in text and skill not in result:
            result.append(skill)
    for label, aliases in _RESUME_SKILL_ALIASES:
        if any(alias in text for alias in aliases) and label not in result:
            result.append(label)
    return result


def resume_has_skill(skill, resume_text):
    text = str(resume_text or "").lower()
    if str(skill or "").lower() in text:
        return True
    aliases = next((values for label, values in _RESUME_SKILL_ALIASES if label == skill), ())
    return any(alias in text for alias in aliases)


def _resume_template_for(job):
    text = " ".join(str(job.get(key) or "") for key in ("position", "industry", "requirements")).lower()
    if any(token in text for token in ("产品", "运营", "市场", "增长", "product", "operation")):
        return "product"
    if any(token in text for token in ("工程师", "开发", "算法", "研发", "数据", "测试", "java", "python")):
        return "technical"
    if any(token in text for token in ("研究", "分析师", "投研", "量化", "research")):
        return "research"
    return "classic"


def analyze_resume_for_job(uid, resume_id, job_id):
    resume = get_resume(uid, resume_id, include_text=True)
    if not resume or resume.get("archived"):
        return "resume_not_found", None
    text = str(resume.get("content_text") or "").strip()
    if len(text) < 80:
        return "resume_text_required", None
    job = get_job_opportunity_target(job_id) or get_opening_target(job_id)
    if not job:
        return "job_not_found", None
    requirement_text = " ".join(str(job.get(key) or "") for key in ("position", "requirements", "batch"))
    required = resume_required_skills(requirement_text)
    # 岗位详情稀疏时仍只使用岗位名中可见的词，不添写通用能力。
    if not required:
        for token in re.findall(r"[A-Za-z][A-Za-z0-9+#.]{1,20}|[\u4e00-\u9fff]{2,6}", str(job.get("position") or "")):
            if token not in required:
                required.append(token)
    covered = [skill for skill in required if resume_has_skill(skill, text)]
    missing = [skill for skill in required if not resume_has_skill(skill, text)]
    coverage = round(100 * len(covered) / len(required)) if required else None
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    quantified = [line for line in lines if re.search(r"\d+(?:\.\d+)?\s*(?:%|万|亿|人|次|个|天|周|月|年)", line)]
    action_lines = [line for line in lines if any(word in line for word in ("负责", "主导", "推动", "设计", "搭建", "分析", "优化", "交付"))]
    section_rules = (
        ("education", "教育背景", r"教育|学历|院校|大学|学院|硕士|本科|博士"),
        ("experience", "实习 / 工作经历", r"实习|工作经历|任职|公司|部门"),
        ("projects", "项目经历", r"项目|课题|研究经历|作品"),
        ("skills", "技能与语言", r"技能|专业能力|语言|证书|英语|软件"),
    )
    section_coverage = [
        {"key": key, "label": label, "present": bool(re.search(pattern, text, re.I))}
        for key, label, pattern in section_rules
    ]
    present_sections = sum(1 for item in section_coverage if item["present"])
    structure_score = round(100 * present_sections / len(section_coverage))
    evidence_score = min(100, len(quantified) * 18 + len(action_lines) * 10)
    alignment_score = coverage if coverage is not None else 0
    readiness_score = round(alignment_score * .45 + evidence_score * .35 + structure_score * .20)
    requirement_confidence = ("high" if len(requirement_text) >= 180 and len(required) >= 5
                              else "medium" if len(requirement_text) >= 60 and len(required) >= 2
                              else "low")
    confidence_label = {"high": "岗位要求较完整", "medium": "岗位要求可用于初步定制", "low": "岗位信息较少，结论偏保守"}[requirement_confidence]
    # 信息稀疏时即使命中全部可见词，也不能给出看似精确的高准备度。
    if requirement_confidence == "low":
        readiness_score = min(readiness_score, 72)
    elif requirement_confidence == "medium":
        readiness_score = min(readiness_score, 88)
    suggestions = []
    if missing:
        suggestions.append({"priority": "high", "section": "岗位关键词",
                            "issue": "岗位信息中出现，但简历正文未找到：" + "、".join(missing[:6]),
                            "suggestion": "只在你确实做过的经历中补充这些关键词，并紧跟具体任务和结果；不要为了命中而虚构。"})
    if len(quantified) < 2:
        suggestions.append({"priority": "high", "section": "经历成果",
                            "issue": "可量化结果偏少",
                            "suggestion": "优先把 2–3 条最相关经历改成‘场景—动作—结果’，补充规模、效率、转化或排名等可核实数据。"})
    if len(action_lines) < 2:
        suggestions.append({"priority": "medium", "section": "责任表达",
                            "issue": "个人贡献不够突出",
                            "suggestion": "每条经历以‘主导/搭建/分析/优化’等动作开头，明确你本人的范围，不只写团队做了什么。"})
    missing_sections = [item["label"] for item in section_coverage if not item["present"]]
    if missing_sections:
        suggestions.append({"priority": "medium", "section": "简历结构",
                            "issue": "未识别到完整栏目：" + "、".join(missing_sections),
                            "suggestion": "用清晰栏目标题补齐真实信息；没有相关经历时可合并栏目，但不要虚构内容。"})
    rewrite_plan = []
    if missing:
        rewrite_plan.append({"step": 1, "title": "核对岗位硬要求",
            "targetSection": "技能 / 最相关经历", "evidenceRequired": "仅补充你真实使用过的技能、任务与场景",
            "reason": "当前未在简历中找到：" + "、".join(missing[:5])})
    if len(quantified) < 2:
        rewrite_plan.append({"step": len(rewrite_plan) + 1, "title": "补足可验证成果",
            "targetSection": "实习 / 项目经历", "evidenceRequired": "规模、效率、转化、覆盖人数或交付周期",
            "reason": f"当前只识别到 {len(quantified)} 条量化结果"})
    if len(action_lines) < 2:
        rewrite_plan.append({"step": len(rewrite_plan) + 1, "title": "明确个人贡献",
            "targetSection": "经历要点首句", "evidenceRequired": "你的动作、负责范围与协作对象",
            "reason": f"当前只识别到 {len(action_lines)} 条明确动作表达"})
    if missing_sections:
        rewrite_plan.append({"step": len(rewrite_plan) + 1, "title": "整理阅读结构",
            "targetSection": "、".join(missing_sections), "evidenceRequired": "只整理已有事实，不补写未知经历",
            "reason": "招聘者无法快速定位这些关键信息"})
    if not rewrite_plan:
        rewrite_plan.append({"step": 1, "title": "进行岗位定向精简",
            "targetSection": "摘要与经历排序", "evidenceRequired": "保留与该岗位最相关且可核实的事实",
            "reason": "核心要求已有覆盖，下一步应提高首屏信息密度"})
    template_id = _resume_template_for(job)
    template = next(item for item in RESUME_TEMPLATES if item["id"] == template_id)
    position_text = str(job.get("position") or "")
    role_persona = {
        "headline": f"{position_text}更看重“要求命中 + 可验证成果 + 清晰个人贡献”",
        "signals": [
            f"岗位已识别 {len(required)} 项可检索要求，优先覆盖最关键的 3–5 项",
            f"简历当前有 {len(quantified)} 条量化结果、{len(action_lines)} 条明确个人动作",
            confidence_label,
        ],
        "basis": "只使用已收录的岗位名称、官网要求与当前简历正文，不推测招聘者未公开偏好。",
    }
    knowledge_plan = []
    for skill in required[:10]:
        present = skill in covered
        knowledge_plan.append({
            "name": skill,
            "status": "covered" if present else "gap",
            "action": (
                "保留最能证明该能力的一条经历，并补充使用场景和结果。"
                if present else
                "先核对是否真实掌握；未掌握则学习并完成独立练习，不能只把词写进简历。"
            ),
        })
    evidence_matrix = []
    for skill in required[:8]:
        matched_line = next((line for line in lines if resume_has_skill(skill, line)), "")
        evidence_matrix.append({
            "requirement": skill,
            "resumeEvidence": matched_line[:180] if matched_line else "当前简历未找到直接证据",
            "status": "covered" if matched_line else "missing",
            "nextAction": (
                "压缩为场景—个人动作—量化结果，并保留可核验材料。"
                if matched_line else
                "仅在确实做过时补充；否则先完成课程练习或独立项目再写。"
            ),
        })
    project_tracks = {
        "product": {
            "title": f"{position_text}需求洞察与方案验证项目",
            "goal": "从真实用户问题出发，完成研究、方案、原型与验证闭环。",
            "deliverables": ["访谈或公开评论证据", "问题与优先级判断", "可交互原型", "指标设计与复盘"],
        },
        "technical": {
            "title": f"{position_text}可复现工程项目",
            "goal": "围绕岗位技术要求完成可运行、可测试、可解释的独立实现。",
            "deliverables": ["需求与架构说明", "本人独立代码提交", "测试与性能结果", "部署演示与复盘"],
        },
        "research": {
            "title": f"{position_text}公开数据研究项目",
            "goal": "用可追溯数据完成问题定义、方法、分析与结论验证。",
            "deliverables": ["数据来源与口径", "分析代码或工作底稿", "关键图表", "局限与结论"],
        },
        "classic": {
            "title": f"{position_text}岗位情境实战项目",
            "goal": "选择一个真实业务情境，证明岗位需要的分析、协作与交付能力。",
            "deliverables": ["问题背景", "个人负责范围", "过程材料", "结果与复盘"],
        },
    }
    practice_project = dict(project_tracks[template_id])
    practice_project["integrityRule"] = (
        "可以学习和复现开源项目，但必须注明原作者与许可证，保留自己的分支、提交记录和改造说明；"
        "不得把他人项目、经历或结果冒充为本人所有。"
    )
    experience_plan = [
        "先把与目标岗位最相关的实习、课程或项目放到首屏；无关经历压缩，不为凑匹配度虚构内容。",
        "每条重点经历写清业务场景、本人动作、协作范围、量化结果和可核验材料。",
        "缺少直接经历时，先完成独立训练项目并保留过程证据，再将真实产出写入定制版简历。",
    ]
    result = {
        "analysisMode": "grounded_keyword_comparison",
        "job": {"jobId": job_id, "company": job.get("company") or "", "position": job.get("position") or ""},
        "resume": {"resumeId": resume_id, "name": resume.get("name") or ""},
        "keywordCoverage": coverage,
        "coveredKeywords": covered[:12], "missingKeywords": missing[:12],
        "evidence": {"quantifiedLines": len(quantified), "actionLines": len(action_lines), "textLength": len(text)},
        "readinessScore": readiness_score,
        "dimensions": {
            "alignment": {"score": alignment_score, "label": "岗位要求覆盖", "detail": f"命中 {len(covered)} / {len(required)} 个已识别要求" if required else "岗位信息不足，未计算关键词覆盖"},
            "evidence": {"score": evidence_score, "label": "成果证据强度", "detail": f"{len(quantified)} 条量化结果 · {len(action_lines)} 条明确动作"},
            "structure": {"score": structure_score, "label": "结构完整度", "detail": f"识别到 {present_sections} / {len(section_coverage)} 个核心栏目"},
        },
        "sectionCoverage": section_coverage,
        "requirementConfidence": {"level": requirement_confidence, "label": confidence_label},
        "rewritePlan": rewrite_plan,
        "rolePersona": role_persona,
        "knowledgePlan": knowledge_plan,
        "evidenceMatrix": evidence_matrix,
        "experiencePlan": experience_plan,
        "practiceProject": practice_project,
        "suggestions": suggestions,
        "recommendedTemplate": template,
        "disclaimer": "建议仅比较当前简历正文与该岗位已收录信息；未收录的岗位要求不做推断。",
    }
    signature = hashlib.sha256((str(job.get("job_version") or 1) + "\0" + requirement_text + "\0" + text).encode("utf-8")).hexdigest()[:24]
    analysis_id = "ra_" + hashlib.sha256((uid + "\0" + resume_id + "\0" + job_id + "\0" + signature).encode()).hexdigest()[:28]
    c = conn(); ts = now_iso()
    c.execute("""INSERT INTO resume_job_analyses(analysis_id,user_id,resume_id,job_id,job_signature,result_json,created_at)
                 VALUES(?,?,?,?,?,?,?)
                 ON CONFLICT(analysis_id) DO UPDATE SET
                   user_id=excluded.user_id,resume_id=excluded.resume_id,
                   job_id=excluded.job_id,job_signature=excluded.job_signature,
                   result_json=excluded.result_json,created_at=excluded.created_at""",
              (analysis_id, uid, resume_id, job_id, signature, json.dumps(result, ensure_ascii=False), ts))
    c.commit(); c.close()
    result["analysisId"] = analysis_id
    result["createdAt"] = ts
    return "ok", result


def extract_resume_profile_proposal(uid, resume_id):
    """Extract reviewable candidates from one user's resume without writing profile facts."""
    resume = get_resume(uid, resume_id, include_text=True)
    if not resume or resume.get("archived"):
        return "resume_not_found", None
    text = str(resume.get("content_text") or "").strip()
    if len(text) < 40:
        return "resume_text_required", None
    current = get_profile(uid) or {}
    lines = [re.sub(r"\s+", " ", line).strip() for line in text.splitlines()
             if line.strip()]
    items = []
    structured = {}

    def add(field, label, value, evidence, confidence=0.9, category="profile",
            write_field=True):
        if value in (None, "", [], {}):
            return
        target = field if write_field else None
        existing = current.get(field) if target else None
        if field == "graduation_status" and existing == "UNKNOWN":
            existing = None
        items.append({
            "field": field, "writeField": target, "label": label,
            "value": value, "source": "resume_extracted",
            "evidence": str(evidence or "")[:160],
            "confidence": round(float(confidence), 2),
            "conflictsWithExisting": bool(existing),
            "defaultSelected": bool(target and not existing),
            "category": category,
        })
        if target:
            structured[target] = value

    first_line = lines[0] if lines else ""
    if re.fullmatch(r"[\u4e00-\u9fff·]{2,12}|[A-Za-z][A-Za-z .'-]{1,40}", first_line):
        add("name", "姓名", first_line, first_line, 0.78, "identity", write_field=False)
    degree_match = re.search(r"(?<!非)(博士|硕士|本科|大专)(?:研究生|学历|毕业)?", text)
    if degree_match:
        add("degree", "最高学历", degree_match.group(1), degree_match.group(0), 0.92, "education")
    schools = list(dict.fromkeys(re.findall(
        r"[\u4e00-\u9fffA-Za-z·]{2,30}(?:大学|学院)", text)))
    if schools:
        school_field = "school_grad" if degree_match and degree_match.group(1) in ("硕士", "博士") else "school_ug"
        add(school_field, "院校", schools[0], schools[0], 0.88, "education")
    major_match = re.search(r"(?:专业|主修)[：:\s]*([^\n，,；;]{2,30})", text)
    if major_match:
        major_field = "major_grad" if degree_match and degree_match.group(1) in ("硕士", "博士") else "major_ug"
        add(major_field, "专业", major_match.group(1).strip(), major_match.group(0), 0.88, "education")

    expected = re.search(
        r"(?:预计|预期|计划)(?:于)?[：:\s]*(20\d{2}[-/.年]\d{1,2}[-/.月]\d{1,2}日?)\s*毕业", text)
    actual = re.search(
        r"(?:实际(?:毕业日期)?|已于|毕业日期)[：:\s]*(20\d{2}[-/.年]\d{1,2}[-/.月]\d{1,2}日?)", text)
    def iso_date(value):
        cleaned = str(value).replace("年", "-").replace("月", "-").replace("日", "")
        cleaned = cleaned.replace("/", ".").replace(".", "-")
        try:
            return datetime.date.fromisoformat(cleaned).isoformat()
        except ValueError:
            return ""
    if actual and iso_date(actual.group(1)):
        actual_date = iso_date(actual.group(1))
        add("graduation_status", "毕业状态", "graduated", actual.group(0), 0.96, "education")
        add("actual_graduation_date", "实际毕业日期", actual_date, actual.group(0), 0.96, "education")
    elif expected and iso_date(expected.group(1)):
        expected_date = iso_date(expected.group(1))
        add("graduation_status", "毕业状态", "studying", expected.group(0), 0.96, "education")
        add("expected_graduation_date", "预计毕业日期", expected_date, expected.group(0), 0.96, "education")

    language_values = extract_languages_from_text(text)
    if language_values:
        add("languages", "语言能力", language_values,
            next((line for line in lines if re.search(r"雅思|托福|CET|英语|日语|JLPT", line, re.I)), ""),
            0.92, "language")
    skills = [skill for skill in _RESUME_SKILLS if resume_has_skill(skill, text)]
    if skills:
        add("skills", "技能", skills[:20], "、".join(skills[:8]), 0.86,
            "skills", write_field=False)
    certificates = list(dict.fromkeys(re.findall(
        r"CET-?[46]|雅思\s*\d(?:\.\d)?|托福\s*\d{2,3}|JLPT\s*N?[1-5]|"
        r"(?:CPA|CFA|ACCA|PMP)|[\u4e00-\u9fff]{2,16}(?:资格证|证书)", text, re.I)))
    if certificates:
        add("certificates", "证书", certificates[:12], "、".join(certificates[:6]),
            0.88, "certificates", write_field=False)

    experience_lines = [line for line in lines if re.search(
        r"实习|工作经历|项目|课题|研究经历|负责|主导|推动|设计|搭建|分析|优化|交付", line)]
    if experience_lines:
        add("experiences", "经历与项目", experience_lines[:12],
            experience_lines[0], 0.82, "experience")
    target_match = re.search(r"(?:求职意向|目标岗位|期望职位)[：:\s]*([^\n；;]{2,80})", text)
    if target_match:
        targets = [value.strip() for value in re.split(r"[/、,，|｜]", target_match.group(1))
                   if value.strip()]
        add("intent_positions", "目标岗位线索", targets[:6], target_match.group(0),
            0.9, "preference")
    location_match = re.search(r"(?:意向城市|期望地点|工作地点)[：:\s]*([^\n；;]{2,80})", text)
    if location_match:
        locations = [value.strip() for value in re.split(r"[/、,，|｜]", location_match.group(1))
                     if value.strip()]
        add("intent_cities", "工作地点线索", locations[:8], location_match.group(0),
            0.88, "preference")

    if not items:
        return "no_extractable_fields", None
    draft_id = "pd_" + secrets.token_hex(16)
    save_profile_draft(
        uid, draft_id, "resume_extraction",
        "resume=" + resume_id + " extracted_fields=" + str(len(items)), structured)
    return "ok", {
        "draftId": draft_id, "resumeId": resume_id,
        "analysisMode": "grounded_resume_extraction",
        "items": items,
        "disclaimer": "仅提取简历原文中的候选值；未确认前不会写入画像，也不会覆盖已有字段。",
    }

# ============ 画像草稿(验收 #四) ============
def save_profile_draft(uid, draft_id, mode, raw_summary, structured):
    """仅持久化 AI 草稿, 绝不写入正式 user_profiles。raw_summary 为截断摘要, 不存敏感全文。"""
    c = conn(); ts = now_iso()
    c.execute("""INSERT INTO profile_drafts(draft_id,user_id,created_at,mode,raw_summary,structured,status)
                 VALUES(?,?,?,?,?,?, 'drafted')""",
              (draft_id, uid, ts, mode, raw_summary, json.dumps(structured, ensure_ascii=False)))
    c.commit(); c.close()

def get_profile_draft(draft_id, uid=None):
    """按 draft_id 读取草稿; 若给定 uid 则校验归属(防跨用户读取, 验收 #四.6)。
    返回 dict 或 None。跨用户访问返回特殊哨兵 'FORBIDDEN'。"""
    c = conn()
    r = c.execute("SELECT * FROM profile_drafts WHERE draft_id=?", (draft_id,)).fetchone()
    c.close()
    if not r: return None
    d = dict(r)
    if uid is not None and d["user_id"] != uid:
        return "FORBIDDEN"
    return d

def confirm_profile_draft(draft_id, uid, confirmed_fields):
    """仅把用户逐项确认的字段写入正式 user_profiles(验收 #四.4/#四.5)。
    返回 ('ok', profile_version) / ('forbidden', None) / ('notfound', None)。
    关键: confirmed_fields 必须是用户显式确认的子集, 绝不接受“整份 raw form 顶替确认”。
    """
    d = get_profile_draft(draft_id, uid)
    if d == "FORBIDDEN":
        return ("forbidden", None)
    if d is None:
        return ("notfound", None)
    # 仅接受结构化草稿中确实存在的字段, 防止越权写入未知字段
    structured = json.loads(d["structured"] or "{}")
    allowed = set(structured.keys())
    # 仅接受草稿中确实存在的字段, 且必须是真实画像字段(防越权写入未知字段, 验收 #四.4)
    safe = {k: v for k, v in confirmed_fields.items()
            if (k in allowed) and (k in REQUIRED_PROFILE_FIELDS or k == "pref_weights")}
    if not safe:
        return ("empty", None)
    pv = upsert_profile(uid, safe)
    c = conn()
    c.execute("UPDATE profile_drafts SET status='confirmed' WHERE draft_id=?", (draft_id,))
    c.commit(); c.close()
    return ("ok", pv)

def cancel_profile_draft(draft_id, uid):
    """用户取消草稿(验收 #四.3)。仅作者可操作。"""
    d = get_profile_draft(draft_id, uid)
    if d == "FORBIDDEN":
        return "forbidden"
    if d is None:
        return "notfound"
    c = conn()
    c.execute("UPDATE profile_drafts SET status='cancelled' WHERE draft_id=?", (draft_id,))
    c.commit(); c.close()
    return "ok"

# ============ 客户端同步上传(验收 #一.4/#一.7) ============
def use_nonce(nonce, exp_at):
    """写入 nonce; 已存在(重放)则返回 False。exp_at 之前的过期项一并清理。"""
    c = conn()
    try:
        c.execute("INSERT INTO sync_nonces(nonce, exp_at) VALUES(?,?)", (nonce, exp_at))
        c.commit()
        ok = True
    except Exception:
        ok = False
    # 清理过期 nonce(轻量)
    try:
        c.execute("DELETE FROM sync_nonces WHERE exp_at < ?", (now_iso(),))
        c.commit()
    except Exception:
        pass
    c.close()
    return ok


def sync_client_secret_hash(secret):
    return hashlib.sha256(str(secret or "").encode("utf-8")).hexdigest()


def get_sync_client(client_id):
    c = conn()
    row = c.execute(
        "SELECT * FROM sync_clients WHERE client_id=?",
        (str(client_id or ""),),
    ).fetchone()
    c.close()
    return dict(row) if row else None


def ensure_sync_client(client_id, client_name, operator_name, secret_hash,
                       allow_shared_secret=False):
    """Register/configure one authenticated client without storing its secret."""
    c = conn()
    ts = now_iso()
    try:
        c.execute("BEGIN IMMEDIATE")
        c.advisory_xact_lock("sync_client", client_id)
        row = c.execute(
            "SELECT * FROM sync_clients WHERE client_id=?", (client_id,)
        ).fetchone()
        if row and row["status"] == "REVOKED":
            c.rollback()
            return None
        if row:
            c.execute(
                """UPDATE sync_clients
                      SET client_name=?,operator_name=?,secret_hash=?,
                          last_seen_at=?
                    WHERE client_id=?""",
                (client_name, operator_name, secret_hash, ts, client_id),
            )
        else:
            shared = c.execute(
                """SELECT client_id FROM sync_clients
                    WHERE secret_hash=? AND status='ACTIVE' AND client_id<>?
                    LIMIT 1""",
                (secret_hash, client_id),
            ).fetchone()
            if shared and not allow_shared_secret:
                c.rollback()
                return None
            c.execute(
                """INSERT INTO sync_clients(
                     client_id,client_name,operator_name,secret_hash,status,
                     created_at,last_seen_at)
                   VALUES(?,?,?,?, 'ACTIVE',?,?)""",
                (client_id, client_name, operator_name, secret_hash, ts, ts),
            )
        c.commit()
        row = c.execute(
            "SELECT * FROM sync_clients WHERE client_id=?", (client_id,)
        ).fetchone()
        return dict(row) if row else None
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()


def revoke_sync_client(client_id):
    c = conn()
    ts = now_iso()
    cur = c.execute(
        """UPDATE sync_clients SET status='REVOKED',revoked_at=?
             WHERE client_id=? AND status<>'REVOKED'""",
        (ts, client_id),
    )
    c.commit()
    changed = cur.rowcount > 0
    c.close()
    return changed


def get_sync_upload_receipt(idempotency_key, client_id=None):
    """Return an immutable v2 receipt, with legacy fallback."""
    c = conn()
    row = None
    if client_id:
        row = c.execute(
            """SELECT * FROM sync_upload_receipts_v2
                WHERE client_id=? AND idempotency_key=?""",
            (str(client_id), str(idempotency_key or "")),
        ).fetchone()
    if row is None and not client_id:
        row = c.execute(
            "SELECT * FROM sync_upload_receipts WHERE idempotency_key=?",
            (str(idempotency_key or ""),),
        ).fetchone()
    c.close()
    return dict(row) if row else None


def reserve_sync_upload(client_id, operator_name, idempotency_key,
                        request_hash, payload_hash, batch_id, sync_mode,
                        dry_run, response, source_claims):
    """Atomically reserve a request and its source-scoped payloads.

    ``source_claims`` maps source_id to ``(source_payload_hash,
    snapshot_scope)``.  SQLite's BEGIN IMMEDIATE plus unique constraints is the
    final arbiter for concurrent requests; application lookups only determine
    the response returned to the losing request.
    """
    c = conn()
    ts = now_iso()
    receipt_id = "sur_" + hashlib.sha256(
        f"{client_id}\0{idempotency_key}".encode("utf-8")
    ).hexdigest()[:28]
    claimed = []
    duplicate_sources = []
    try:
        c.execute("BEGIN IMMEDIATE")
        c.advisory_xact_lock(
            "sync_receipt", f"{client_id}:{idempotency_key}")
        for source_id in sorted(source_claims):
            c.advisory_xact_lock("source_upload", source_id)
        previous = c.execute(
            """SELECT * FROM sync_upload_receipts_v2
                WHERE client_id=? AND idempotency_key=?""",
            (client_id, idempotency_key),
        ).fetchone()
        if previous:
            c.rollback()
            return {
                "action": "IDEMPOTENT",
                "receipt": dict(previous),
                "claimed_sources": [],
                "duplicate_sources": [],
            }
        duplicate_payload = c.execute(
            """SELECT * FROM sync_upload_receipts_v2
                WHERE client_id=? AND payload_hash=? AND dry_run=?
                  AND status<>'FAILED'""",
            (client_id, payload_hash, 1 if dry_run else 0),
        ).fetchone()
        if duplicate_payload:
            c.rollback()
            return {
                "action": "DUPLICATE_PAYLOAD",
                "receipt": dict(duplicate_payload),
                "claimed_sources": [],
                "duplicate_sources": list(source_claims),
            }
        c.execute(
            """INSERT INTO sync_upload_receipts_v2(
                 receipt_id,client_id,operator_name,idempotency_key,request_hash,
                 payload_hash,batch_id,sync_mode,status,dry_run,response_json,
                 created_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (receipt_id, client_id, operator_name, idempotency_key,
             request_hash, payload_hash, batch_id, sync_mode,
             "DRY_RUN" if dry_run else "RECEIVING", 1 if dry_run else 0,
             json.dumps(response, ensure_ascii=False), ts),
        )
        if not dry_run:
            for source_id, claim in source_claims.items():
                source_hash, scope = claim
                source_upload_id = "ssu_" + hashlib.sha256(
                    f"{source_id}\0{source_hash}\0{scope}".encode("utf-8")
                ).hexdigest()[:28]
                existing = c.execute(
                    """SELECT * FROM sync_source_uploads
                        WHERE source_id=? AND source_payload_hash=?
                          AND snapshot_scope=?""",
                    (source_id, source_hash, scope),
                ).fetchone()
                if existing and existing["status"] != "FAILED":
                    duplicate_sources.append(source_id)
                    continue
                if existing:
                    c.execute(
                        """UPDATE sync_source_uploads
                              SET receipt_id=?,client_id=?,batch_id=?,
                                  status='STAGED',created_at=?,committed_at=NULL
                            WHERE source_upload_id=?""",
                        (receipt_id, client_id, batch_id, ts,
                         existing["source_upload_id"]),
                    )
                else:
                    c.execute(
                        """INSERT INTO sync_source_uploads(
                             source_upload_id,source_id,source_payload_hash,
                             snapshot_scope,receipt_id,client_id,batch_id,status,
                             created_at)
                           VALUES(?,?,?,?,?,?,?,'STAGED',?)""",
                        (source_upload_id, source_id, source_hash, scope,
                         receipt_id, client_id, batch_id, ts),
                    )
                claimed.append(source_id)
        c.commit()
        row = c.execute(
            "SELECT * FROM sync_upload_receipts_v2 WHERE receipt_id=?",
            (receipt_id,),
        ).fetchone()
        return {
            "action": "RESERVED",
            "receipt": dict(row),
            "claimed_sources": claimed,
            "duplicate_sources": duplicate_sources,
        }
    except Exception as exc:
        if not db.is_integrity_error(exc):
            c.rollback()
            raise
        c.rollback()
        previous = c.execute(
            """SELECT * FROM sync_upload_receipts_v2
                WHERE client_id=? AND
                      (idempotency_key=? OR
                       (payload_hash=? AND dry_run=? AND status<>'FAILED'))
                ORDER BY created_at LIMIT 1""",
            (client_id, idempotency_key, payload_hash, 1 if dry_run else 0),
        ).fetchone()
        if previous:
            return {
                "action": "IDEMPOTENT",
                "receipt": dict(previous),
                "claimed_sources": [],
                "duplicate_sources": list(source_claims),
            }
        raise
    finally:
        c.close()


def complete_sync_upload_receipt(receipt_id, status, response,
                                 source_status=None):
    c = conn()
    ts = now_iso()
    try:
        c.execute("BEGIN IMMEDIATE")
        c.execute(
            """UPDATE sync_upload_receipts_v2
                  SET status=?,response_json=?,completed_at=
                      CASE WHEN ? IN ('DRY_RUN','DUPLICATE','COMMITTED','FAILED')
                           THEN ? ELSE completed_at END
                WHERE receipt_id=?""",
            (status, json.dumps(response, ensure_ascii=False), status, ts,
             receipt_id),
        )
        if source_status:
            c.execute(
                """UPDATE sync_source_uploads SET status=?,
                       committed_at=CASE WHEN ?='COMMITTED' THEN ? ELSE committed_at END
                     WHERE receipt_id=?""",
                (source_status, source_status, ts, receipt_id),
            )
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()


def mark_snapshot_receipt(snapshot_data, status, response=None):
    receipt_id = str(snapshot_data.get("receipt_id") or "")
    if not receipt_id:
        return
    payload = dict(response or {})
    payload.setdefault("ok", status == "COMMITTED")
    payload.setdefault("status", status)
    complete_sync_upload_receipt(
        receipt_id, status, payload,
        source_status=("COMMITTED" if status == "COMMITTED" else
                       "FAILED" if status == "FAILED" else None),
    )


def claim_data_enrichment_task(operator_id, lease_seconds=900,
                               task_types=None):
    """Atomically claim one pending/expired task for an operator."""
    operator_id = str(operator_id or "").strip()
    if not operator_id:
        raise ValueError("operator_id is required")
    now = datetime.datetime.now(TZ)
    now_text = now.strftime("%Y-%m-%dT%H:%M:%S+08:00")
    lease_expires = (now + datetime.timedelta(
        seconds=max(60, int(lease_seconds or 900)))).strftime(
            "%Y-%m-%dT%H:%M:%S+08:00")
    c = conn()
    try:
        c.execute("BEGIN IMMEDIATE")
        c.execute(
            """UPDATE data_enrichment_queue
                  SET status='PENDING',claimed_by=NULL,claimed_at=NULL,
                      lease_expires_at=NULL,updated_at=?
                WHERE status='CLAIMED' AND lease_expires_at IS NOT NULL
                  AND lease_expires_at<=?""",
            (now_text, now_text),
        )
        params = []
        where = "status='PENDING'"
        if task_types:
            values = [str(value) for value in task_types]
            where += " AND task_type IN (%s)" % ",".join("?" * len(values))
            params.extend(values)
        row = c.execute(
            f"""SELECT * FROM data_enrichment_queue WHERE {where}
                 ORDER BY priority DESC,created_at LIMIT 1""",
            tuple(params),
        ).fetchone()
        if not row:
            c.commit()
            return None
        updated = c.execute(
            """UPDATE data_enrichment_queue
                  SET status='CLAIMED',claimed_by=?,claimed_at=?,
                      lease_expires_at=?,updated_at=?
                WHERE task_id=? AND status='PENDING'""",
            (operator_id, now_text, lease_expires, now_text, row["task_id"]),
        )
        if updated.rowcount != 1:
            c.rollback()
            return None
        c.execute(
            """INSERT INTO audit_logs(
                 actor_user_id,actor_role,action,detail,created_at)
               VALUES(?, 'operator','data_task_claim',?,?)""",
            (operator_id, f"task={row['task_id']}", now_text),
        )
        c.commit()
        claimed = c.execute(
            "SELECT * FROM data_enrichment_queue WHERE task_id=?",
            (row["task_id"],),
        ).fetchone()
        return dict(claimed)
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()


def complete_data_enrichment_task(task_id, operator_id, status="COMPLETED",
                                  error=""):
    status = str(status or "").upper()
    if status not in ("COMPLETED", "CONFLICT", "FAILED"):
        raise ValueError("invalid task status")
    c = conn()
    ts = now_iso()
    try:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute(
            "SELECT * FROM data_enrichment_queue WHERE task_id=?",
            (task_id,),
        ).fetchone()
        if not row or row["status"] != "CLAIMED":
            c.rollback()
            return False
        if row["claimed_by"] != operator_id:
            c.rollback()
            return False
        c.execute(
            """UPDATE data_enrichment_queue
                  SET status=?,completed_at=?,lease_expires_at=NULL,
                      last_error=?,retry_count=retry_count+
                        CASE WHEN ?='FAILED' THEN 1 ELSE 0 END,updated_at=?
                WHERE task_id=?""",
            (status, ts, str(error or "")[:1000], status, ts, task_id),
        )
        c.execute(
            """INSERT INTO audit_logs(
                 actor_user_id,actor_role,action,detail,created_at)
               VALUES(?, 'operator','data_task_complete',?,?)""",
            (operator_id, f"task={task_id} status={status}", ts),
        )
        c.commit()
        return True
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()


def list_data_enrichment_tasks(operator_id=None, status=None):
    c = conn()
    clauses = []
    params = []
    if operator_id:
        clauses.append("claimed_by=?")
        params.append(str(operator_id))
    if status:
        clauses.append("status=?")
        params.append(str(status).upper())
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = c.execute(
        "SELECT * FROM data_enrichment_queue" + where
        + " ORDER BY priority DESC,created_at",
        tuple(params),
    ).fetchall()
    c.close()
    return [dict(row) for row in rows]


def record_sync_upload_receipt(idempotency_key, client_id, payload_hash,
                               status, dry_run, response):
    """Insert an upload receipt without overwriting a previous result."""
    c = conn()
    now = now_iso()
    c.execute(
        """INSERT INTO sync_upload_receipts(
             idempotency_key,client_id,payload_hash,status,dry_run,response_json,
             created_at,completed_at)
           VALUES(?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
        (str(idempotency_key), str(client_id), str(payload_hash), str(status),
         1 if dry_run else 0, json.dumps(response, ensure_ascii=False),
         now, now),
    )
    c.commit()
    row = c.execute(
        "SELECT * FROM sync_upload_receipts WHERE idempotency_key=?",
        (str(idempotency_key),),
    ).fetchone()
    c.close()
    return dict(row) if row else None

def stage_snapshot(final_name, payload):
    """先把快照写入临时文件, 校验通过后再原子重命名为最终文件(验收 #一.4:
    绝不让半截/损坏快照以“已完成”面貌出现)。返回最终路径。"""
    os.makedirs(config.UPLOAD_DIR, exist_ok=True)
    final = os.path.join(config.UPLOAD_DIR, final_name)
    tmp = final + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False)
    os.replace(tmp, final)   # 原子重命名
    return final

def latest_staged_snapshot():
    """返回 uploads/ 目录下最近一次(按修改时间)已暂存快照的绝对路径; 无则返回 None。"""
    d = config.UPLOAD_DIR
    if not os.path.isdir(d):
        return None
    cands = [os.path.join(d, f) for f in os.listdir(d)
             if f.startswith("snapshot_") and f.endswith(".json") and not f.endswith(".tmp")]
    if not cands:
        return None
    return max(cands, key=os.path.getmtime)


def claim_staged_snapshot(path):
    """Atomically claim one staged file across concurrent cron processes."""
    if not path or not path.endswith(".json"):
        return None
    claimed = path + ".processing"
    try:
        os.replace(path, claimed)
    except FileNotFoundError:
        return None
    return claimed


def mark_snapshot_processed(path):
    """处理完成后移入 processed/ 子目录(避免 cron 重复处理)。"""
    d = config.UPLOAD_DIR
    proc = os.path.join(d, "processed")
    os.makedirs(proc, exist_ok=True)
    try:
        os.replace(path, os.path.join(proc, os.path.basename(path)))
    except Exception:
        pass

def record_sync_run(event, snapshot="", new_jobs=0, changed_jobs=0, detail=""):
    c = conn(); ts = now_iso()
    c.execute("""INSERT INTO sync_runs(run_at,event,snapshot,new_jobs,changed_jobs,detail)
                 VALUES(?,?,?,?,?,?)""", (ts, event, snapshot, new_jobs, changed_jobs, detail))
    c.commit(); c.close()

def last_sync_run():
    c = conn()
    r = c.execute("SELECT * FROM sync_runs ORDER BY id DESC LIMIT 1").fetchone()
    c.close()
    return dict(r) if r else None

def profile_to_scoring(uid):
    """把 DB 画像转成评分引擎需要的结构化输入(纯 DB 来源, 不读 Python 固定 PROFILES)。"""
    p = get_profile(uid)
    if not p: return None
    return {
        "grad_year": p["grad_year"],
        "graduation_cohort_year": p.get("graduation_cohort_year"),
        "graduation_status": p.get("graduation_status"),
        "actual_graduation_date": p.get("actual_graduation_date"),
        "expected_graduation_date": p.get("expected_graduation_date"),
        "degree": p["degree"],
        "school_ug": p["school_ug"], "major_ug": p["major_ug"],
        "school_grad": p["school_grad"], "major_grad": p["major_grad"],
        "experiences": p["experiences"], "languages": p["languages"],
        "intent_positions": p["intent_positions"], "intent_industries": p["intent_industries"],
        "intent_cities": p["intent_cities"], "salary_floor": p["salary_floor"],
        "tech_tolerance": p["tech_tolerance"],
        "accept_sales": None if p["accept_sales"] is None else bool(p["accept_sales"]),
        "accept_travel": None if p["accept_travel"] is None else bool(p["accept_travel"]),
        "accept_onsite": None if p["accept_onsite"] is None else bool(p["accept_onsite"]),
        "accept_shift": None if p["accept_shift"] is None else bool(p["accept_shift"]),
        "excluded_positions": p["excluded_positions"], "career_direction": p["career_direction"],
        "self_intro": p["self_intro"],
        "communication_preference": p.get("communication_preference"),
        "work_style_preference": p.get("work_style_preference"),
        "value_priorities": p.get("value_priorities"),
        "risk_appetite": p.get("risk_appetite"),
        "weights": p["pref_weights"] or {},
    }

# ============ 岗位池(共享) ============
def stable_source_record_key(source_id, source_job):
    """Build the stable, source-local identity used by atomic UPSERT."""
    source_job = source_job or {}
    candidates = (
        ("source_record_key", source_job.get("source_record_key")),
        ("source_job_key", source_job.get("source_job_key")),
        ("external_job_id", source_job.get("external_job_id")),
        ("external_requisition_id", source_job.get("external_requisition_id")),
        ("requisition_id", source_job.get("requisition_id")),
        ("source_job_id", source_job.get("source_job_id")),
        ("external_application_id", source_job.get("external_application_id")),
        ("permanent_row_id", source_job.get("permanent_row_id")),
    )
    for label, value in candidates:
        value = _identity_text(value, remove_whitespace=True)
        if value:
            if label == "source_record_key" and value.startswith((
                    "source_record_key:", "source_job_key:", "external_job_id:",
                    "external_requisition_id:", "requisition_id:",
                    "source_job_id:", "external_application_id:",
                    "permanent_row_id:", "canonical_url:", "job_id:",
                    "fingerprint:")):
                return value[:500]
            return f"{label}:{value}"[:500]
    canonical_url = canonical_job_url(
        source_job.get("canonical_url") or source_job.get("official_url")
        or source_job.get("apply_url") or source_job.get("application_url") or "")
    if canonical_url:
        return ("canonical_url:" + canonical_url)[:500]
    job_id = _identity_text(source_job.get("job_id"), remove_whitespace=True)
    if job_id:
        return ("job_id:" + job_id)[:500]
    company = re.sub(r"[^\w\u4e00-\u9fff]+", "", _identity_text(
        source_job.get("company"), remove_whitespace=True).lower())
    title = opening_normalization.normalize_position(
        _identity_text(source_job.get("position")))
    location = normalize_job_location(_identity_text(source_job.get("location")))
    apply_url = canonical_url
    campaign = _identity_text(source_job.get("batch"), remove_whitespace=True)
    req = _identity_text(source_job.get("external_requisition_id")
                         or source_job.get("requisition_id"),
                         remove_whitespace=True)
    material = "\0".join((
        str(source_id or ""), company, title, location, apply_url, campaign, req))
    return "fingerprint:" + hashlib.sha256(
        material.encode("utf-8")).hexdigest()


_FINGERPRINT_SET_FIELDS = {
    "jiebie_years", "sources", "discovery_sources", "verification_sources",
    "tags", "skills", "locations", "graduation_years",
}
_FINGERPRINT_BOOLEAN_FIELDS = {
    "active", "is_active", "is_official", "fresh_graduate_eligible",
    "previous_graduate_eligible", "manual_verified",
}
_FINGERPRINT_URL_FIELDS = {
    "apply_url", "application_url", "official_url", "canonical_url",
    "notice_url", "raw_url", "url",
}


def _identity_text(value, remove_whitespace=False):
    text = unicodedata.normalize("NFKC", str(value or ""))
    text = re.sub(r"\s+", "" if remove_whitespace else " ", text).strip()
    return text


def _normalize_fingerprint_value(field, value):
    """Return a deterministic business representation for source hashing."""
    if value is None:
        return None
    if field in _FINGERPRINT_BOOLEAN_FIELDS:
        if isinstance(value, str):
            lowered = value.strip().lower()
            if lowered in ("1", "true", "yes", "on"):
                return True
            if lowered in ("0", "false", "no", "off", ""):
                return False if lowered else None
        return bool(value)
    if isinstance(value, str):
        text = _identity_text(value)
        if not text:
            return None
        if field in _FINGERPRINT_URL_FIELDS:
            normalized_url = canonical_job_url(text)
            return normalized_url or text
        return text
    if isinstance(value, dict):
        return {
            str(key): _normalize_fingerprint_value(str(key), item)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
        }
    if isinstance(value, (list, tuple, set)):
        items = [_normalize_fingerprint_value(field, item) for item in value]
        if field in _FINGERPRINT_SET_FIELDS or isinstance(value, set):
            items.sort(key=lambda item: json.dumps(
                item, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
        return items
    return value


def _source_record_payload(source_job):
    ignored = {
        "_import_batch_id", "_source_filename", "_source_row_number",
        "_imported_at", "_sync_client_id", "_operator_name",
        "job_id", "job_key", "sources", "source_record_key",
        "source_job_key", "source_updated_at", "updated_at", "updated_date",
        "last_modified_at",
    }
    return {
        key: value for key, value in (source_job or {}).items()
        if key not in ignored and not key.startswith("_runtime_")
    }


def source_record_content_hash(source_job):
    payload = _normalize_fingerprint_value(
        "payload", _source_record_payload(source_job))
    canon = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def _source_updated_at(source_job, fallback=""):
    for key in (
        "source_updated_at", "updated_at", "updated_date", "last_modified_at",
        "publish_time", "posted_date",
    ):
        value = str((source_job or {}).get(key) or "").strip()
        if value:
            return value
    return str(fallback or "")


def source_record_ingest_policy(source_id, source_job, connection=None):
    """Resolve stable identity and stale/conflict handling before job merge."""
    own = connection is None
    c = connection or conn()
    key = stable_source_record_key(source_id, source_job)
    content_hash = source_record_content_hash(source_job)
    identity = c.execute(
        """SELECT * FROM source_record_current_identities
            WHERE source_id=? AND source_record_key=?""",
        (source_id, key),
    ).fetchone()
    row = identity or c.execute(
        """SELECT * FROM job_source_records
            WHERE source_id=? AND
                  (source_record_key=? OR job_id=?)
            ORDER BY CASE WHEN source_record_key=? THEN 0 ELSE 1 END
            LIMIT 1""",
        (source_id, key, str(source_job.get("job_id") or ""), key),
    ).fetchone()
    if own:
        c.close()
    if not row:
        return {
            "action": "INSERT", "job_id": str(source_job.get("job_id") or ""),
            "source_record_key": key, "content_hash": content_hash,
            "existing_job": None,
        }
    existing = dict(row)
    try:
        existing_job = json.loads(existing.get("raw_json") or "{}")
    except (TypeError, ValueError):
        existing_job = {}
    existing_job["job_id"] = (
        existing.get("canonical_job_id") or existing.get("job_id") or "")
    existing_job["sources"] = [source_id]
    incoming_updated = _source_updated_at(source_job)
    existing_updated = str(existing.get("source_updated_at") or "")
    normalized_existing_hash = source_record_content_hash(existing_job)
    if (existing.get("content_hash") == content_hash
            or normalized_existing_hash == content_hash):
        action = "SKIP"
    elif incoming_updated and existing_updated and incoming_updated < existing_updated:
        action = "STALE"
    elif (incoming_updated and existing_updated
          and incoming_updated == existing_updated):
        action = "CONFLICT"
    else:
        action = "UPDATE"
    return {
        "action": action,
        "job_id": existing.get("canonical_job_id") or existing.get("job_id"),
        "source_record_key": key, "content_hash": content_hash,
        "existing_job": existing_job,
        "existing_identity": dict(identity) if identity else None,
        "match_type": existing.get("match_type") or "LEGACY_IDENTITY",
        "match_confidence": float(existing.get("match_confidence") or 0),
        "source_updated_at": existing_updated,
    }


def canonical_high_confidence_keys(source_job):
    """Stable exact/high-confidence signals shared by DB and batch matching."""
    source_job = source_job or {}
    company = _identity_text(source_job.get("company"))
    company_id = company_key(company)
    title = opening_normalization.normalize_position(
        _identity_text(source_job.get("position")))
    location = normalize_job_location(_identity_text(source_job.get("location")))
    campaign = _identity_text(
        source_job.get("batch"), remove_whitespace=True)
    req_id = _identity_text(
        source_job.get("external_requisition_id")
        or source_job.get("requisition_id"), remove_whitespace=True)
    official_url = canonical_job_url(
        source_job.get("official_url")
        or source_job.get("canonical_url") or "")
    apply_url = canonical_job_url(source_job.get("apply_url") or "")
    body = job_body_fingerprint(
        _identity_text(source_job.get("position")),
        _identity_text(source_job.get("location")),
        _identity_text(source_job.get("requirements")
                       or source_job.get("description")))
    keys = []
    if req_id and company:
        keys.append(("EXACT_REQUISITION", company_id, req_id))
    if official_url:
        keys.append(("EXACT_OFFICIAL_URL", official_url))
    if apply_url:
        keys.append(("EXACT_APPLICATION_URL", apply_url))
    if company and title and location and campaign:
        keys.append((
            "HIGH_EMPLOYER_TITLE_LOCATION_CAMPAIGN",
            company_id, title, location, campaign))
    if company and title and location and body:
        keys.append((
            "HIGH_EMPLOYER_TITLE_LOCATION_BODY",
            company_id, title, location, body))
    return tuple(keys)


def _record_canonical_match(c, source_id, source_record_key, incoming_id,
                            canonical_job_id, match_type, confidence,
                            evidence):
    match_id = "sjm_" + hashlib.sha256(
        f"{source_id}\0{source_record_key}\0{incoming_id}".encode("utf-8")
    ).hexdigest()[:28]
    c.execute(
        """INSERT INTO sync_job_match_audit(
             match_id,source_id,source_record_key,incoming_job_id,
             canonical_job_id,match_type,confidence,evidence,review_required,
             created_at)
           VALUES(?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(source_id,source_record_key,incoming_job_id) DO UPDATE SET
             canonical_job_id=CASE
               WHEN sync_job_match_audit.match_type IN ('EXACT_MATCH','HIGH_CONFIDENCE')
                 THEN sync_job_match_audit.canonical_job_id
               ELSE excluded.canonical_job_id END,
             match_type=CASE
               WHEN sync_job_match_audit.match_type IN ('EXACT_MATCH','HIGH_CONFIDENCE')
                 THEN sync_job_match_audit.match_type
               ELSE excluded.match_type END,
             confidence=CASE
               WHEN sync_job_match_audit.match_type IN ('EXACT_MATCH','HIGH_CONFIDENCE')
                 THEN sync_job_match_audit.confidence
               ELSE excluded.confidence END,
             evidence=CASE
               WHEN sync_job_match_audit.match_type IN ('EXACT_MATCH','HIGH_CONFIDENCE')
                 THEN sync_job_match_audit.evidence
               ELSE excluded.evidence END,
             review_required=CASE
               WHEN sync_job_match_audit.match_type IN ('EXACT_MATCH','HIGH_CONFIDENCE')
                 THEN 0 ELSE excluded.review_required END""",
        (match_id, source_id, source_record_key, incoming_id,
         canonical_job_id, match_type, confidence,
         json.dumps(evidence, ensure_ascii=False, sort_keys=True),
         1 if match_type == "POSSIBLE_MATCH" else 0, now_iso()),
    )


def record_batch_canonical_match(source_id, source_record_key, incoming_job_id,
                                 canonical_job_id, signal,
                                 connection=None):
    """Persist a same-snapshot HIGH_CONFIDENCE identity decision."""
    own = connection is None
    c = connection or conn()
    _record_canonical_match(
        c, source_id, source_record_key, incoming_job_id,
        canonical_job_id, "HIGH_CONFIDENCE", 0.96,
        {"same_snapshot_signal": list(signal)},
    )
    if own:
        c.commit()
        c.close()


def upsert_source_record_identity(source_id, source_record_key,
                                  incoming_job_id, canonical_job_id,
                                  source_job, action, match_type,
                                  match_confidence=0, connection=None):
    """Persist one source-local identity without collapsing sibling records."""
    own = connection is None
    c = connection or conn()
    ts = now_iso()
    existing = c.execute(
        """SELECT * FROM source_record_current_identities
            WHERE source_id=? AND source_record_key=?""",
        (source_id, source_record_key),
    ).fetchone()
    replace_business = action in ("INSERT", "UPDATE") or (
        action == "SKIP" and existing is None)
    raw_payload = {
        key: value for key, value in (source_job or {}).items()
        if not key.startswith("_runtime_") and not key.startswith("_import_")
        and key not in ("_source_filename", "_source_row_number",
                        "_sync_client_id", "_operator_name",
                        "_provenance_quality")
    }
    raw_json = json.dumps(
        raw_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    content_hash = source_record_content_hash(source_job)
    source_updated_at = _source_updated_at(source_job)
    uploaded_by = str((source_job or {}).get("_sync_client_id") or "")
    c.execute(
        """INSERT INTO source_record_current_identities(
             source_id,source_record_key,incoming_job_id,canonical_job_id,
             content_hash,source_updated_at,raw_json,match_type,
             match_confidence,first_seen_at,last_seen_at,last_uploaded_by,
             revision_number)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,1)
           ON CONFLICT(source_id,source_record_key) DO UPDATE SET
             incoming_job_id=CASE WHEN ? THEN excluded.incoming_job_id
                                  ELSE source_record_current_identities.incoming_job_id END,
             canonical_job_id=CASE WHEN ? THEN excluded.canonical_job_id
                                   ELSE source_record_current_identities.canonical_job_id END,
             content_hash=CASE WHEN ? THEN excluded.content_hash
                               ELSE source_record_current_identities.content_hash END,
             source_updated_at=CASE WHEN ? THEN excluded.source_updated_at
                                    ELSE source_record_current_identities.source_updated_at END,
             raw_json=CASE WHEN ? THEN excluded.raw_json
                           ELSE source_record_current_identities.raw_json END,
             match_type=CASE WHEN ? THEN excluded.match_type
                             ELSE source_record_current_identities.match_type END,
             match_confidence=CASE WHEN ? THEN excluded.match_confidence
                                   ELSE source_record_current_identities.match_confidence END,
             last_seen_at=excluded.last_seen_at,
             last_uploaded_by=excluded.last_uploaded_by,
             revision_number=CASE WHEN ? AND ?='UPDATE'
               THEN source_record_current_identities.revision_number+1
               ELSE source_record_current_identities.revision_number END""",
        (
            source_id, source_record_key, incoming_job_id, canonical_job_id,
            content_hash, source_updated_at, raw_json, match_type,
            float(match_confidence or 0), ts, ts, uploaded_by,
            *([bool(replace_business)] * 7),
            bool(replace_business), action,
        ),
    )
    if own:
        c.commit()
        c.close()


def resolve_upsert_job_id(source_job, connection=None):
    """Resolve the identity rule historically embedded in ``upsert_job``."""
    own = connection is None
    c = connection or conn()
    incoming_id = str((source_job or {}).get("job_id") or "")
    company = _identity_text((source_job or {}).get("company"))
    raw_position = _identity_text((source_job or {}).get("position"))
    raw_location = _identity_text((source_job or {}).get("location"))
    position = opening_normalization.normalize_position(raw_position)
    location = normalize_job_location(raw_location)
    requirements = _identity_text((source_job or {}).get("requirements"))
    apply_url = str((source_job or {}).get("apply_url") or "").strip()
    canonical_url = canonical_job_url(
        (source_job or {}).get("canonical_url") or apply_url)
    domain = _identity_text(
        (source_job or {}).get("company_domain") or company_domain(apply_url))
    requisition_id = _identity_text(
        (source_job or {}).get("requisition_id"), remove_whitespace=True)
    # ``upsert_job`` persists the body fingerprint from the cleaned source
    # fields, while normalized position/location are separate identity
    # columns. Keep this resolver on the same raw-field fingerprint contract
    # so a confirmed URL match is not missed after normalization.
    body = job_body_fingerprint(raw_position, raw_location, requirements)
    identity = None
    if canonical_url or (domain and requisition_id):
        identity = c.execute(
            """SELECT job_id FROM jobs
               WHERE job_id<>? AND (
                 (canonical_url<>'' AND canonical_url=? AND company_domain=?
                  AND normalized_position=? AND normalized_location=? AND body_fingerprint=?)
                 OR (company_domain<>'' AND requisition_id<>'' AND company_domain=? AND requisition_id=?)
               ) ORDER BY job_id LIMIT 1""",
            (incoming_id, canonical_url, domain, position, location, body,
             domain, requisition_id),
        ).fetchone()
    if own:
        c.close()
    return identity["job_id"] if identity else incoming_id


def match_canonical_job(source_id, source_job, source_record_key,
                        connection=None):
    """Conservative cross-source matcher for the production ``jobs`` entity."""
    own = connection is None
    c = connection or conn()
    incoming_id = str(source_job.get("job_id") or "")
    previous = c.execute(
        """SELECT canonical_job_id,match_type,confidence,evidence
             FROM sync_job_match_audit
            WHERE source_id=? AND source_record_key=? AND incoming_job_id=?
              AND match_type IN ('EXACT_MATCH','HIGH_CONFIDENCE')
              AND canonical_job_id IS NOT NULL""",
        (source_id, source_record_key, incoming_id),
    ).fetchone()
    if previous:
        target = c.execute(
            "SELECT job_id FROM jobs WHERE job_id=?",
            (previous["canonical_job_id"],),
        ).fetchone()
        if target:
            if own:
                c.close()
            try:
                previous_evidence = json.loads(previous["evidence"] or "{}")
            except (TypeError, ValueError):
                previous_evidence = {}
            return {
                "match_type": previous["match_type"],
                "confidence": float(previous["confidence"] or 0),
                "canonical_job_id": previous["canonical_job_id"],
                "possible_job_id": None,
                "evidence": previous_evidence,
            }
    company = _identity_text(source_job.get("company"))
    company_id = company_key(company)
    title = opening_normalization.normalize_position(
        source_job.get("position") or "")
    location = normalize_job_location(source_job.get("location") or "")
    campaign = _norm_ws(source_job.get("batch") or "")
    req_id = _norm_ws(source_job.get("external_requisition_id")
                      or source_job.get("requisition_id") or "")
    official_url = canonical_job_url(
        source_job.get("official_url")
        or source_job.get("canonical_url") or "")
    apply_url = canonical_job_url(source_job.get("apply_url") or "")
    body = job_body_fingerprint(
        source_job.get("position") or "", source_job.get("location") or "",
        source_job.get("requirements") or source_job.get("description") or "")
    match = None
    match_type = "NO_MATCH"
    confidence = 0.0
    evidence = {}
    if req_id and company:
        match = c.execute(
            """SELECT job_id FROM jobs
                WHERE job_id<>? AND requisition_id<>'' AND requisition_id=?
                  AND company_key(company)=? ORDER BY job_id LIMIT 1""",
            (incoming_id, req_id, company_id),
        ).fetchone()
        if match:
            match_type, confidence = "EXACT_MATCH", 1.0
            evidence = {"external_requisition_id": req_id}
    if not match and official_url:
        match = c.execute(
            """SELECT job_id FROM jobs
                WHERE job_id<>? AND canonical_url=? ORDER BY job_id LIMIT 1""",
            (incoming_id, official_url),
        ).fetchone()
        if match:
            match_type, confidence = "EXACT_MATCH", 1.0
            evidence = {"official_url": official_url}
    if not match and apply_url:
        match = c.execute(
            """SELECT job_id FROM jobs
                WHERE job_id<>? AND
                      (canonical_url=? OR apply_url=?) ORDER BY job_id LIMIT 1""",
            (incoming_id, apply_url, source_job.get("apply_url") or ""),
        ).fetchone()
        if match:
            match_type, confidence = "EXACT_MATCH", 0.99
            evidence = {"application_url": apply_url}
    if (not match and company and title and location and campaign):
        match = c.execute(
            """SELECT job_id FROM jobs
                WHERE job_id<>? AND company_key(company)=?
                  AND normalized_position=? AND normalized_location=?
                  AND REPLACE(REPLACE(COALESCE(batch,''),' ',''),char(9),'')=?
                ORDER BY job_id LIMIT 1""",
            (incoming_id, company_id, title, location, campaign),
        ).fetchone()
        if match:
            match_type, confidence = "HIGH_CONFIDENCE", 0.96
            evidence = {
                "employer_title_location_campaign": [
                    company, title, location, campaign]}
    if not match and company and title and location and body:
        match = c.execute(
            """SELECT job_id FROM jobs
                WHERE job_id<>? AND company_key(company)=?
                  AND normalized_position=? AND normalized_location=?
                  AND body_fingerprint=? ORDER BY job_id LIMIT 1""",
            (incoming_id, company_id, title, location, body),
        ).fetchone()
        if match:
            match_type, confidence = "HIGH_CONFIDENCE", 0.93
            evidence = {"employer_title_location_body": True}
    possible = None
    if not match and company and title and location:
        possible = c.execute(
            """SELECT job_id FROM jobs
                WHERE job_id<>? AND company_key(company)=?
                  AND normalized_position=? AND normalized_location=?
                ORDER BY job_id LIMIT 1""",
            (incoming_id, company_id, title, location),
        ).fetchone()
        if possible:
            match_type, confidence = "POSSIBLE_MATCH", 0.72
            evidence = {"employer_title_location": [company, title, location]}
    canonical_job_id = match["job_id"] if match else None
    _record_canonical_match(
        c, source_id, source_record_key, incoming_id, canonical_job_id,
        match_type, confidence, evidence)
    if match_type == "POSSIBLE_MATCH":
        task_id = "task_" + hashlib.sha256(
            f"JOB_DEDUPLICATION\0{source_id}\0{source_record_key}".encode(
                "utf-8")).hexdigest()[:24]
        c.execute(
            """INSERT INTO data_enrichment_queue(
                 task_id,task_type,source_id,target_id,priority,status,
                 created_at,updated_at)
               VALUES(?, 'JOB_DEDUPLICATION',?,?,80,'PENDING',?,?)
               ON CONFLICT DO NOTHING""",
            (task_id, source_id, incoming_id, now_iso(), now_iso()),
        )
    if own:
        c.commit()
        c.close()
    return {
        "match_type": match_type, "confidence": confidence,
        "canonical_job_id": canonical_job_id,
        "possible_job_id": possible["job_id"] if possible else None,
        "evidence": evidence,
    }


def _verified_source_type(source_job):
    value = str(
        source_job.get("_source_type")
        or source_job.get("enrichment_type")
        or source_job.get("verification_status") or "").strip().upper()
    aliases = {
        "MANUAL_VERIFIED_ENRICHMENT": "VERIFIED_MANUAL",
        "MANUAL_VERIFIED": "VERIFIED_MANUAL",
        "OFFICIAL_VERIFIED": "VERIFIED_OFFICIAL",
    }
    return aliases.get(value, value)


def _record_verified_field_overrides(c, job_id, source_records, ts):
    allowed = {
        "company", "position", "location", "industry", "company_nature",
        "batch", "requirements", "apply_url", "apply_instruction",
        "notice_url", "deadline_at", "deadline_raw", "recruit_status",
    }
    for source_id, row in (source_records or {}).items():
        source_type = _verified_source_type(row)
        if source_type not in ("VERIFIED_OFFICIAL", "VERIFIED_MANUAL"):
            continue
        operator = str(row.get("_operator_name")
                       or row.get("_sync_client_id") or "")
        verified_at = _source_updated_at(row, ts)
        for field in allowed:
            value = row.get(field)
            if value is None or (isinstance(value, str) and not value.strip()):
                continue
            text_value = (json.dumps(value, ensure_ascii=False)
                          if isinstance(value, (dict, list)) else str(value))
            override_id = "fov_" + hashlib.sha256(
                f"{job_id}\0{field}\0{source_type}\0{verified_at}\0{text_value}"
                .encode("utf-8")).hexdigest()[:28]
            c.execute(
                """INSERT INTO field_overrides(
                     override_id,target_type,target_id,field_name,value,
                     source_type,source_id,operator_id,confidence,evidence,
                     verified_at,created_at)
                   VALUES(?,'JOB',?,?,?,?,?,?,1,'{}',?,?)
                   ON CONFLICT DO NOTHING""",
                (override_id, job_id, field, text_value, source_type, source_id,
                 operator, verified_at, ts),
            )


def _active_job_field_overrides(c, job_id):
    priority = {"VERIFIED_OFFICIAL": 4, "VERIFIED_MANUAL": 3,
                "MULTI_SOURCE_CONSENSUS": 2, "SINGLE_SPREADSHEET": 1}
    rows = c.execute(
        """SELECT * FROM field_overrides
            WHERE target_type='JOB' AND target_id=? AND superseded_at IS NULL
            ORDER BY verified_at DESC,created_at DESC""",
        (job_id,),
    ).fetchall()
    selected = {}
    selected_priority = {}
    for row in rows:
        field = row["field_name"]
        rank = priority.get(row["source_type"], 0)
        if field not in selected or rank > selected_priority[field]:
            selected[field] = row["value"]
            selected_priority[field] = rank
    return selected


def _upsert_source_record(c, job_id, sources, j, ts, source_records=None):
    """upsert job_source_records(验收 #一.3): 保留每个来源对该岗位的原始字段快照。

    ``upsert_job`` normally receives one source-shaped record.  A client snapshot
    can contain the same canonical job in multiple sources, though, and the
    shared ``jobs`` row is intentionally merged before it is written.  When
    ``source_records`` is supplied, write each source's own raw fields instead of
    copying the priority winner into every source row.  Existing source rows are
    updated only for sources present in the successful snapshot; failed sources
    are never deleted.
    """
    records = source_records if isinstance(source_records, dict) else {
        sid: j for sid in (sources or [])
    }
    for sid, source_job in records.items():
        import_batch_id = str(source_job.get("_import_batch_id") or "")
        source_filename = str(source_job.get("_source_filename") or "")
        source_row_number = source_job.get("_source_row_number")
        imported_at = str(source_job.get("_imported_at") or ts)
        provenance_quality = str(
            source_job.get("_provenance_quality") or "captured")
        source_record_key = stable_source_record_key(sid, source_job)
        content_hash = source_record_content_hash(source_job)
        source_updated_at = _source_updated_at(source_job, imported_at)
        uploaded_by = str(source_job.get("_sync_client_id") or "")
        raw_fields = (
            "company", "position", "position_direction", "location", "industry",
            "company_nature", "batch", "jiebie_years", "education", "major",
            "experience", "salary", "headcount", "requirements", "description",
            "recruiting_organization", "job_category", "employment_type",
            "source_job_id", "requisition_id", "canonical_url", "apply_url",
            "apply_instruction", "notice_url", "deadline_at", "deadline_raw",
            "recruit_status", "company_name_status", "public_name_status",
            "public_name_reasons",
        )
        raw = {
            key: (source_job.get(key) if key != "jiebie_years"
                  else (source_job.get("jiebie_years") or []))
            for key in raw_fields
        }
        raw.update({
            key: source_job.get(key)
            for key in (
                "_source_document_key", "_source_sheet_key", "_source_snapshot_id",
                "_source_row_coordinate", "_provider_sheet_id", "_provider_record_id",
            )
            if source_job.get(key) not in (None, "")
        })
        exist = c.execute(
            """SELECT * FROM job_source_records
                WHERE source_id=? AND
                      (source_record_key=? OR job_id=?)
                ORDER BY CASE WHEN source_record_key=? THEN 0 ELSE 1 END
                LIMIT 1""",
            (sid, source_record_key, job_id, source_record_key),
        ).fetchone()
        record_job_id = exist["job_id"] if exist else job_id
        if exist and not exist["source_record_key"]:
            c.execute(
                """UPDATE job_source_records SET source_record_key=?
                     WHERE source_id=? AND job_id=? AND source_record_key IS NULL""",
                (source_record_key, sid, record_job_id),
            )
        vals = (sid, record_job_id, (raw["company"] or ""), (raw["position"] or ""), (raw["location"] or ""),
                (raw["industry"] or ""), (raw["company_nature"] or ""), (raw["batch"] or ""), json.dumps(raw["jiebie_years"], ensure_ascii=False),
                (raw["requirements"] or ""), (raw["apply_url"] or ""), (raw["apply_instruction"] or ""), (raw["notice_url"] or ""),
                (raw["deadline_at"] or ""), (raw["deadline_raw"] or ""), (raw["recruit_status"] or ""),
                ts, ts, json.dumps(raw, ensure_ascii=False))
        raw_json = vals[18]
        if import_batch_id:
            payload_hash = hashlib.sha256(
                raw_json.encode("utf-8")).hexdigest()
            record_version_id = "ssrv_" + hashlib.sha256(
                f"{sid}\0{job_id}\0{import_batch_id}\0{payload_hash}".encode("utf-8")
            ).hexdigest()[:24]
            c.execute(
                """INSERT INTO spreadsheet_source_record_versions(
                     record_version_id,source_id,job_id,import_batch_id,
                     source_filename,source_row_number,imported_at,payload_hash,
                     raw_json,provenance_quality)
                   VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
                (record_version_id, sid, job_id, import_batch_id, source_filename,
                 source_row_number, imported_at, payload_hash, raw_json,
                 provenance_quality),
            )
        action = "INSERT"
        revision = 1
        if exist:
            if exist["source_record_key"]:
                source_record_key = exist["source_record_key"]
            revision = int(exist["revision_number"] or 1)
            if exist["content_hash"] == content_hash:
                action = "SKIP"
            elif (source_updated_at and exist["source_updated_at"]
                  and source_updated_at < exist["source_updated_at"]):
                action = "STALE"
            elif (source_updated_at and exist["source_updated_at"]
                  and source_updated_at == exist["source_updated_at"]):
                action = "CONFLICT"
            else:
                action = "UPDATE"
        if action in ("STALE", "CONFLICT"):
            conflict_id = "srcf_" + hashlib.sha256(
                f"{sid}\0{source_record_key}\0{content_hash}".encode("utf-8")
            ).hexdigest()[:28]
            c.execute(
                """INSERT INTO source_record_conflicts(
                     conflict_id,source_id,source_record_key,job_id,
                     existing_content_hash,incoming_content_hash,
                     source_updated_at,existing_raw_json,incoming_raw_json,
                     uploaded_by,status,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
                (conflict_id, sid, source_record_key,
                 exist["job_id"] if exist else job_id,
                 str(exist["content_hash"] or ""), content_hash,
                 source_updated_at, str(exist["raw_json"] or "{}"),
                 raw_json, uploaded_by,
                "STALE_IGNORED" if action == "STALE" else "PENDING", ts),
            )
        if exist and action == "UPDATE":
            previous_revision_id = "srvr_" + hashlib.sha256(
                f"{sid}\0{source_record_key}\0{revision}".encode("utf-8")
            ).hexdigest()[:28]
            c.execute(
                """INSERT INTO source_record_revisions(
                     revision_id,source_id,source_record_key,job_id,
                     revision_number,content_hash,source_updated_at,raw_json,
                     uploaded_by,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
                (previous_revision_id, sid, source_record_key,
                 exist["job_id"], revision, exist["content_hash"] or "",
                 exist["source_updated_at"], exist["raw_json"] or "{}",
                 exist["last_uploaded_by"] or "", ts),
            )
        should_replace = action in ("INSERT", "UPDATE")
        next_revision = revision + 1 if action == "UPDATE" else revision
        c.execute(
            """INSERT INTO job_source_records(
                 source_id,job_id,source_record_key,content_hash,
                 source_updated_at,last_uploaded_by,revision_number,
                 company,position,location,industry,company_nature,batch,
                 jiebie_years,requirements,apply_url,apply_instruction,
                 notice_url,deadline_at,deadline_raw,recruit_status,
                 first_seen_at,last_seen_at,raw_json,import_batch_id,
                 source_filename,source_row_number,imported_at,
                 provenance_quality)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(source_id,source_record_key) DO UPDATE SET
                 source_record_key=COALESCE(
                   job_source_records.source_record_key,
                   excluded.source_record_key),
                 content_hash=CASE WHEN ? THEN excluded.content_hash
                                   ELSE job_source_records.content_hash END,
                 source_updated_at=CASE WHEN ? THEN excluded.source_updated_at
                                        ELSE job_source_records.source_updated_at END,
                 last_uploaded_by=excluded.last_uploaded_by,
                 revision_number=CASE WHEN ? THEN ?
                                      ELSE job_source_records.revision_number END,
                 company=CASE WHEN ? THEN excluded.company ELSE job_source_records.company END,
                 position=CASE WHEN ? THEN excluded.position ELSE job_source_records.position END,
                 location=CASE WHEN ? THEN excluded.location ELSE job_source_records.location END,
                 industry=CASE WHEN ? THEN excluded.industry ELSE job_source_records.industry END,
                 company_nature=CASE WHEN ? THEN excluded.company_nature ELSE job_source_records.company_nature END,
                 batch=CASE WHEN ? THEN excluded.batch ELSE job_source_records.batch END,
                 jiebie_years=CASE WHEN ? THEN excluded.jiebie_years ELSE job_source_records.jiebie_years END,
                 requirements=CASE WHEN ? THEN excluded.requirements ELSE job_source_records.requirements END,
                 apply_url=CASE WHEN ? THEN excluded.apply_url ELSE job_source_records.apply_url END,
                 apply_instruction=CASE WHEN ? THEN excluded.apply_instruction ELSE job_source_records.apply_instruction END,
                 notice_url=CASE WHEN ? THEN excluded.notice_url ELSE job_source_records.notice_url END,
                 deadline_at=CASE WHEN ? THEN excluded.deadline_at ELSE job_source_records.deadline_at END,
                 deadline_raw=CASE WHEN ? THEN excluded.deadline_raw ELSE job_source_records.deadline_raw END,
                 recruit_status=CASE WHEN ? THEN excluded.recruit_status ELSE job_source_records.recruit_status END,
                 last_seen_at=excluded.last_seen_at,
                 raw_json=CASE WHEN ? THEN excluded.raw_json ELSE job_source_records.raw_json END,
                 import_batch_id=CASE WHEN ? AND excluded.import_batch_id<>''
                                      THEN excluded.import_batch_id ELSE job_source_records.import_batch_id END,
                 source_filename=CASE WHEN ? AND excluded.source_filename<>''
                                      THEN excluded.source_filename ELSE job_source_records.source_filename END,
                 source_row_number=CASE WHEN ? THEN COALESCE(
                                      excluded.source_row_number,job_source_records.source_row_number)
                                      ELSE job_source_records.source_row_number END,
                 imported_at=CASE WHEN ? THEN excluded.imported_at ELSE job_source_records.imported_at END,
                 provenance_quality=CASE WHEN ? THEN excluded.provenance_quality
                                         ELSE job_source_records.provenance_quality END""",
            (
                sid, record_job_id, source_record_key, content_hash,
                source_updated_at, uploaded_by, next_revision,
                vals[2], vals[3], vals[4], vals[5], vals[6], vals[7],
                vals[8], vals[9], vals[10], vals[11], vals[12], vals[13],
                vals[14], vals[15], ts, ts, raw_json, import_batch_id,
                source_filename, source_row_number, imported_at,
                provenance_quality,
                *([bool(should_replace)] * 2),
                bool(should_replace), next_revision,
                *([bool(should_replace)] * 20),
            ),
        )
        current = c.execute(
            """SELECT * FROM job_source_records
                WHERE source_id=? AND source_record_key=?""",
            (sid, source_record_key),
        ).fetchone()
        current_revision = int(current["revision_number"] or 1)
        if action in ("INSERT", "UPDATE"):
            revision_id = "srvr_" + hashlib.sha256(
                f"{sid}\0{source_record_key}\0{current_revision}"
                .encode("utf-8")).hexdigest()[:28]
            c.execute(
                """INSERT INTO source_record_revisions(
                     revision_id,source_id,source_record_key,job_id,
                     revision_number,content_hash,source_updated_at,raw_json,
                     uploaded_by,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
                (revision_id, sid, source_record_key, current["job_id"],
                 current_revision, current["content_hash"] or content_hash,
                 current["source_updated_at"], current["raw_json"] or raw_json,
                 uploaded_by, ts),
            )


def record_source_import_batch(source_id, import_batch_id, source_filename,
                               origin, raw_record_count, structured_job_count,
                               metadata=None, imported_at=None,
                               provenance_quality="captured",
                               connection=None):
    """Append one source-scoped import batch without mutating serving jobs."""
    own = connection is None
    c = connection or conn()
    ts = imported_at or now_iso()
    metadata = metadata or {}
    c.execute(
        """INSERT INTO source_import_batches(
             import_batch_id,source_id,source_filename,origin,imported_at,
             raw_record_count,structured_job_count,provenance_quality,metadata_json,
             source_file_hash,sheet_name,failure_count,importer_version,raw_file_reference)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
        (import_batch_id, source_id, source_filename or "", origin or "unknown",
         ts, max(0, int(raw_record_count or 0)),
         max(0, int(structured_job_count or 0)), provenance_quality,
         json.dumps(metadata, ensure_ascii=False, sort_keys=True),
         str(metadata.get("sourceFileHash") or ""),
         str(metadata.get("sheetName") or ""),
         max(0, int(metadata.get("failureCount") or 0)),
         str(metadata.get("importerVersion") or "document-import-v1"),
         str(metadata.get("rawFileReference") or "")),
    )
    if own:
        c.commit()
        c.close()


def backfill_legacy_source_provenance(source_metadata=None):
    """Backfill additive provenance for rows imported before row metadata existed.

    Historical row numbers cannot be reconstructed from the old schema. They
    receive a stable derived order and are explicitly labeled
    ``derived_legacy_order`` so the audit UI never presents them as captured
    spreadsheet coordinates.
    """
    source_metadata = source_metadata or {}
    c = conn()
    ts = now_iso()
    updated = versions = batches = 0
    try:
        source_rows = c.execute(
            """SELECT source_id,COUNT(*) AS n
                 FROM job_source_records
                GROUP BY source_id ORDER BY source_id"""
        ).fetchall()
        for source_row in source_rows:
            source_id = source_row["source_id"]
            metadata = source_metadata.get(source_id) or {}
            filename = str(
                metadata.get("title") or metadata.get("filename")
                or f"legacy-source-{source_id}")
            batch_id = f"legacy-preserved:{source_id}"
            batch_cursor = c.execute(
                """INSERT INTO source_import_batches(
                     import_batch_id,source_id,source_filename,origin,imported_at,
                     raw_record_count,structured_job_count,provenance_quality,
                     metadata_json)
                   VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
                (batch_id, source_id, filename, "pre_migration_backfill", ts,
                 int(source_row["n"] or 0), int(source_row["n"] or 0),
                 "derived_legacy_order",
                 json.dumps({
                     "sourceUrl": metadata.get("url") or "",
                     "note": "Original row coordinate was not stored by the legacy schema.",
                 }, ensure_ascii=False, sort_keys=True)),
            )
            batches += max(0, int(batch_cursor.rowcount or 0))
            rows = c.execute(
                """SELECT source_id,job_id,first_seen_at,raw_json
                     FROM job_source_records
                    WHERE source_id=?
                    ORDER BY COALESCE(first_seen_at,''),job_id""",
                (source_id,),
            ).fetchall()
            for row_number, row in enumerate(rows, start=1):
                imported_at = row["first_seen_at"] or ts
                update_cursor = c.execute(
                    """UPDATE job_source_records
                          SET import_batch_id=COALESCE(NULLIF(import_batch_id,''),?),
                              source_filename=COALESCE(NULLIF(source_filename,''),?),
                              source_row_number=COALESCE(source_row_number,?),
                              imported_at=COALESCE(NULLIF(imported_at,''),?),
                              provenance_quality=CASE
                                WHEN import_batch_id IS NULL OR import_batch_id=''
                                THEN 'derived_legacy_order'
                                ELSE provenance_quality END
                        WHERE source_id=? AND job_id=?""",
                    (batch_id, filename, row_number, imported_at,
                     source_id, row["job_id"]),
                )
                updated += max(0, int(update_cursor.rowcount or 0))
                raw_json = row["raw_json"] or "{}"
                payload_hash = hashlib.sha256(
                    raw_json.encode("utf-8")).hexdigest()
                version_id = "ssrv_" + hashlib.sha256(
                    f"{source_id}\0{row['job_id']}\0{batch_id}\0{payload_hash}".encode("utf-8")
                ).hexdigest()[:24]
                version_cursor = c.execute(
                    """INSERT INTO spreadsheet_source_record_versions(
                         record_version_id,source_id,job_id,import_batch_id,
                         source_filename,source_row_number,imported_at,payload_hash,
                         raw_json,provenance_quality)
                       VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
                    (version_id, source_id, row["job_id"], batch_id, filename,
                     row_number, imported_at, payload_hash, raw_json,
                     "derived_legacy_order"),
                )
                versions += max(0, int(version_cursor.rowcount or 0))
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()
    return {
        "rowsUpdated": updated,
        "versionsInserted": versions,
        "batchesInserted": batches,
        "provenanceQuality": "derived_legacy_order",
    }

def _persist_position_classification(connection, job_id, position, classified_at):
    single = 1 if opening_normalization.is_single_position(position) else 0
    multi_scope = 1 if opening_normalization.is_explicit_multi_position_scope(position) else 0
    connection.execute("""UPDATE jobs
        SET position_is_single=?,position_is_multi_scope=?,
            position_classification_version=?,position_classified_at=?
        WHERE job_id=? AND (
            COALESCE(position_is_single,-1)<>?
            OR COALESCE(position_is_multi_scope,-1)<>?
            OR COALESCE(position_classification_version,'')<>?
            OR position_classified_at IS NULL
        )""", (single, multi_scope, POSITION_CLASSIFICATION_VERSION, classified_at,
                 job_id, single, multi_scope, POSITION_CLASSIFICATION_VERSION))


def upsert_job(j, changed_fields=None, record_diff=True, source_records=None,
               connection=None, resolve_identity=True):
    """写入/更新岗位; 返回 ('new'|'changed'|'unchanged')。
    record_diff=False 用于基线导入(首次导入只建立基线, 不计入今日新增)。
    v4.2(验收 #一.3): 全字段监控(company/position/location/industry/batch/jiebie_years/requirements/
    apply_url/notice_url/deadline_at/raw/evidence/status/recruit_status), 变更记录 changed_fields 旧值+新值;
    sources 执行集合合并(不被最后来源覆盖); 同步 upsert job_source_records 保留各来源原始字段证据。
    截止日期: 以 deadline_at + deadline_raw + deadline_evidence 重算 status/days_left, 绝不盲从上游。
    文本字段去空白归一化比对, 避免仅空格差异误判 changed。
    """
    dl_raw = (j.get("deadline_raw", "") or "").strip()
    dl_ev = (j.get("deadline_evidence", "") or "").strip() or detect_rolling_evidence(dl_raw)
    st, dl = classify_deadline(
        j.get("deadline_at", ""), dl_raw, dl_ev,
        recruit_status=j.get("recruit_status", ""))
    j = dict(j); j["deadline_status"] = st; j["days_left"] = dl
    own_connection = connection is None
    c = connection or conn()
    ts = now_iso()
    f_company = (j.get("company") or "").strip()
    f_position = (j.get("position") or "").strip()
    f_location = (j.get("location") or "").strip()
    f_industry = (j.get("industry") or "").strip()
    f_industry_basis = (j.get("industry_basis") or ("source_explicit" if f_industry else "")).strip()
    f_company_nature = extract_company_nature(f_industry, j.get("company_nature") or j.get("nature") or "")
    f_company_nature_basis = (j.get("company_nature_basis") or
                              ("source_explicit" if f_company_nature else "")).strip()
    f_batch = (j.get("batch") or "").strip()
    f_jiebie = json.dumps(j.get("jiebie_years", []) or [], ensure_ascii=False)
    f_requirements = (j.get("requirements") or "").strip()
    f_apply = (j.get("apply_url") or "").strip()
    if not (f_apply.lower().startswith("http://") or f_apply.lower().startswith("https://")):
        f_apply = ""
    f_canonical_url = canonical_job_url(j.get("canonical_url") or f_apply)
    f_company_domain = (j.get("company_domain") or company_domain(f_apply)).strip().lower()
    f_source_job_id = str(j.get("source_job_id") or j.get("source_job_key") or "").strip()
    f_requisition_id = str(j.get("requisition_id") or "").strip()
    f_normalized_position = str(j.get("normalized_position")
                                or opening_normalization.normalize_position(f_position)).strip()
    f_normalized_location = str(j.get("normalized_location")
                               or normalize_job_location(f_location)).strip()
    f_body_fingerprint = str(j.get("body_fingerprint")
                             or job_body_fingerprint(f_position, f_location, f_requirements)).strip()
    incoming_discovery = j.get("discovery_sources") or j.get("sources") or []
    incoming_verification = j.get("verification_sources") or []
    if isinstance(incoming_discovery, str):
        incoming_discovery = [incoming_discovery]
    if isinstance(incoming_verification, str):
        incoming_verification = [incoming_verification]
    f_instruction = (j.get("apply_instruction") or "").strip()
    f_notice = (j.get("notice_url") or "").strip()
    if not (f_notice.lower().startswith("http://") or f_notice.lower().startswith("https://")):
        f_notice = ""
    f_dl_at = (j.get("deadline_at", "") or "").strip()
    f_recruit = (j.get("recruit_status", "") or "").strip()
    # 这是招聘信息的结构分类，不是独立岗位计数。每次写入都同步计算，
    # 避免新增数据只能等到服务重启后才获得正确分类。
    f_record_kind = classify_record_kind(f_position, f_company)
    incoming_sources = j.get("sources", []) or []
    if resolve_identity:
        j["job_id"] = resolve_upsert_job_id({
            **j,
            "company": f_company,
            "position": f_position,
            "location": f_location,
            "requirements": f_requirements,
            "apply_url": f_apply,
            "canonical_url": f_canonical_url,
            "company_domain": f_company_domain,
            "requisition_id": f_requisition_id,
        }, connection=c)
    _record_verified_field_overrides(
        c, j["job_id"], source_records or {}, ts)
    overrides = _active_job_field_overrides(c, j["job_id"])
    f_company = overrides.get("company", f_company)
    f_position = overrides.get("position", f_position)
    f_location = overrides.get("location", f_location)
    f_industry = overrides.get("industry", f_industry)
    f_company_nature = overrides.get("company_nature", f_company_nature)
    f_batch = overrides.get("batch", f_batch)
    f_requirements = overrides.get("requirements", f_requirements)
    f_apply = overrides.get("apply_url", f_apply)
    f_instruction = overrides.get("apply_instruction", f_instruction)
    f_notice = overrides.get("notice_url", f_notice)
    f_dl_at = overrides.get("deadline_at", f_dl_at)
    dl_raw = overrides.get("deadline_raw", dl_raw)
    f_recruit = overrides.get("recruit_status", f_recruit)
    f_canonical_url = canonical_job_url(
        overrides.get("official_url") or f_apply or f_canonical_url)
    f_company_domain = company_domain(f_canonical_url or f_apply)
    f_normalized_position = opening_normalization.normalize_position(f_position)
    f_normalized_location = normalize_job_location(f_location)
    f_body_fingerprint = job_body_fingerprint(
        f_position, f_location, f_requirements)
    dl_ev = detect_rolling_evidence(dl_raw) or dl_ev
    st, dl = classify_deadline(
        f_dl_at, dl_raw, dl_ev, recruit_status=f_recruit)
    cur = c.execute("""SELECT job_version,company,position,location,industry,industry_basis,
                        company_nature,company_nature_basis,batch,jiebie_years,requirements,
                        apply_url,apply_instruction,notice_url,deadline_status,days_left,deadline_at,deadline_raw,deadline_evidence,
                        sources,recruit_status,job_collection,record_kind,source_job_id,requisition_id,
                        canonical_url,company_domain,normalized_position,normalized_location,body_fingerprint,
                        discovery_sources,verification_sources,enterprise_nature,
                        enterprise_nature_evidence_type,enterprise_nature_evidence_url,
                        enterprise_nature_evidence_detail,enterprise_nature_evidence_captured_at,
                        enterprise_nature_evidence_confidence,enterprise_nature_rule_version
                        FROM jobs WHERE job_id=?""",  (j["job_id"],)).fetchone()
    if cur is None:
        enterprise_fields = enterprise_access.normalize_storage_fields(j)
        jv = 1
        merged_sources = sorted(set(incoming_sources))
        c.execute("""INSERT INTO jobs(job_id,job_key,company,position,location,industry,industry_basis,
                     company_nature,company_nature_basis,batch,jiebie_years,
                     requirements,apply_url,apply_instruction,notice_url,deadline_status,days_left,deadline_at,deadline_raw,deadline_evidence,
                     job_version,first_seen_at,last_change_at,sources,recruit_status,job_collection,record_kind,
                     source_job_id,requisition_id,canonical_url,company_domain,normalized_position,normalized_location,
                     body_fingerprint,discovery_sources,verification_sources)
                     VALUES(
                       ?,?,?,?,?,?,?,?,?,
                       ?,?,?,?,?,?,?,?,?,
                       ?,?,?,?,?,?,?,?,?,
                       ?,?,?,?,?,?,?,?,?
                     )""",
                  (j["job_id"], j.get("job_key", j["job_id"]), f_company, f_position, f_location,
                   f_industry, f_industry_basis, f_company_nature, f_company_nature_basis,
                   f_batch, f_jiebie, f_requirements, f_apply, f_instruction, f_notice, st, dl,
                   f_dl_at, dl_raw, dl_ev, jv, ts, ts, json.dumps(merged_sources, ensure_ascii=False),
                   f_recruit, 1 if f_record_kind == "collection" else 0, f_record_kind,
                   f_source_job_id, f_requisition_id, f_canonical_url, f_company_domain,
                   f_normalized_position, f_normalized_location, f_body_fingerprint,
                   json.dumps(sorted(set(incoming_discovery)), ensure_ascii=False),
                   json.dumps(sorted(set(incoming_verification)), ensure_ascii=False)))
        c.execute("""UPDATE jobs SET enterprise_nature=?,enterprise_nature_evidence_type=?,
                     enterprise_nature_evidence_url=?,enterprise_nature_evidence_detail=?,
                     enterprise_nature_evidence_captured_at=?,enterprise_nature_evidence_confidence=?,
                     enterprise_nature_rule_version=? WHERE job_id=?""",
                  tuple(enterprise_fields[key] for key in (
                      "enterprise_nature", "enterprise_nature_evidence_type",
                      "enterprise_nature_evidence_url", "enterprise_nature_evidence_detail",
                      "enterprise_nature_evidence_captured_at",
                      "enterprise_nature_evidence_confidence",
                      "enterprise_nature_rule_version")) + (j["job_id"],))
        _persist_position_classification(c, j["job_id"], f_position, ts)
        refresh_job_user_display_status(c, j["job_id"], ts)
        _upsert_source_record(c, j["job_id"], incoming_sources, j, ts, source_records=source_records)
        if record_diff:
            c.execute("INSERT INTO job_diff_log(job_id,change_type,changed_fields,at) VALUES(?,?,?,?)",
                      (j["job_id"], "new", json.dumps(changed_fields or {}, ensure_ascii=False), ts))
        if own_connection:
            bump_catalog_data_generation(c)
            c.commit()
            c.close()
        return "new"
    # Multiple source rows can resolve to one canonical job. Keep representative
    # identity/display fields deterministic so row order cannot create changes.
    if (f_company and cur["company"]
            and _norm_ws(f_company).casefold()
            == _norm_ws(cur["company"]).casefold()):
        f_company = cur["company"]
    current_source_job_id = str(cur["source_job_id"] or "").strip()
    if current_source_job_id and f_source_job_id:
        f_source_job_id = min(current_source_job_id, f_source_job_id)
    # 同源同步没有企业性质字段时，不能把已有的来源明示/同公司一致性结果清空，
    # 也不应把“空值同步”误报为岗位变更。来源原始空值仍由 job_source_records 如实保留。
    if not f_industry and (cur["industry"] or "").strip():
        f_industry = (cur["industry"] or "").strip()
        f_industry_basis = (cur["industry_basis"] or "").strip()
    elif not f_industry_basis:
        f_industry_basis = (cur["industry_basis"] or "").strip()
    if not f_company_nature and (cur["company_nature"] or "").strip():
        f_company_nature = (cur["company_nature"] or "").strip()
        f_company_nature_basis = (cur["company_nature_basis"] or "").strip()
    elif not f_company_nature_basis:
        f_company_nature_basis = (cur["company_nature_basis"] or "").strip()
    if not f_recruit and (cur["recruit_status"] or "").strip():
        # A missing status cell is not evidence that a previously explicit
        # closure has been reversed. Reopening requires a new explicit status.
        f_recruit = (cur["recruit_status"] or "").strip()
        st, dl = classify_deadline(
            f_dl_at, dl_raw, dl_ev, recruit_status=f_recruit)
    # A sparse or older spreadsheet row may enrich one field while omitting
    # others.  Empty values are never destructive evidence.
    preserve_pairs = (
        ("company", "f_company"), ("position", "f_position"),
        ("location", "f_location"), ("batch", "f_batch"),
        ("requirements", "f_requirements"), ("apply_url", "f_apply"),
        ("apply_instruction", "f_instruction"), ("notice_url", "f_notice"),
        ("deadline_at", "f_dl_at"), ("deadline_raw", "dl_raw"),
        ("deadline_evidence", "dl_ev"), ("source_job_id", "f_source_job_id"),
        ("requisition_id", "f_requisition_id"),
        ("canonical_url", "f_canonical_url"),
        ("company_domain", "f_company_domain"),
    )
    values = {
        "f_company": f_company, "f_position": f_position,
        "f_location": f_location, "f_batch": f_batch,
        "f_requirements": f_requirements, "f_apply": f_apply,
        "f_instruction": f_instruction, "f_notice": f_notice,
        "f_dl_at": f_dl_at, "dl_raw": dl_raw, "dl_ev": dl_ev,
        "f_source_job_id": f_source_job_id,
        "f_requisition_id": f_requisition_id,
        "f_canonical_url": f_canonical_url,
        "f_company_domain": f_company_domain,
    }
    for db_field, local_name in preserve_pairs:
        if not str(values[local_name] or "").strip():
            values[local_name] = cur[db_field] or ""
    f_company = values["f_company"]
    f_position = values["f_position"]
    f_location = values["f_location"]
    f_batch = values["f_batch"]
    f_requirements = values["f_requirements"]
    f_apply = values["f_apply"]
    f_instruction = values["f_instruction"]
    f_notice = values["f_notice"]
    f_dl_at = values["f_dl_at"]
    dl_raw = values["dl_raw"]
    dl_ev = values["dl_ev"]
    f_source_job_id = values["f_source_job_id"]
    f_requisition_id = values["f_requisition_id"]
    f_canonical_url = values["f_canonical_url"]
    f_company_domain = values["f_company_domain"]
    if f_jiebie in ("", "[]") and (cur["jiebie_years"] or "").strip():
        f_jiebie = cur["jiebie_years"]
    f_normalized_position = opening_normalization.normalize_position(f_position)
    f_normalized_location = normalize_job_location(f_location)
    f_body_fingerprint = job_body_fingerprint(
        f_position, f_location, f_requirements)
    st, dl = classify_deadline(
        f_dl_at, dl_raw, dl_ev, recruit_status=f_recruit)
    # sources 集合合并(不被最后来源覆盖)
    try:
        exist_sources = json.loads(cur["sources"]) if cur["sources"] else []
    except Exception:
        exist_sources = []
    merged_sources = sorted(set(exist_sources) | set(incoming_sources))
    sources_changed = set(exist_sources) != set(merged_sources)
    def _json_set(value):
        if not value:
            return set()
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except Exception:
                value = [value]
        return {str(item).strip() for item in (value or []) if str(item).strip()}
    merged_discovery = sorted(_json_set(cur["discovery_sources"]) | set(incoming_discovery))
    merged_verification = sorted(_json_set(cur["verification_sources"]) | set(incoming_verification))
    enterprise_fields = enterprise_access.normalize_storage_fields(j, dict(cur))
    identity_changed = any((
        _norm_ws(cur["source_job_id"] or "") != _norm_ws(f_source_job_id),
        _norm_ws(cur["requisition_id"] or "") != _norm_ws(f_requisition_id),
        _norm_ws(cur["canonical_url"] or "") != _norm_ws(f_canonical_url),
        _norm_ws(cur["company_domain"] or "") != _norm_ws(f_company_domain),
        _norm_ws(cur["normalized_position"] or "") != _norm_ws(f_normalized_position),
        _norm_ws(cur["normalized_location"] or "") != _norm_ws(f_normalized_location),
        _norm_ws(cur["body_fingerprint"] or "") != _norm_ws(f_body_fingerprint),
        _json_set(cur["discovery_sources"]) != set(merged_discovery),
        _json_set(cur["verification_sources"]) != set(merged_verification),
    ))
    # 全字段变化检测(文本字段去空白归一化; 记录 old+new)
    _txt = ("company", "position", "location", "requirements", "industry", "industry_basis",
            "company_nature", "company_nature_basis", "batch", "enterprise_nature",
            "enterprise_nature_evidence_type", "enterprise_nature_evidence_url",
            "enterprise_nature_evidence_detail", "enterprise_nature_evidence_captured_at",
            "enterprise_nature_rule_version")
    incoming = {"company": f_company, "position": f_position, "location": f_location,
                "industry": f_industry, "industry_basis": f_industry_basis,
                "company_nature": f_company_nature, "company_nature_basis": f_company_nature_basis,
                "batch": f_batch, "jiebie_years": f_jiebie,
                "requirements": f_requirements, "apply_url": f_apply, "apply_instruction": f_instruction, "notice_url": f_notice,
                "deadline_at": f_dl_at, "deadline_raw": dl_raw, "deadline_evidence": dl_ev,
                "deadline_status": st, "days_left": dl, "recruit_status": f_recruit,
                "source_job_id": f_source_job_id, "requisition_id": f_requisition_id,
                "canonical_url": f_canonical_url, "company_domain": f_company_domain,
                "normalized_position": f_normalized_position, "normalized_location": f_normalized_location,
                "body_fingerprint": f_body_fingerprint,
                "discovery_sources": json.dumps(merged_discovery, ensure_ascii=False),
                "verification_sources": json.dumps(merged_verification, ensure_ascii=False),
                **enterprise_fields}
    cur_map = {"company": cur["company"] or "", "position": cur["position"] or "", "location": cur["location"] or "",
               "industry": cur["industry"] or "", "industry_basis": cur["industry_basis"] or "",
               "company_nature": cur["company_nature"] or "", "company_nature_basis": cur["company_nature_basis"] or "",
               "batch": cur["batch"] or "", "jiebie_years": cur["jiebie_years"] or "[]",
               "requirements": cur["requirements"] or "", "apply_url": cur["apply_url"] or "", "apply_instruction": cur["apply_instruction"] or "", "notice_url": cur["notice_url"] or "",
               "deadline_at": cur["deadline_at"] or "", "deadline_raw": cur["deadline_raw"] or "", "deadline_evidence": cur["deadline_evidence"] or "",
               "deadline_status": cur["deadline_status"] or "", "days_left": cur["days_left"], "recruit_status": cur["recruit_status"] or "",
               "source_job_id": cur["source_job_id"] or "", "requisition_id": cur["requisition_id"] or "",
               "canonical_url": cur["canonical_url"] or "", "company_domain": cur["company_domain"] or "",
               "normalized_position": cur["normalized_position"] or "", "normalized_location": cur["normalized_location"] or "",
               "body_fingerprint": cur["body_fingerprint"] or "",
               "discovery_sources": cur["discovery_sources"] or "[]",
               "verification_sources": cur["verification_sources"] or "[]",
               "enterprise_nature": cur["enterprise_nature"] or "UNKNOWN",
               "enterprise_nature_evidence_type": cur["enterprise_nature_evidence_type"] or "",
               "enterprise_nature_evidence_url": cur["enterprise_nature_evidence_url"] or "",
               "enterprise_nature_evidence_detail": cur["enterprise_nature_evidence_detail"] or "",
               "enterprise_nature_evidence_captured_at": cur["enterprise_nature_evidence_captured_at"] or "",
               "enterprise_nature_evidence_confidence": cur["enterprise_nature_evidence_confidence"] or 0,
               "enterprise_nature_rule_version": cur["enterprise_nature_rule_version"] or ""}
    diffs = {}
    for k, v in incoming.items():
        old = cur_map[k]
        if k in _txt:
            changed = _norm_ws(old) != _norm_ws(v)
        elif k == "jiebie_years":
            changed = _norm_ws(re.sub(r'[\s\[\]"]', "", old or "")) != _norm_ws(re.sub(r'[\s\[\]"]', "", v or ""))
        elif k == "days_left":
            changed = (old if old is not None else None) != (v if v is not None else None)
        else:
            changed = (old or "") != (v or "")
        if changed:
            diffs[k] = {"old": old, "new": v}
    if sources_changed:
        diffs["sources"] = {"old": exist_sources, "new": merged_sources}
    if identity_changed:
        diffs["canonical_identity"] = {
            "old": {
                "source_job_id": cur["source_job_id"] or "",
                "requisition_id": cur["requisition_id"] or "",
                "canonical_url": cur["canonical_url"] or "",
                "company_domain": cur["company_domain"] or "",
            },
            "new": {
                "source_job_id": f_source_job_id,
                "requisition_id": f_requisition_id,
                "canonical_url": f_canonical_url,
                "company_domain": f_company_domain,
            },
        }
    if diffs:
        jv = cur["job_version"] + 1
        c.execute("""UPDATE jobs SET company=?,position=?,location=?,industry=?,industry_basis=?,
                     company_nature=?,company_nature_basis=?,batch=?,jiebie_years=?,
                     requirements=?,apply_url=?,apply_instruction=?,notice_url=?,deadline_status=?,days_left=?,deadline_at=?,
                     deadline_raw=?,deadline_evidence=?,recruit_status=?,job_version=?,last_change_at=?,sources=?,
                     record_kind=?,job_collection=?,source_job_id=?,requisition_id=?,canonical_url=?,company_domain=?,
                     normalized_position=?,normalized_location=?,body_fingerprint=?,discovery_sources=?,verification_sources=?
                     WHERE job_id=?""",
                  (f_company, f_position, f_location, f_industry, f_industry_basis,
                   f_company_nature, f_company_nature_basis, f_batch, f_jiebie,
                   f_requirements, f_apply, f_instruction, f_notice, st, dl, f_dl_at, dl_raw, dl_ev, f_recruit,
                   jv, ts, json.dumps(merged_sources, ensure_ascii=False), f_record_kind,
                   1 if f_record_kind == "collection" else 0, f_source_job_id, f_requisition_id,
                   f_canonical_url, f_company_domain, f_normalized_position, f_normalized_location,
                   f_body_fingerprint, json.dumps(merged_discovery, ensure_ascii=False),
                   json.dumps(merged_verification, ensure_ascii=False), j["job_id"]))
        c.execute("""UPDATE jobs SET enterprise_nature=?,enterprise_nature_evidence_type=?,
                     enterprise_nature_evidence_url=?,enterprise_nature_evidence_detail=?,
                     enterprise_nature_evidence_captured_at=?,enterprise_nature_evidence_confidence=?,
                     enterprise_nature_rule_version=? WHERE job_id=?""",
                  tuple(enterprise_fields[key] for key in (
                      "enterprise_nature", "enterprise_nature_evidence_type",
                      "enterprise_nature_evidence_url", "enterprise_nature_evidence_detail",
                      "enterprise_nature_evidence_captured_at",
                      "enterprise_nature_evidence_confidence",
                      "enterprise_nature_rule_version")) + (j["job_id"],))
        if record_diff:
            c.execute("INSERT INTO job_diff_log(job_id,change_type,changed_fields,at) VALUES(?,?,?,?)",
                      (j["job_id"], "changed", json.dumps(diffs, ensure_ascii=False), ts))
    _persist_position_classification(c, j["job_id"], f_position, ts)
    refresh_job_user_display_status(c, j["job_id"], ts)
    _upsert_source_record(c, j["job_id"], incoming_sources, j, ts, source_records=source_records)
    c.execute("""UPDATE job_openings SET deadline_status=?,deadline_at=?,updated_at=?
                 WHERE parent_job_id=?""", (st, f_dl_at, ts, j["job_id"]))
    if own_connection:
        if diffs:
            bump_catalog_data_generation(c)
        c.commit()
        c.close()
    return "changed" if diffs else "unchanged"

def get_jobs_index():
    """返回现有岗位索引(验收 #一.2 reconcile 分类用):
    {ids: set(job_id), by_apply_url: {url_lower: [job_id]}, by_cp: {norm_company|norm_position: [job_id]}}"""
    c = conn()
    rows = c.execute("SELECT job_id,company,position,apply_url FROM jobs").fetchall()
    c.close()
    by_apply = {}; by_cp = {}; ids = set()
    for r in rows:
        ids.add(r["job_id"])
        au = (r["apply_url"] or "").strip().lower()
        if au.startswith("http"):
            by_apply.setdefault(au, []).append(r["job_id"])
        cp = _norm_ws(r["company"]) + "|" + _norm_ws(r["position"])
        by_cp.setdefault(cp, []).append(r["job_id"])
    return {"ids": ids, "by_apply_url": by_apply, "by_cp": by_cp}

def get_job_minimal(job_id):
    """取单岗位关键字段(reconcile 分类用)。"""
    c = conn()
    r = c.execute("SELECT job_id,company,position,apply_url,deadline_status FROM jobs WHERE job_id=?", (job_id,)).fetchone()
    c.close()
    return dict(r) if r else None

def close_job_by_multisource(job_id, reason="多来源联合证据满足关闭规则"):
    """仅在多来源联合证据下标记岗位关闭(验收 #一.5)。
    单一来源失败/消失不得调用此函数。
    """
    c = conn(); ts = now_iso()
    c.execute("UPDATE jobs SET deadline_status='OFFICIAL_CLOSED', days_left=0, last_change_at=?, job_version=job_version+1 WHERE job_id=?",
              (ts, job_id))
    c.execute("INSERT INTO job_diff_log(job_id,change_type,changed_fields,at) VALUES(?,?,?,?)",
              (job_id, "closed", json.dumps({"reason": reason}, ensure_ascii=False), ts))
    bump_catalog_data_generation(c)
    c.commit(); c.close()

def import_baseline_jobs(jobs):
    """首次导入真实基线池: 写入岗位但不写今日新增日志(符合「首次导入只建基线」)。
    返回 (new, unchanged) 计数。
    """
    new_n = unchanged_n = 0
    catalog_changed = False
    c = conn()
    try:
        for j in jobs:
            r = upsert_job(j, record_diff=False, connection=c)
            if r == "new":
                new_n += 1
            else:
                unchanged_n += 1
            catalog_changed = catalog_changed or r != "unchanged"
        if catalog_changed:
            bump_catalog_data_generation(c)
        c.commit()
        return new_n, unchanged_n
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()

def get_jobs(limit=None):
    c = conn()
    q = "SELECT * FROM jobs ORDER BY company, position"
    if limit: q += f" LIMIT {int(limit)}"
    rows = c.execute(q).fetchall(); c.close()
    return [dict(r) for r in rows]


def get_jobs_batch(after=None, limit=500):
    """Keyset page of scoring inputs; never materializes the full catalog."""
    size = max(1, min(int(limit), 2000))
    c = conn()
    if after:
        rows = c.execute("""SELECT * FROM jobs
            WHERE (company > ? OR (company = ? AND position > ?)
              OR (company = ? AND position = ? AND job_id > ?))
            ORDER BY company,position,job_id LIMIT ?""",
            (after[0], after[0], after[1], after[0], after[1], after[2], size)).fetchall()
    else:
        rows = c.execute("SELECT * FROM jobs ORDER BY company,position,job_id LIMIT ?", (size,)).fetchall()
    c.close()
    items = [dict(row) for row in rows]
    cursor = None
    if items:
        last = items[-1]
        cursor = (last.get("company") or "", last.get("position") or "", last["job_id"])
    return items, cursor

def get_jobs_paginated(page=1, page_size=None):
    """分页获取岗位(防止一次性返回全量池); 默认 20, 最大 50。返回 (items, total, page, page_size)。"""
    if page_size is None: page_size = config.DEFAULT_PAGE_SIZE
    page_size = max(1, min(int(page_size), config.ABUSE_PAGE_SIZE))
    page = max(1, int(page))
    c = conn()
    total = c.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    rows = c.execute("SELECT * FROM jobs ORDER BY company, position LIMIT ? OFFSET ?",
                     (page_size, (page-1)*page_size)).fetchall()
    c.close()
    return [dict(r) for r in rows], total, page, page_size

def count_jobs():
    c = conn(); n = c.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]; c.close(); return n

def count_active_jobs():
    """统计仍开放(可推荐)的岗位数。UNKNOWN(截止未知)视为仍可能在招, 但诚实标注, 不并入 ROLLING。"""
    c = conn()
    n = c.execute("SELECT COUNT(*) FROM jobs WHERE deadline_status IN ('OPEN','CLOSING_SOON','DUE_TODAY','ROLLING','UNKNOWN')").fetchone()[0]
    c.close(); return n


VERIFIED_COMPANY_NATURES = {
    "央企", "国企", "央国企", "民营企业", "外资企业", "合资企业", "事业单位",
    "政府机关", "社会组织", "上市公司", "其他",
}


def verify_company_facts(company, industry, company_nature, evidence_url, evidence_title="", verified_by="admin"):
    """用明确证据核验企业字段并传播到公司名完全一致的招聘信息。

    不根据公司名称猜测性质；已有不同性质时拒绝覆盖，交给管理员处理冲突。
    """
    company = str(company or "").strip()
    industry = clean_industry_label(str(industry or "").strip())
    company_nature = str(company_nature or "").strip()
    evidence_url = str(evidence_url or "").strip()
    if len(company) < 2:
        return "invalid_company", 0
    if company_nature and company_nature not in VERIFIED_COMPANY_NATURES:
        return "invalid_company_nature", 0
    if not re.match(r"^https?://[^\s]+$", evidence_url):
        return "invalid_evidence_url", 0
    if not industry and not company_nature:
        return "empty_facts", 0
    key = hashlib.sha256(re.sub(r"\s+", "", company).lower().encode("utf-8")).hexdigest()[:32]
    c = conn()
    conflicts = c.execute("""SELECT COUNT(*) FROM jobs WHERE TRIM(company)=?
        AND TRIM(COALESCE(company_nature,''))<>'' AND TRIM(company_nature)<>?""",
        (company, company_nature)).fetchone()[0] if company_nature else 0
    if conflicts:
        c.close()
        return "nature_conflict", conflicts
    ts = now_iso()
    c.execute("""INSERT INTO company_verifications(
        company_key,company_name,industry,company_nature,evidence_url,evidence_title,verified_at,verified_by)
        VALUES(?,?,?,?,?,?,?,?)
        ON CONFLICT(company_key) DO UPDATE SET
          company_name=excluded.company_name,industry=excluded.industry,
          company_nature=excluded.company_nature,evidence_url=excluded.evidence_url,
          evidence_title=excluded.evidence_title,verified_at=excluded.verified_at,
          verified_by=excluded.verified_by""", (key, company, industry, company_nature, evidence_url,
                                     str(evidence_title or "").strip()[:240], ts, str(verified_by or "admin")[:80]))
    assignments, values = [], []
    if industry:
        # 管理员已经提交了可追溯证据时，以核验值修正旧规则误分；
        # 例如旧数据曾把“事业单位”误放进了行业列。
        assignments.append("industry=?")
        values.append(industry)
    if company_nature:
        assignments += ["company_nature=?", "company_nature_basis='verified_registry'"]
        values.append(company_nature)
    values.append(company)
    result = c.execute("UPDATE jobs SET " + ",".join(assignments) + " WHERE TRIM(company)=?", values)
    affected = result.rowcount
    c.commit(); c.close()
    return "ok", affected


def company_verification_coverage():
    c = conn()
    result = dict(c.execute("""SELECT COUNT(*) AS total,
        SUM(CASE WHEN TRIM(COALESCE(industry,''))<>'' THEN 1 ELSE 0 END) AS industry_known,
        SUM(CASE WHEN TRIM(COALESCE(company_nature,''))<>'' THEN 1 ELSE 0 END) AS nature_known,
        SUM(CASE WHEN company_nature_basis='verified_registry' THEN 1 ELSE 0 END) AS registry_verified
        FROM jobs""").fetchone())
    result["verified_companies"] = c.execute("SELECT COUNT(*) FROM company_verifications").fetchone()[0]
    c.close()
    return result

def search_jobs(filters=None, page=1, page_size=None):
    """共享岗位池搜索/过滤(用于「全部岗位」页)。
    filters: company/location/jiebie/position/deadline_status(可多值, 逗号分隔)。
    返回 (items, total, page, page_size)。按公司分组友好排序(company, position)。
    """
    filters = filters or {}
    if page_size is None: page_size = config.DEFAULT_PAGE_SIZE
    page_size = max(1, min(int(page_size), config.ABUSE_PAGE_SIZE))
    page = max(1, int(page))
    c = conn()
    where, params = [], []
    if filters.get("keyword"):
        keyword = "%" + filters["keyword"] + "%"
        where.append("(company LIKE ? OR position LIKE ? OR location LIKE ? OR industry LIKE ? OR company_nature LIKE ? OR batch LIKE ? OR requirements LIKE ? OR e.description LIKE ? OR t.company_zh LIKE ? OR t.position_zh LIKE ? OR t.location_zh LIKE ? OR t.requirements_zh LIKE ?)")
        params += [keyword] * 12
    if filters.get("company"):
        where.append("(company LIKE ? OR t.company_zh LIKE ?)")
        value = "%" + filters["company"] + "%"
        params += [value, value]
    if filters.get("location"):
        where.append("(location LIKE ? OR t.location_zh LIKE ?)")
        value = "%" + filters["location"] + "%"
        params += [value, value]
    if filters.get("position"):
        where.append("(position LIKE ? OR industry LIKE ? OR requirements LIKE ? OR e.description LIKE ? OR t.position_zh LIKE ? OR t.requirements_zh LIKE ?)")
        params += ["%" + filters["position"] + "%"] * 6
    if filters.get("industry"):
        where.append("industry LIKE ?"); params.append("%" + filters["industry"] + "%")
    if filters.get("company_nature"):
        where.append("company_nature LIKE ?"); params.append("%" + filters["company_nature"] + "%")
    if filters.get("batch"):
        where.append("batch LIKE ?"); params.append("%" + filters["batch"] + "%")
    if filters.get("jiebie"):
        where.append("jiebie_years LIKE ?"); params.append("%" + filters["jiebie"] + "%")
    if filters.get("record_kind") in ("atomic", "collection", "unresolved"):
        where.append("record_kind=?"); params.append(filters["record_kind"])
    if filters.get("deadline_status"):
        vals = [v.strip() for v in filters["deadline_status"].split(",") if v.strip()]
        if vals:
            ph = ",".join("?" * len(vals)); where.append(f"deadline_status IN ({ph})"); params += vals
    if filters.get("source"):
        where.append("sources LIKE ?"); params.append('%"' + filters["source"] + '"%')
    if filters.get("app_status") and filters.get("_uid"):
        if filters["app_status"] == "none":
            where.append("NOT EXISTS(SELECT 1 FROM applications a WHERE a.user_id=? AND a.job_id=jobs.job_id)"); params.append(filters["_uid"])
        else:
            where.append("EXISTS(SELECT 1 FROM applications a WHERE a.user_id=? AND a.job_id=jobs.job_id AND a.status=?)"); params += [filters["_uid"], filters["app_status"]]
    if filters.get("rec_level") and filters.get("_uid"):
        where.append("EXISTS(SELECT 1 FROM user_job_matches m WHERE m.user_id=? AND m.job_id=jobs.job_id AND m.rec_level=?)"); params += [filters["_uid"], filters["rec_level"]]
    enrichment_fields = """e.description AS enriched_requirements,e.salary_text,e.education_text,
        e.experience_text,e.employment_type,e.skills,e.date_posted,e.valid_through,
        CASE WHEN e.status='enriched' THEN e.fetched_at ELSE NULL END AS enriched_at,
        e.source_url AS enrichment_source_url,e.status AS enrichment_status,e.error_code AS enrichment_error"""
    translation_fields = """t.company_zh,t.position_zh,t.location_zh,t.requirements_zh,t.translation_mode"""
    from_sql = """ FROM jobs
        LEFT JOIN job_enrichments e ON e.job_id=jobs.job_id
        LEFT JOIN job_translations t ON t.job_id=jobs.job_id"""
    sql = "SELECT jobs.*," + enrichment_fields + "," + translation_fields + from_sql
    if where: sql += " WHERE " + " AND ".join(where)
    sort_sql = {"deadline":"CASE WHEN days_left IS NULL THEN 1 ELSE 0 END, days_left ASC",
                "updated":"last_change_at DESC",
                "complete":"CASE WHEN TRIM(COALESCE(company,''))='' OR TRIM(COALESCE(position,''))='' OR TRIM(COALESCE(location,''))='' THEN 1 ELSE 0 END, LENGTH(position), last_change_at DESC",
                "company":"company, position",
                "recommended":"CASE WHEN TRIM(COALESCE(position,''))='' THEN 3 WHEN LENGTH(position) BETWEEN 4 AND 60 AND position NOT LIKE '%;%' AND position NOT LIKE '%；%' AND position NOT LIKE '%,%' AND position NOT LIKE '%，%' AND position NOT LIKE '%、%' AND INSTR(position,CHAR(10))=0 THEN 0 WHEN LENGTH(position)<=120 THEN 1 ELSE 2 END, CASE WHEN deadline_status IN ('EXPIRED','OFFICIAL_CLOSED') THEN 1 ELSE 0 END, last_change_at DESC"}
    sql += " ORDER BY " + sort_sql.get(filters.get("sort"), sort_sql["recommended"])
    total = c.execute("SELECT COUNT(*)" + from_sql + (" WHERE " + " AND ".join(where) if where else ""), params).fetchone()[0]
    rows = c.execute(sql + " LIMIT ? OFFSET ?", params + [page_size, (page-1)*page_size]).fetchall()
    c.close()
    return [dict(r) for r in rows], total, page, page_size

def _subject_opportunity_projection_cte(source="raw_opportunities", formal_hybrid=False,
                                        slim=False, governance_facts_available=False):
    explicit = ",".join("'" + value + "'" for value in company_org.EXPLICIT_STATUSES)
    fallback_quality = " AND ".join(_company_identity_predicates(
        "entity", include_non_public=False))
    fallback_cte = ""
    fallback_id = "company_key(source.company)"
    if formal_hybrid:
        fallback_cte = """,
    subject_fallback_candidates AS (
        SELECT source.job_id,MIN(fusion.canonical_employer_id)
                 AS canonical_employer_id,
               MAX(fusion.canonical_employer_id)
                 AS canonical_employer_id_max
          FROM """ + source + """ source
          JOIN fusion_canonical_jobs fusion
            ON fusion.production_job_id=source.root_job_id
         WHERE TRIM(COALESCE(fusion.canonical_employer_id,''))<>''
         GROUP BY source.job_id
    )"""
        fallback_id = """CASE
            WHEN fallback.canonical_employer_id=fallback.canonical_employer_id_max
            THEN fallback.canonical_employer_id ELSE NULL END"""
    fallback_join = ("""LEFT JOIN subject_fallback_candidates fallback
            ON fallback.job_id=source.job_id""" if formal_hybrid else "")
    # The confirmed assignment table is intentionally tiny, but the old OR
    # join built a candidate row and a window rank for every matching opening.
    # PostgreSQL can preserve the exact-job-before-root priority with two
    # bounded DISTINCT ON maps followed by equality joins. Keep the original
    # candidate CTE for SQLite, whose SQL dialect lacks DISTINCT ON.
    if db.database_backend(DB_PATH) == "postgresql":
        assignment_candidates = f""",
    subject_assignment_by_job AS (
        SELECT DISTINCT ON (a.canonical_job_id)
               a.canonical_job_id AS assignment_job_id,
               a.assignment_id,a.canonical_employer_id,
               a.recruiting_organization_id,a.job_display_subject,a.raw_source_name
          FROM job_subject_assignments a
         WHERE a.assignment_status='CONFIRMED'
           AND TRIM(COALESCE(a.canonical_job_id,''))<>''
         ORDER BY a.canonical_job_id,a.assignment_id
    ),
    subject_assignment_by_root AS (
        SELECT DISTINCT ON (a.root_job_id)
               a.root_job_id AS assignment_root_job_id,
               a.assignment_id,a.canonical_employer_id,
               a.recruiting_organization_id,a.job_display_subject,a.raw_source_name
          FROM job_subject_assignments a
         WHERE a.assignment_status='CONFIRMED'
           AND TRIM(COALESCE(a.root_job_id,''))<>''
         ORDER BY a.root_job_id,a.assignment_id
    ),
    subject_assignment_candidates AS (
        SELECT source.job_id,
               COALESCE(exact.assignment_id,root.assignment_id) AS assignment_id,
               COALESCE(exact.canonical_employer_id,root.canonical_employer_id)
                 AS canonical_employer_id,
               COALESCE(exact.recruiting_organization_id,root.recruiting_organization_id)
                 AS recruiting_organization_id,
               COALESCE(exact.job_display_subject,root.job_display_subject)
                 AS job_display_subject,
               COALESCE(exact.raw_source_name,root.raw_source_name) AS raw_source_name,
               CASE WHEN COALESCE(exact.assignment_id,root.assignment_id) IS NOT NULL
                    THEN 1 ELSE NULL END AS assignment_rank
          FROM {source} source
          LEFT JOIN subject_assignment_by_job exact
            ON exact.assignment_job_id=source.job_id
          LEFT JOIN subject_assignment_by_root root
            ON root.assignment_root_job_id=source.root_job_id
           AND exact.assignment_id IS NULL
    )"""
    else:
        assignment_candidates = f""",
    subject_assignment_candidates AS (
        SELECT source.job_id,a.assignment_id,a.canonical_employer_id,
               a.recruiting_organization_id,a.job_display_subject,a.raw_source_name,
               ROW_NUMBER() OVER (
                 PARTITION BY source.job_id
                 ORDER BY CASE WHEN a.canonical_job_id=source.job_id THEN 0 ELSE 1 END,
                          a.assignment_id
               ) AS assignment_rank
          FROM {source} source
          JOIN job_subject_assignments a
            ON a.assignment_status='CONFIRMED'
           AND (a.canonical_job_id=source.job_id OR a.root_job_id=source.root_job_id)
    )"""
    source_projection = "source.*"
    if slim:
        source_projection = """source.job_id,source.root_job_id,
               source.company,source.position,source.location,
               source._governance_raw_location,
               source.job_work_location_status,
               source.job_work_location_governance_fact_present,source.industry,
               source.batch,source.jiebie_years,source.requirements,source.apply_url,
               source.deadline_status,source.days_left,source.deadline_at,
               source.first_seen_at,source.last_change_at,source.sources,
               source.user_display_status,source.data_quality,source.recruit_status,
               source.record_kind,source.company_nature,source.industry_basis,
               source.company_nature_basis,source.parent_job_id,
               source.recommendation_target,source.opening_quality,
               source.opening_confidence,source.position_scope,
               source.information_status,source.information_reason"""
    if governance_facts_available:
        governance_industry = (
            "(SELECT COALESCE(NULLIF(gf.display_value,''),gf.normalized_value) FROM governance_facts gf "
            "WHERE gf.subject_type='company' AND gf.subject_id=entity.employer_id "
            "AND gf.field_name='industry' AND gf.status='CONFIRMED' "
            "ORDER BY gf.version DESC LIMIT 1)"
        )
        governance_industry_status = (
            "(SELECT gf.status FROM governance_facts gf "
            "WHERE gf.subject_type='company' AND gf.subject_id=entity.employer_id "
            "AND gf.field_name='industry' ORDER BY gf.version DESC LIMIT 1)"
        )
        governance_nature_status = (
            "CASE WHEN (SELECT gf.status FROM governance_facts gf "
            "WHERE gf.subject_type='company' AND gf.subject_id=entity.employer_id "
            "AND gf.field_name='enterprise_nature' ORDER BY gf.version DESC LIMIT 1)='CONFIRMED' "
            "THEN 'MANUAL_CONFIRMED' ELSE COALESCE(NULLIF((SELECT gf.status FROM governance_facts gf "
            "WHERE gf.subject_type='company' AND gf.subject_id=entity.employer_id "
            "AND gf.field_name='enterprise_nature' ORDER BY gf.version DESC LIMIT 1),''), "
            "COALESCE(NULLIF(entity.enterprise_nature_status,''),'PENDING_REVIEW')) END"
        )
        governance_nature = (
            "(SELECT gf.normalized_value FROM governance_facts gf "
            "WHERE gf.subject_type='company' AND gf.subject_id=entity.employer_id "
            "AND gf.field_name='enterprise_nature' AND gf.status='CONFIRMED' "
            "ORDER BY gf.version DESC LIMIT 1)"
        )
    else:
        governance_industry = "NULL"
        governance_industry_status = "NULL"
        governance_nature_status = "COALESCE(NULLIF(entity.enterprise_nature_status,''),'PENDING_REVIEW')"
        governance_nature = "NULL"
    return assignment_candidates + fallback_cte + """,
    opportunities AS (
        SELECT """ + source_projection + """,
               entity.employer_id AS canonical_employer_id,
               COALESCE(NULLIF(entity.canonical_name,''),source.company)
                 AS canonical_employer_name,
               COALESCE(NULLIF(entity.entity_type,''),'OTHER') AS entity_type,
               """ + governance_industry + """ AS governance_industry,
               """ + governance_industry_status + """ AS governance_industry_status,
               CASE WHEN """ + governance_nature_status + """ IN (""" + explicit + """)
                    THEN COALESCE(NULLIF(""" + governance_nature + """,''),entity.enterprise_nature)
                    ELSE NULL END AS canonical_enterprise_nature,
               """ + governance_nature_status + """ AS enterprise_nature_status,
               organization.recruiting_organization_id,
               organization.full_name AS recruiting_organization_name,
               organization.organization_type AS recruiting_organization_type,
               COALESCE(NULLIF(assignment.job_display_subject,''),source.company)
                 AS job_display_subject,
               source.company AS source_display_subject
          FROM """ + source + """ source
          LEFT JOIN subject_assignment_candidates assignment
            ON assignment.job_id=source.job_id AND assignment.assignment_rank=1
          """ + fallback_join + """
          LEFT JOIN employer_entities entity
            ON entity.employer_id=COALESCE(
                 assignment.canonical_employer_id,""" + fallback_id + """)
           AND (assignment.assignment_id IS NOT NULL OR (""" + fallback_quality + """))
          LEFT JOIN recruiting_organizations organization
            ON organization.recruiting_organization_id=assignment.recruiting_organization_id
    )"""


def _opportunity_cte(hybrid=False, location_terms=(), location_indexed=False,
                     slim=False, selected_job_ids=(), preselected_hybrid=False,
                     governance_facts_available=False):
    """Build the public opportunity set once for jobs, employers and audits.

    Confirmed fusion membership is derived from preserved raw provenance.  A
    canonical representative is selected only among roots that are already
    publishable, so deduplication can never hide a canonical group whose stored
    production representative is still a governance-only record.
    """
    location_terms = tuple(str(value) for value in (location_terms or ()) if str(value))
    location_literals = ",".join(
        "'" + value.replace("'", "''") + "'" for value in location_terms)
    location_filter_cte = ""
    location_jobs_join = ""
    location_openings_join = ""
    location_jobs_where = ""
    location_openings_where = ""
    selected_job_ids = tuple(dict.fromkeys(
        str(value) for value in (selected_job_ids or ()) if str(value)))
    selected_jobs_where = ""
    selected_openings_where = ""
    if selected_job_ids:
        selected_literals = ",".join(
            "'" + value.replace("'", "''") + "'" for value in selected_job_ids)
        selected_jobs_where = "AND jobs.job_id IN (" + selected_literals + ")"
        selected_openings_where = "AND o.opening_id IN (" + selected_literals + ")"
    if location_terms and governance_facts_available:
        job_clauses = []
        opening_clauses = []
        for value in location_terms:
            literal = "'%' || '" + value.replace("'", "''") + "' || '%'"
            job_clauses.append(
                "(EXISTS (SELECT 1 FROM governance_facts gf "
                "WHERE gf.subject_type='job' AND gf.subject_id=jobs.job_id "
                "AND gf.field_name='job_work_location' AND gf.status='CONFIRMED' "
                "AND gf.normalized_value LIKE " + literal + ") OR "
                "(NOT EXISTS (SELECT 1 FROM governance_facts gf WHERE gf.subject_type='job' "
                "AND gf.subject_id=jobs.job_id AND gf.field_name='job_work_location') "
                "AND jobs.location LIKE " + literal + "))")
            opening_clauses.append(
                "(EXISTS (SELECT 1 FROM governance_facts gf WHERE gf.subject_type='job' "
                "AND gf.subject_id=o.opening_id AND gf.field_name='job_work_location' "
                "AND gf.status='CONFIRMED' AND gf.normalized_value LIKE " + literal + ") OR "
                "(NOT EXISTS (SELECT 1 FROM governance_facts gf WHERE gf.subject_type='job' "
                "AND gf.subject_id=o.opening_id AND gf.field_name='job_work_location') "
                "AND COALESCE(o.location,p.location) LIKE " + literal + "))")
        location_jobs_where = "AND (" + " OR ".join(job_clauses) + ")"
        location_openings_where = "AND (" + " OR ".join(opening_clauses) + ")"
    elif location_terms and location_indexed:
        location_filter_cte = f"""location_filter_ids AS (
        SELECT DISTINCT job_id
          FROM job_location_terms
         WHERE location_term IN ({location_literals})
    ), """
        location_jobs_join = "JOIN location_filter_ids location_filter ON location_filter.job_id=jobs.job_id"
        location_openings_join = "JOIN location_filter_ids location_filter ON location_filter.job_id=o.opening_id"
    elif location_terms:
        job_clauses = []
        opening_clauses = []
        for value in location_terms:
            literal = "'%' || '" + value.replace("'", "''") + "' || '%'"
            job_clauses.append(
                "(jobs.location LIKE " + literal + " OR EXISTS (SELECT 1 FROM job_translations jt "
                "WHERE jt.job_id=jobs.job_id AND jt.location_zh LIKE " + literal + "))")
            opening_clauses.append(
                "(o.location LIKE " + literal + " OR p.location LIKE " + literal + " OR EXISTS "
                "(SELECT 1 FROM job_translations jt WHERE jt.job_id=o.opening_id "
                "AND jt.location_zh LIKE " + literal + "))")
        location_jobs_where = "AND (" + " OR ".join(job_clauses) + ")"
        location_openings_where = "AND (" + " OR ".join(opening_clauses) + ")"
    omitted = "NULL" if slim else None
    job_key = omitted or "jobs.job_key"
    opening_job_key = omitted or "p.job_key"
    apply_instruction = omitted or "jobs.apply_instruction"
    opening_apply_instruction = omitted or "p.apply_instruction"
    notice_url = omitted or "jobs.notice_url"
    opening_notice_url = omitted or "p.notice_url"
    deadline_raw = omitted or "jobs.deadline_raw"
    opening_deadline_raw = omitted or "p.deadline_raw"
    deadline_evidence = omitted or "jobs.deadline_evidence"
    opening_deadline_evidence = omitted or "p.deadline_evidence"
    job_version = omitted or "jobs.job_version"
    opening_job_version = omitted or "p.job_version"
    enterprise_nature = omitted or "jobs.enterprise_nature"
    opening_enterprise_nature = omitted or "p.enterprise_nature"
    evidence_type = omitted or "jobs.enterprise_nature_evidence_type"
    opening_evidence_type = omitted or "p.enterprise_nature_evidence_type"
    evidence_url = omitted or "jobs.enterprise_nature_evidence_url"
    opening_evidence_url = omitted or "p.enterprise_nature_evidence_url"
    evidence_detail = omitted or "jobs.enterprise_nature_evidence_detail"
    opening_evidence_detail = omitted or "p.enterprise_nature_evidence_detail"
    evidence_captured_at = omitted or "jobs.enterprise_nature_evidence_captured_at"
    opening_evidence_captured_at = omitted or "p.enterprise_nature_evidence_captured_at"
    evidence_confidence = omitted or "jobs.enterprise_nature_evidence_confidence"
    opening_evidence_confidence = omitted or "p.enterprise_nature_evidence_confidence"
    nature_rule_version = omitted or "jobs.enterprise_nature_rule_version"
    opening_nature_rule_version = omitted or "p.enterprise_nature_rule_version"
    job_location_expr = "jobs.location"
    opening_location_expr = "COALESCE(NULLIF(o.location,''),p.location)"
    job_location_status_expr = "NULL"
    opening_location_status_expr = "NULL"
    job_location_fact_present_expr = "0"
    opening_location_fact_present_expr = "0"
    if governance_facts_available:
        job_location_status = (
            "(SELECT gf.status FROM governance_facts gf WHERE gf.subject_type='job' "
            "AND gf.subject_id=jobs.job_id AND gf.field_name='job_work_location' "
            "ORDER BY gf.version DESC LIMIT 1)"
        )
        opening_location_status = (
            "(SELECT gf.status FROM governance_facts gf WHERE gf.subject_type='job' "
            "AND gf.subject_id=o.opening_id AND gf.field_name='job_work_location' "
            "ORDER BY gf.version DESC LIMIT 1)"
        )
        job_location_expr = (
            "CASE WHEN " + job_location_status + "='CONFIRMED' THEN "
            "COALESCE(NULLIF((SELECT gf.display_value FROM governance_facts gf "
            "WHERE gf.subject_type='job' AND gf.subject_id=jobs.job_id "
            "AND gf.field_name='job_work_location' AND gf.status='CONFIRMED' "
            "ORDER BY gf.version DESC LIMIT 1),''),(SELECT gf.normalized_value FROM governance_facts gf "
            "WHERE gf.subject_type='job' AND gf.subject_id=jobs.job_id "
            "AND gf.field_name='job_work_location' AND gf.status='CONFIRMED' "
            "ORDER BY gf.version DESC LIMIT 1)) ELSE '" +
            governance_facts.JOB_LOCATION_PENDING_LABEL + "' END"
        )
        opening_location_expr = (
            "CASE WHEN " + opening_location_status + "='CONFIRMED' THEN "
            "COALESCE(NULLIF((SELECT gf.display_value FROM governance_facts gf "
            "WHERE gf.subject_type='job' AND gf.subject_id=o.opening_id "
            "AND gf.field_name='job_work_location' AND gf.status='CONFIRMED' "
            "ORDER BY gf.version DESC LIMIT 1),''),(SELECT gf.normalized_value FROM governance_facts gf "
            "WHERE gf.subject_type='job' AND gf.subject_id=o.opening_id "
            "AND gf.field_name='job_work_location' AND gf.status='CONFIRMED' "
            "ORDER BY gf.version DESC LIMIT 1)) ELSE '" +
            governance_facts.JOB_LOCATION_PENDING_LABEL + "' END"
        )
        job_location_status_expr = "COALESCE(" + job_location_status + ",'PENDING_REVIEW')"
        opening_location_status_expr = "COALESCE(" + opening_location_status + ",'PENDING_REVIEW')"
        job_location_fact_present_expr = (
            "CASE WHEN " + job_location_status + " IS NULL THEN 0 ELSE 1 END"
        )
        opening_location_fact_present_expr = (
            "CASE WHEN " + opening_location_status + " IS NULL THEN 0 ELSE 1 END"
        )
    base = f"""WITH {location_filter_cte}base_opportunities AS (
        SELECT jobs.job_id,jobs.job_id AS root_job_id,{job_key} AS job_key,
               CASE WHEN TRIM(COALESCE(jobs.company,''))='' THEN '企业未公开' ELSE jobs.company END AS company,
               jobs.position AS position,
               {job_location_expr} AS location,jobs.location AS _governance_raw_location,
               {job_location_status_expr} AS job_work_location_status,
               {job_location_fact_present_expr} AS job_work_location_governance_fact_present,jobs.industry,
               jobs.batch,jobs.jiebie_years,jobs.requirements,jobs.apply_url,
               {apply_instruction} AS apply_instruction,
               {notice_url} AS notice_url,jobs.deadline_status,jobs.days_left,jobs.deadline_at,
               {deadline_raw} AS deadline_raw,{deadline_evidence} AS deadline_evidence,
               {job_version} AS job_version,jobs.first_seen_at,jobs.last_change_at,jobs.sources,
               jobs.user_display_status,
               CASE WHEN COALESCE(jobs.position_is_multi_scope,
                                  is_explicit_multi_position_scope(jobs.position))=1
                    THEN '真实招聘信息已保留，岗位范围待继续细分'
                    ELSE jobs.data_quality END AS data_quality,
               jobs.recruit_status,
               CASE WHEN COALESCE(jobs.position_is_multi_scope,
                                  is_explicit_multi_position_scope(jobs.position))=1 THEN 1 ELSE 0 END AS job_collection,
               CASE WHEN COALESCE(jobs.position_is_multi_scope,
                                  is_explicit_multi_position_scope(jobs.position))=1 THEN 'collection' ELSE 'atomic' END AS record_kind,
               jobs.company_nature,
               jobs.industry_basis,jobs.company_nature_basis,
               {enterprise_nature} AS enterprise_nature,
               {evidence_type} AS enterprise_nature_evidence_type,
               {evidence_url} AS enterprise_nature_evidence_url,
               {evidence_detail} AS enterprise_nature_evidence_detail,
               {evidence_captured_at} AS enterprise_nature_evidence_captured_at,
               {evidence_confidence} AS enterprise_nature_evidence_confidence,
               {nature_rule_version} AS enterprise_nature_rule_version,
               NULL AS parent_job_id,
               CASE WHEN COALESCE(jobs.position_is_multi_scope,
                                  is_explicit_multi_position_scope(jobs.position))=1 THEN 'scope' ELSE 'atomic' END AS recommendation_target,
               CASE WHEN COALESCE(jobs.position_is_multi_scope,
                                  is_explicit_multi_position_scope(jobs.position))=1 THEN 'pending_split' ELSE 'verified_record' END AS opening_quality,
               CASE WHEN COALESCE(jobs.position_is_multi_scope,
                                  is_explicit_multi_position_scope(jobs.position))=1 THEN 0.0 ELSE 1.0 END AS opening_confidence,
               jobs.position AS position_scope,
               CASE WHEN COALESCE(jobs.position_is_multi_scope,
                                  is_explicit_multi_position_scope(jobs.position))=1
                    THEN 'position_scope_published' ELSE 'partially_public' END AS information_status,
               CASE WHEN COALESCE(jobs.position_is_multi_scope,
                                  is_explicit_multi_position_scope(jobs.position))=1
                    THEN '上游已公开多个岗位方向，正在按原文证据继续拆分'
                    ELSE '企业未公开的字段正在持续核验' END AS information_reason
        FROM jobs
        {location_jobs_join}
        WHERE NOT EXISTS (
            SELECT 1 FROM job_openings child
            WHERE child.parent_job_id=jobs.job_id
              AND child.review_status IN ('structured','verified')
              AND TRIM(COALESCE(child.position,''))<>''
        )
          AND NOT EXISTS (
            SELECT 1
              FROM company_migration_job_baselines migration_baseline
              JOIN company_source_migrations migration
                ON migration.company_id=migration_baseline.company_id
             WHERE migration_baseline.job_id=jobs.job_id
               AND migration_baseline.was_legacy_present=0
               AND migration.migration_state NOT IN (
                 'OFFICIAL_PRIMARY','FALLBACK_ACTIVE','ROLLBACK_REQUIRED'
               )
          )
          AND (COALESCE(jobs.position_is_single,is_single_position(jobs.position))=1
               OR jobs.data_quality='verified_public_platform_single_job'
               OR COALESCE(jobs.position_is_multi_scope,
                           is_explicit_multi_position_scope(jobs.position))=1)
          {selected_jobs_where}
          {location_jobs_where}
        UNION ALL
        SELECT o.opening_id AS job_id,p.job_id AS root_job_id,{opening_job_key} AS job_key,
               COALESCE(NULLIF(o.company,''),NULLIF(p.company,''),'企业未公开') AS company,
               o.position AS position,
               {opening_location_expr} AS location,
               COALESCE(NULLIF(o.location,''),p.location) AS _governance_raw_location,
               {opening_location_status_expr} AS job_work_location_status,
               {opening_location_fact_present_expr} AS job_work_location_governance_fact_present,
               COALESCE(NULLIF(o.industry,''),p.industry) AS industry,
               COALESCE(NULLIF(o.batch,''),p.batch) AS batch,
               COALESCE(NULLIF(o.jiebie_years,''),p.jiebie_years) AS jiebie_years,
               COALESCE(NULLIF(o.requirements,''),p.requirements) AS requirements,
               COALESCE(NULLIF(o.apply_url,''),p.apply_url) AS apply_url,
               {opening_apply_instruction} AS apply_instruction,
               {opening_notice_url} AS notice_url,
               COALESCE(NULLIF(o.deadline_status,''),p.deadline_status) AS deadline_status,
               p.days_left,
               COALESCE(NULLIF(o.deadline_at,''),p.deadline_at) AS deadline_at,
               {opening_deadline_raw} AS deadline_raw,
               {opening_deadline_evidence} AS deadline_evidence,
               {opening_job_version} AS job_version,p.first_seen_at,p.last_change_at,
               p.sources,NULL AS user_display_status,'已从招聘信息拆分为独立岗位' AS data_quality,p.recruit_status,
               0 AS job_collection,'atomic' AS record_kind,p.company_nature,p.industry_basis,p.company_nature_basis,
               {opening_enterprise_nature} AS enterprise_nature,
               {opening_evidence_type} AS enterprise_nature_evidence_type,
               {opening_evidence_url} AS enterprise_nature_evidence_url,
               {opening_evidence_detail} AS enterprise_nature_evidence_detail,
               {opening_evidence_captured_at} AS enterprise_nature_evidence_captured_at,
               {opening_evidence_confidence} AS enterprise_nature_evidence_confidence,
               {opening_nature_rule_version} AS enterprise_nature_rule_version,
               o.parent_job_id,'opening' AS recommendation_target,
               CASE WHEN o.review_status='verified' THEN 'verified' ELSE 'structured' END AS opening_quality,
               o.confidence AS opening_confidence,
               p.position AS position_scope,
               'partially_public' AS information_status,
               '已按原招聘信息拆分为单岗位；未公开字段持续核验' AS information_reason
        FROM job_openings o
        {location_openings_join}
        JOIN jobs p ON p.job_id=o.parent_job_id
        WHERE o.review_status IN ('structured','verified')
          AND TRIM(COALESCE(o.position,''))<>''
          {selected_openings_where}
          {location_openings_where}
    )"""
    if not hybrid:
        raw = base + ", raw_opportunities AS (SELECT base_opportunities.*,NULL AS hybrid_canonical_job_id FROM base_opportunities)"
        return raw + _subject_opportunity_projection_cte(
            formal_hybrid=False, slim=slim,
            governance_facts_available=governance_facts_available)
    if preselected_hybrid:
        if not selected_job_ids:
            raise ValueError("preselected Hybrid opportunities require selected job IDs")
        raw = base + ", raw_opportunities AS (SELECT base_opportunities.*,NULL AS hybrid_canonical_job_id FROM base_opportunities)"
        return raw + _subject_opportunity_projection_cte(
            formal_hybrid=True, slim=slim,
            governance_facts_available=governance_facts_available)
    return base + """,
    confirmed_canonicals AS (
        SELECT DISTINCT fc.canonical_job_id,fc.production_job_id
          FROM fusion_canonical_jobs fc
          JOIN fusion_source_job_record fsr
            ON fsr.canonical_job_id=fc.canonical_job_id
         WHERE fsr.match_type IN ('EXACT_MATCH','HIGH_CONFIDENCE')
           AND fc.production_job_id IS NOT NULL
           AND TRIM(fc.production_job_id)<>''
    ),
    confirmed_job_members_raw AS (
        SELECT canonical_job_id,production_job_id AS job_id,0 AS member_priority
          FROM confirmed_canonicals
        UNION ALL
        SELECT fsr.canonical_job_id,jsr.job_id,
               CASE WHEN jsr.job_id=fc.production_job_id THEN 0 ELSE 1 END
          FROM fusion_source_job_record fsr
          JOIN fusion_canonical_jobs fc
            ON fc.canonical_job_id=fsr.canonical_job_id
          JOIN raw_job_source_record raw
            ON raw.raw_record_id=fsr.raw_record_id
          JOIN job_source_records jsr
            ON jsr.source_id=raw.source_id
           AND COALESCE(jsr.import_batch_id,'')=COALESCE(raw.batch_id,'')
           AND jsr.source_row_number=raw.row_number
         WHERE fsr.match_type IN ('EXACT_MATCH','HIGH_CONFIDENCE')
    ),
    confirmed_job_members_grouped AS (
        SELECT canonical_job_id,job_id,MIN(member_priority) AS member_priority
          FROM confirmed_job_members_raw
         GROUP BY canonical_job_id,job_id
    ),
    confirmed_job_members AS (
        SELECT grouped.canonical_job_id,grouped.job_id,grouped.member_priority
          FROM confirmed_job_members_grouped grouped
          JOIN (
            SELECT job_id
              FROM confirmed_job_members_grouped
             GROUP BY job_id
            HAVING COUNT(DISTINCT canonical_job_id)=1
          ) unambiguous ON unambiguous.job_id=grouped.job_id
    ),
    visible_confirmed_members AS (
        SELECT members.canonical_job_id,members.job_id,members.member_priority
          FROM confirmed_job_members members
          JOIN (SELECT DISTINCT root_job_id FROM base_opportunities) visible
            ON visible.root_job_id=members.job_id
    ),
    ranked_canonical_members AS (
        SELECT canonical_job_id,job_id,
               ROW_NUMBER() OVER (
                 PARTITION BY canonical_job_id
                 ORDER BY member_priority,job_id
               ) AS member_rank
          FROM visible_confirmed_members
    ),
    canonical_job_representatives AS (
        SELECT canonical_job_id,job_id
          FROM ranked_canonical_members
         WHERE member_rank=1
    ),
    excluded_confirmed_members AS (
        SELECT DISTINCT member.job_id
          FROM visible_confirmed_members member
          JOIN canonical_job_representatives selected
            ON selected.canonical_job_id=member.canonical_job_id
         WHERE selected.job_id<>member.job_id
    ),
    raw_opportunities AS (
        SELECT base_opportunities.*,representative.canonical_job_id AS hybrid_canonical_job_id
          FROM base_opportunities
          LEFT JOIN canonical_job_representatives representative
            ON representative.job_id=base_opportunities.root_job_id
         WHERE base_opportunities.root_job_id NOT IN (
            SELECT excluded.job_id FROM excluded_confirmed_members excluded
         )
    )""" + _subject_opportunity_projection_cte(
        formal_hybrid=True, slim=slim,
        governance_facts_available=governance_facts_available)


_AUDIENCE_FILTER_PREDICATES = {
    "student": "COALESCE(g.accepts_current_students,FALSE)",
    "fresh": "COALESCE(g.accepts_fresh_graduates,FALSE)",
    "previous": "COALESCE(g.accepts_past_graduates,FALSE)",
    "early_career": "COALESCE(g.audience_type,'UNCERTAIN')='EARLY_CAREER'",
    "social": "COALESCE(g.audience_type,'UNCERTAIN')='NON_TARGET_SOCIAL_RECRUITMENT'",
    "unknown": "(g.job_id IS NULL OR COALESCE(g.audience_type,'UNCERTAIN') IN ('UNCERTAIN','UNKNOWN',''))",
}


def _audience_filter_clause(value):
    requested = [
        item.strip() for item in str(value or "").split(",")
        if item.strip() in _AUDIENCE_FILTER_PREDICATES
    ]
    if not requested:
        return ""
    return "(" + " OR ".join(
        _AUDIENCE_FILTER_PREDICATES[item] for item in dict.fromkeys(requested)
    ) + ")"


def _job_information_quality_score_sql():
    chinese_position = (
        "COALESCE(opp.position,'') ~ '[一-鿿]'"
        if db.database_backend(DB_PATH) == "postgresql"
        else "COALESCE(opp.position,'') GLOB '*[一-鿿]*'"
    )
    return "+".join([
        "CASE WHEN LENGTH(TRIM(COALESCE(e.description,opp.requirements,'')))>=120 THEN 16 "
        "WHEN LENGTH(TRIM(COALESCE(e.description,opp.requirements,'')))>=40 THEN 10 "
        "WHEN TRIM(COALESCE(e.description,opp.requirements,''))<>'' THEN 4 ELSE 0 END",
        "CASE WHEN TRIM(COALESCE(opp.company,'')) NOT IN ('','企业未公开') THEN 8 ELSE 0 END",
        "CASE WHEN COALESCE(job_company.source_reliability_score,0)>=80 THEN 6 "
        "WHEN COALESCE(job_company.source_reliability_score,0)>=50 THEN 4 "
        "WHEN COALESCE(job_company.source_reliability_score,0)>0 THEN 2 ELSE 0 END",
        "CASE WHEN COALESCE(job_company.profile_completeness_score,0)>=80 THEN 6 "
        "WHEN COALESCE(job_company.profile_completeness_score,0)>=50 THEN 4 "
        "WHEN COALESCE(job_company.profile_completeness_score,0)>0 THEN 2 ELSE 0 END",
        "CASE WHEN TRIM(COALESCE(opp.position,''))<>'' THEN 8 ELSE 0 END",
        "CASE WHEN TRIM(COALESCE(t.position_zh,''))<>'' OR " + chinese_position
        + " THEN 1 ELSE 0 END",
        "CASE WHEN TRIM(COALESCE(opp.location,''))<>'' THEN 9 ELSE 0 END",
        "CASE WHEN COALESCE(opp.jiebie_years,'') NOT IN ('','[]','null') "
        "OR COALESCE(g.audience_type,'UNCERTAIN') NOT IN ('UNCERTAIN','UNKNOWN') THEN 8 ELSE 0 END",
        "CASE WHEN TRIM(COALESCE(e.education_text,''))<>'' THEN 5 ELSE 0 END",
        "CASE WHEN TRIM(COALESCE(e.experience_text,''))<>'' THEN 5 ELSE 0 END",
        "CASE WHEN LOWER(TRIM(COALESCE(opp.apply_url,''))) LIKE 'http://%' "
        "OR LOWER(TRIM(COALESCE(opp.apply_url,''))) LIKE 'https://%' THEN 10 ELSE 0 END",
        "CASE WHEN opp.opening_quality IN ('verified','verified_record') THEN 8 "
        "WHEN opp.opening_quality='structured' THEN 4 ELSE 0 END",
        "CASE WHEN COALESCE(opp.deadline_status,'UNKNOWN') IN "
        "('OPEN','CLOSING_SOON','DUE_TODAY','ROLLING') THEN 6 "
        "WHEN COALESCE(opp.deadline_status,'UNKNOWN')='UNKNOWN' THEN 2 ELSE 0 END",
        "CASE WHEN TRIM(COALESCE(opp.last_change_at,opp.first_seen_at,''))<>'' THEN 4 ELSE 0 END",
    ])


def _job_quality_page_order_sql(prefix=""):
    return (
        "CAST((" + prefix + "information_completeness) / 10 AS INTEGER) DESC,"
        + prefix + "company_quality_rank,"
        + prefix + "information_completeness DESC,"
        "CASE WHEN " + prefix + "deadline_status IN ('OPEN','CLOSING_SOON','DUE_TODAY','ROLLING') THEN 0 "
        "WHEN " + prefix + "deadline_status='UNKNOWN' THEN 1 ELSE 2 END,"
        "CASE WHEN " + prefix + "opening_quality IN ('verified','verified_record') THEN 0 "
        "WHEN " + prefix + "opening_quality='structured' THEN 1 ELSE 2 END,"
        "CASE WHEN LOWER(TRIM(COALESCE(" + prefix + "apply_url,''))) LIKE 'http://%' "
        "OR LOWER(TRIM(COALESCE(" + prefix + "apply_url,''))) LIKE 'https://%' THEN 0 ELSE 1 END,"
        "COALESCE(" + prefix + "last_change_at," + prefix + "first_seen_at,'') DESC,"
        + prefix + "job_id"
    )


def _cached_public_quality_page(hybrid, page, page_size, filters=None):
    generation = get_catalog_data_generation()
    key = (str(generation), bool(hybrid))
    filters = filters or {}
    meaningful = {
        name: value for name, value in filters.items()
        if name not in ("_uid", "sort", "record_kind") and value
    }
    if set(meaningful) - {"enterprise_nature"}:
        return None
    with _PUBLIC_OPPORTUNITY_QUALITY_ORDER_CACHE_LOCK:
        cached = _PUBLIC_OPPORTUNITY_QUALITY_ORDER_CACHE.get(key)
        if not cached:
            return None
        order = cached["order"]
        requested_natures = company_org.split_enterprise_natures(
            meaningful.get("enterprise_nature"))
        if requested_natures:
            explicit_values = {
                value for value in requested_natures
                if value != company_org.PENDING_LABEL
            }
            include_pending = company_org.PENDING_LABEL in requested_natures
            order = tuple(job_id for job_id in order if (
                (cached["metadata"][job_id]["enterprise_nature_status"]
                 in company_org.EXPLICIT_STATUSES
                 and cached["metadata"][job_id]["enterprise_nature"]
                 in explicit_values)
                or (include_pending
                    and cached["metadata"][job_id]["enterprise_nature_status"]
                    in company_org.PENDING_STATUSES)
            ))
        start = (int(page) - 1) * int(page_size)
        selected = tuple(order[start:start + int(page_size)])
        return {
            "generation": generation,
            "total": len(order),
            "job_ids": selected,
            "metadata": {job_id: cached["metadata"][job_id]
                         for job_id in selected},
        }


def peek_cached_public_opportunity_total(hybrid=False):
    """Return the exact total for the current frozen catalog generation only."""
    generation = get_catalog_data_generation()
    with _PUBLIC_OPPORTUNITY_TOTAL_CACHE_LOCK:
        total = _PUBLIC_OPPORTUNITY_TOTAL_CACHE.get(
            (str(generation), bool(hybrid)))
    return int(total) if total is not None else None


def search_job_opportunities(filters=None, page=1, page_size=None, hybrid=False,
                             list_view=False):
    """面向求职者的岗位机会视图。

    展示约束：全部直接单岗位和全部已结构化/核验的拆分岗位都进入岗位库。
    字段完整度和招聘状态只影响默认排序或显式筛选，绝不能再充当入库门槛。
    无法形成具体岗位的上游父记录继续完整保留在治理层，但不混入岗位列表。

    普通用户仍然不获取来源标识、原文证据或内部合并键。
    """
    filters = filters or {}
    if page_size is None:
        page_size = config.DEFAULT_PAGE_SIZE
    page_size = max(1, min(int(page_size), config.ABUSE_PAGE_SIZE))
    page = max(1, int(page))
    c = conn()
    governance_facts_available = _governance_facts_available(c)
    requested_location_terms = location_terms.expand_location_filter(
        filters.get("location")) if filters.get("location") else ()
    location_indexed = bool(
        requested_location_terms
        and location_terms.all_terms_are_indexed(requested_location_terms)
        and _location_terms_index_available(c))
    opportunity_cte = _opportunity_cte(
        hybrid=hybrid,
        location_terms=requested_location_terms,
        location_indexed=location_indexed,
        governance_facts_available=governance_facts_available)
    cte_params = []
    if governance_facts_available:
        effective_industry_sql = ("COALESCE(NULLIF(opp.governance_industry,''),'" +
                                  governance_facts.INDUSTRY_PENDING_LABEL + "')")
    else:
        # Keep 0029/pre-fact-layer behavior during the additive migration
        # window.  The governance projection is unavailable, so legacy
        # industry values remain the source of the public text/filter.
        effective_industry_sql = "COALESCE(NULLIF(opp.governance_industry,''),opp.industry)"
    effective_company_nature_sql = (
        "COALESCE(NULLIF(opp.canonical_enterprise_nature,''),"
        "NULLIF(opp.company_nature,''))"
    )
    where, params = [
        "opp.opening_quality<>'unpublished'",
        "TRIM(COALESCE(opp.position,''))<>''",
    ], []
    search_term = str(filters.get("keyword") or "").strip()
    if search_term:
        keyword = "%" + search_term + "%"
        where.append("""(opp.job_display_subject LIKE ?
          OR opp.canonical_employer_name LIKE ?
          OR opp.source_display_subject LIKE ?
          OR opp.recruiting_organization_name LIKE ?
          OR EXISTS (SELECT 1 FROM employer_aliases search_alias
              WHERE search_alias.employer_id=opp.canonical_employer_id
                AND search_alias.mapping_status='VERIFIED'
                AND search_alias.alias_name LIKE ?)
          OR opp.position LIKE ? OR opp.position_scope LIKE ? OR opp.location LIKE ?
          OR opp.requirements LIKE ? OR e.description LIKE ?
          OR t.company_zh LIKE ? OR t.position_zh LIKE ? OR t.location_zh LIKE ?
          OR t.requirements_zh LIKE ?)""")
        params += [keyword] * 14
    if filters.get("company"):
        value = "%" + filters["company"] + "%"
        where.append("(opp.company LIKE ? OR t.company_zh LIKE ?)")
        params += [value, value]
    if filters.get("_company_exact"):
        where.append("opp.canonical_employer_id=?")
        params.append(str(filters["_company_exact"]))
    if filters.get("canonical_employer_id"):
        where.append("opp.canonical_employer_id=?")
        params.append(str(filters["canonical_employer_id"]).strip())
    if filters.get("recruiting_organization_id"):
        organization_id = str(filters["recruiting_organization_id"]).strip()
        # Public catalog responses expose HMAC-backed organization references.
        # Accept those references at the store boundary too, while preserving
        # the internal IDs used by trusted service-level callers and fixtures.
        if public_references.is_public_reference(organization_id, "organization"):
            organization_id = resolve_public_reference(
                "organization", organization_id, hybrid=hybrid)
        where.append("opp.recruiting_organization_id=?")
        params.append(organization_id)
    if filters.get("_job_ids"):
        job_ids = list(dict.fromkeys(
            str(value) for value in filters["_job_ids"] if str(value)))
        if job_ids:
            where.append("opp.job_id IN (" + ",".join("?" for _ in job_ids) + ")")
            params.extend(job_ids)
    if filters.get("location"):
        if requested_location_terms:
            location_predicates = []
            if location_indexed:
                literals = ",".join(
                    "'" + value.replace("'", "''") + "'"
                    for value in requested_location_terms)
                indexed = (
                    "EXISTS (SELECT 1 FROM job_location_terms location_filter "
                    "WHERE location_filter.job_id=opp.job_id "
                    "AND location_filter.location_term IN (" + literals + "))")
                if governance_facts_available:
                    indexed = ("(" + indexed + " AND NOT EXISTS (SELECT 1 FROM governance_facts "
                               "job_location_override WHERE job_location_override.subject_type='job' "
                               "AND job_location_override.subject_id=opp.job_id "
                               "AND job_location_override.field_name='job_work_location'))")
                location_predicates.append(indexed)
            else:
                clauses = []
                for location in requested_location_terms:
                    clauses.append(
                        "(COALESCE(opp._governance_raw_location,opp.location) LIKE ? "
                        "OR t.location_zh LIKE ?)")
                    value = "%" + location + "%"
                    params += [value, value]
                location_predicates.append("(" + " OR ".join(clauses) + ")")
            if governance_facts_available:
                fact_clauses = [
                    "EXISTS (SELECT 1 FROM governance_facts job_location_fact "
                    "WHERE job_location_fact.subject_type='job' "
                    "AND job_location_fact.subject_id=opp.job_id "
                    "AND job_location_fact.field_name='job_work_location' "
                    "AND job_location_fact.status='CONFIRMED' "
                    "AND job_location_fact.normalized_value LIKE '%"
                    + value.replace("'", "''") + "%')"
                    for value in requested_location_terms
                ]
                if fact_clauses:
                    location_predicates.extend(fact_clauses)
            if location_predicates:
                where.append("(" + " OR ".join(location_predicates) + ")")
    if filters.get("position"):
        value = "%" + filters["position"] + "%"
        where.append("(opp.position LIKE ? OR " + effective_industry_sql + " LIKE ? OR opp.requirements LIKE ? OR e.description LIKE ? OR t.position_zh LIKE ? OR t.requirements_zh LIKE ?)")
        params += [value] * 6
    requested_industries = [value.strip() for value in re.split(
        r"[,，;；|｜]+", str(filters.get("industry") or "")) if value.strip()]
    if requested_industries:
        industry_clauses = []
        explicit_industries = [value for value in requested_industries
                               if value != governance_facts.INDUSTRY_PENDING_LABEL]
        if explicit_industries:
            if governance_facts_available:
                industry_clauses.append(
                    "(opp.governance_industry_status='CONFIRMED' AND opp.governance_industry IN ("
                    + ",".join("?" for _ in explicit_industries) + "))")
            else:
                industry_clauses.append(
                    "COALESCE(opp.industry,'') IN (" +
                    ",".join("?" for _ in explicit_industries) + ")")
            params.extend(explicit_industries)
        if governance_facts.INDUSTRY_PENDING_LABEL in requested_industries:
            if governance_facts_available:
                industry_clauses.append(
                    "COALESCE(opp.governance_industry_status,'PENDING_REVIEW')<>'CONFIRMED'")
            else:
                industry_clauses.append("TRIM(COALESCE(opp.industry,''))=''")
        if industry_clauses:
            where.append("(" + " OR ".join(industry_clauses) + ")")
    requested_natures = company_org.split_enterprise_natures(
        filters.get("enterprise_nature"))
    if requested_natures:
        nature_clauses = []
        explicit_values = [value for value in requested_natures
                           if value != company_org.PENDING_LABEL]
        if explicit_values:
            nature_clauses.append(
                "(opp.enterprise_nature_status IN ("
                + ",".join("?" for _ in company_org.EXPLICIT_STATUSES)
                + ") AND opp.canonical_enterprise_nature IN ("
                + ",".join("?" for _ in explicit_values) + "))")
            params += list(company_org.EXPLICIT_STATUSES) + explicit_values
        if company_org.PENDING_LABEL in requested_natures:
            nature_clauses.append(
                "opp.enterprise_nature_status IN ("
                + ",".join("?" for _ in company_org.PENDING_STATUSES) + ")")
            params += list(company_org.PENDING_STATUSES)
        where.append("(" + " OR ".join(nature_clauses) + ")")
    if filters.get("batch"):
        where.append("opp.batch LIKE ?"); params.append("%" + filters["batch"] + "%")
    if filters.get("jiebie"):
        where.append("opp.jiebie_years LIKE ?"); params.append("%" + filters["jiebie"] + "%")
    if filters.get("salary"):
        where.append("e.salary_text LIKE ?"); params.append("%" + filters["salary"] + "%")
    if filters.get("education"):
        where.append("e.education_text LIKE ?"); params.append("%" + filters["education"] + "%")
    if filters.get("employment_type"):
        where.append("e.employment_type LIKE ?"); params.append("%" + filters["employment_type"] + "%")
    if filters.get("experience"):
        where.append("e.experience_text LIKE ?"); params.append("%" + filters["experience"] + "%")
    if str(filters.get("remote") or "").lower() in ("1", "true", "yes", "remote"):
        where.append("(opp.location LIKE '%远程%' OR LOWER(COALESCE(opp.location,'')) LIKE '%remote%' "
                     "OR COALESCE(t.location_zh,'') LIKE '%远程%' OR COALESCE(e.description,opp.requirements,'') LIKE '%远程%' "
                     "OR LOWER(COALESCE(e.description,opp.requirements,'')) LIKE '%remote%')")
    audience_clause = _audience_filter_clause(filters.get("audience"))
    if audience_clause:
        where.append(audience_clause)
    if filters.get("updated"):
        try:
            updated_days = max(1, min(int(filters["updated"]), 365))
            updated_from = (datetime.datetime.now(datetime.timezone.utc)
                            - datetime.timedelta(days=updated_days)).isoformat()
            where.append("COALESCE(opp.last_change_at,opp.first_seen_at,'')>=?")
            params.append(updated_from)
        except (TypeError, ValueError):
            pass
    if filters.get("deadline_status"):
        values = [value.strip() for value in filters["deadline_status"].split(",") if value.strip()]
        if values:
            where.append("opp.deadline_status IN (" + ",".join("?" * len(values)) + ")")
            params += values
    if filters.get("source"):
        where.append("opp.sources LIKE ?"); params.append('%"' + filters["source"] + '"%')
    if filters.get("app_status") and filters.get("_uid"):
        if filters["app_status"] == "none":
            where.append("NOT EXISTS(SELECT 1 FROM applications a WHERE a.user_id=? AND a.job_id=opp.job_id)")
            params.append(filters["_uid"])
        else:
            where.append("EXISTS(SELECT 1 FROM applications a WHERE a.user_id=? AND a.job_id=opp.job_id AND a.status=?)")
            params += [filters["_uid"], filters["app_status"]]
    if list_view:
        # The catalog API immediately projects the row through
        # ``_JOB_LIST_PUBLIC_FIELDS``. Keep the database row narrow on this hot
        # path so window/sort work does not carry unused governance columns.
        opportunity_fields = """opp.job_id,opp.root_job_id,opp.company,
            opp.position,opp.location,opp.job_work_location_status,
            opp.job_work_location_governance_fact_present,""" + effective_industry_sql + """ AS industry,
            opp.governance_industry_status AS industry_status,opp.batch,opp.jiebie_years,
            opp.requirements,opp.apply_url,opp.deadline_status,opp.days_left,
            opp.deadline_at,opp.first_seen_at,opp.last_change_at,
            opp.user_display_status,opp.data_quality,opp.recruit_status,
            """ + effective_company_nature_sql + """ AS company_nature,opp.industry_basis,opp.company_nature_basis,
            opp.canonical_enterprise_nature AS enterprise_nature,
            opp.enterprise_nature_status,
            CASE WHEN opp.canonical_enterprise_nature IS NULL THEN '企业性质待确认'
                 ELSE opp.canonical_enterprise_nature END AS enterprise_nature_display,
            opp.canonical_employer_id,opp.canonical_employer_name,opp.entity_type,
            opp.recruiting_organization_id,opp.recruiting_organization_name,
            opp.recruiting_organization_type,opp.job_display_subject,
            opp.source_display_subject,
            opp.parent_job_id,opp.recommendation_target,
            opp.opening_quality,opp.opening_confidence,opp.position_scope,
            opp.information_status,opp.information_reason"""
        enrichment_fields = """e.description AS enriched_requirements,e.salary_text,
            e.education_text,e.experience_text,e.employment_type,e.skills,
            e.date_posted,e.valid_through,
            CASE WHEN e.status='enriched' THEN e.fetched_at ELSE NULL END AS enriched_at,
            e.status AS enrichment_status,e.error_code AS enrichment_error"""
    else:
        opportunity_fields = "opp.*"
        enrichment_fields = """e.description AS enriched_requirements,e.salary_text,e.education_text,
            e.experience_text,e.employment_type,e.skills,e.date_posted,e.valid_through,
            CASE WHEN e.status='enriched' THEN e.fetched_at ELSE NULL END AS enriched_at,
            e.source_url AS enrichment_source_url,e.status AS enrichment_status,e.error_code AS enrichment_error"""
    translation_fields = """t.company_zh,t.position_zh,t.location_zh,t.requirements_zh,t.translation_mode"""
    visibility_fields = """CASE WHEN TRIM(COALESCE(opp.company,'')) IN ('','企业未公开')
            OR TRIM(COALESCE(opp.location,''))=''
            OR TRIM(COALESCE(opp.apply_url,''))=''
          OR TRIM(COALESCE(e.description,opp.requirements,''))=''
          THEN 1 ELSE 0 END AS needs_information,
        COALESCE(g.audience_type,'UNCERTAIN') AS qualification_status,
        CASE WHEN COALESCE(g.audience_type,'UNCERTAIN') IN ('UNCERTAIN','UNKNOWN')
          THEN 1 ELSE 0 END AS qualification_unknown,
        CASE WHEN COALESCE(opp.deadline_status,'UNKNOWN')='UNKNOWN'
          THEN 1 ELSE 0 END AS status_unknown,
        COALESCE(NULLIF(opp.user_display_status,''),CASE
          WHEN COALESCE(opp.deadline_status,'UNKNOWN')='OFFICIAL_CLOSED' THEN 'CLOSED'
          WHEN COALESCE(opp.deadline_status,'UNKNOWN')='EXPIRED' THEN 'EXPIRED'
          WHEN COALESCE(opp.deadline_status,'UNKNOWN')='UNKNOWN' THEN 'STATUS_UNKNOWN'
          WHEN TRIM(COALESCE(opp.company,'')) IN ('','企业未公开')
            OR TRIM(COALESCE(opp.position,''))=''
            OR TRIM(COALESCE(opp.location,''))=''
            OR TRIM(COALESCE(opp.apply_url,''))=''
            OR TRIM(COALESCE(e.description,opp.requirements,''))='' THEN 'NEEDS_INFORMATION'
          WHEN COALESCE(g.audience_type,'UNCERTAIN') IN ('UNCERTAIN','UNKNOWN') THEN 'QUALIFICATION_UNKNOWN'
          WHEN COALESCE(opp.deadline_status,'UNKNOWN') IN ('CLOSING_SOON','DUE_TODAY') THEN 'CLOSING_SOON'
          ELSE 'OPEN' END) AS user_display_status,
        COALESCE(g.eligibility_status,'UNKNOWN') AS eligibility_status,
        COALESCE(g.fresh_graduate_status,'UNKNOWN') AS fresh_graduate_status,
        COALESCE(g.previous_graduate_status,'UNKNOWN') AS previous_graduate_status,
        COALESCE(g.current_student_status,'UNKNOWN') AS current_student_status,
        g.actual_graduation_date,g.expected_graduation_date,
        COALESCE(g.graduation_status,'UNKNOWN') AS graduation_status,
        g.graduation_date_source,g.graduation_date_confidence,
        g.graduation_cohort_year,g.months_since_graduation,
        g.accepted_graduation_date_from,g.accepted_graduation_date_to,
        COALESCE(g.recruitment_cohort_labels,'[]') AS recruitment_cohort_labels,
        g.min_experience_months,g.max_experience_months,
        g.accepts_current_students,g.accepts_fresh_graduates,g.accepts_past_graduates,
        COALESCE(g.eligibility_evidence,'{}') AS eligibility_evidence,
        COALESCE(g.eligibility_result,'UNKNOWN') AS eligibility_result,
        COALESCE(g.eligibility_reason,'') AS eligibility_reason"""
    # Collapse each enrichment relation before joining. PostgreSQL otherwise
    # chooses tens of thousands of nested primary-key probes for the Hybrid
    # opportunity CTE, which is substantially slower on the full catalog.
    # All three auxiliary tables enforce a unique ``job_id``. Direct primary-
    # key joins avoid materializing each table and rescanning it for every
    # opportunity while preserving the exact one-row-per-job contract.
    from_sql = """ FROM opportunities opp
        LEFT JOIN job_enrichments e
          ON e.job_id=COALESCE(opp.parent_job_id,opp.job_id)
        LEFT JOIN job_translations t ON t.job_id=opp.job_id
        LEFT JOIN job_graduate_eligibility g ON g.job_id=opp.root_job_id
        LEFT JOIN employer_entities job_company
          ON job_company.employer_id=opp.canonical_employer_id"""
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    meaningful_total_filters = any(
        value for key, value in filters.items()
        if key not in ("_uid", "sort", "record_kind"))
    cached_unfiltered_total = None
    filtered_total = None
    if not meaningful_total_filters:
        cached_stats, cached_freshness = peek_cached_job_catalog_stats(hybrid=hybrid)
        if (not cached_freshness.get("stale")
                and (cached_stats or {}).get("visibleRows") is not None):
            cached_unfiltered_total = int(cached_stats["visibleRows"])
        if cached_unfiltered_total is None:
            generation = get_catalog_data_generation()
            with _PUBLIC_OPPORTUNITY_TOTAL_CACHE_LOCK:
                preloaded_total = _PUBLIC_OPPORTUNITY_TOTAL_CACHE.get(
                    (str(generation), bool(hybrid)))
            if preloaded_total is not None:
                cached_unfiltered_total = int(preloaded_total)
    china_location_order = (
        "COALESCE(opp.location,'') ~ '[一-鿿]'"
        if db.database_backend(DB_PATH) == "postgresql"
        else "COALESCE(opp.location,'') GLOB '*[一-鿿]*'"
    )
    information_quality_score = _job_information_quality_score_sql()
    completeness_score = information_quality_score
    # Catalog order is public and stable across accounts. Personalized scores
    # are enriched only for the bounded page after this query returns.
    sort_sql = {
        "deadline": "CASE WHEN opp.days_left IS NULL THEN 1 ELSE 0 END,opp.days_left ASC,opp.job_id",
        "updated": "opp.last_change_at DESC,opp.job_id",
        "quality": "CAST((" + information_quality_score + ") / 10 AS INTEGER) DESC,company_quality_rank," + information_quality_score + " DESC,CASE WHEN opp.deadline_status IN ('OPEN','CLOSING_SOON','DUE_TODAY','ROLLING') THEN 0 WHEN opp.deadline_status='UNKNOWN' THEN 1 ELSE 2 END,CASE WHEN opp.opening_quality IN ('verified','verified_record') THEN 0 WHEN opp.opening_quality='structured' THEN 1 ELSE 2 END,CASE WHEN LOWER(TRIM(COALESCE(opp.apply_url,''))) LIKE 'http://%' OR LOWER(TRIM(COALESCE(opp.apply_url,''))) LIKE 'https://%' THEN 0 ELSE 1 END,COALESCE(opp.last_change_at,opp.first_seen_at,'') DESC,opp.job_id",
        "complete": information_quality_score + " DESC,CASE WHEN opp.opening_quality IN ('verified','verified_record') THEN 0 ELSE 1 END,opp.last_change_at DESC,CASE WHEN TRIM(COALESCE(opp.apply_url,''))<>'' THEN 0 ELSE 1 END,opp.job_id",
        "company": "opp.company,opp.position,opp.job_id",
        # Within the same publication/quality tier, the stable job hash spreads
        # employers instead of filling the first page with one freshly-synced ATS
        # board.  This keeps pagination deterministic while still preserving the
        # explicit quality and deadline gates above it.
        "recommended": completeness_score + " DESC,CASE WHEN opp.deadline_status IN ('OPEN','CLOSING_SOON','DUE_TODAY','ROLLING') THEN 0 ELSE 1 END,CASE WHEN opp.opening_quality IN ('verified','verified_record') THEN 0 ELSE 1 END,CASE WHEN opp.batch LIKE '%校招%' OR opp.batch LIKE '%实习%' OR opp.batch LIKE '%春招%' OR opp.batch LIKE '%秋招%' OR opp.batch LIKE '%管培%' OR COALESCE(opp.jiebie_years,'') NOT IN ('','[]','null') OR e.employment_type='实习' THEN 0 ELSE 1 END,CASE WHEN " + china_location_order + " OR opp.location LIKE '%中国%' OR opp.location LIKE '%China%' THEN 0 ELSE 1 END,opp.opening_confidence DESC,opp.last_change_at DESC,opp.job_id",
    }
    requested_sort = filters.get("sort")
    effective_sort = requested_sort if requested_sort in sort_sql else "quality"

    def quality_page_order(prefix=""):
        """Order the narrow quality-ranking projection without recomputing scores."""
        return _job_quality_page_order_sql(prefix)

    company_rank = (
        "ROW_NUMBER() OVER(PARTITION BY company_key(opp.company) ORDER BY "
        + information_quality_score
        + " DESC,COALESCE(opp.last_change_at,opp.first_seen_at,'') DESC,opp.job_id)"
        if effective_sort == "quality" else "1"
    )
    include_window_total = (
        cached_unfiltered_total is None and not meaningful_total_filters)
    # The default sort must rank the whole public catalog, but the old query
    # sorted a 2KB-plus projection and spilled it to disk before returning a
    # 12-row page. On PostgreSQL, rank a deliberately narrow projection first,
    # then join the completed public fields only for the selected page. The
    # score, per-company rank, and final sort keys remain identical.
    postgresql = db.database_backend(DB_PATH) == "postgresql"
    fast_quality_page = (
        postgresql
        and effective_sort == "quality"
        and not search_term
    )
    fast_search_quality_page = (
        postgresql
        and effective_sort == "quality"
        and bool(search_term)
    )
    cached_quality_page = (
        _cached_public_quality_page(hybrid, page, page_size, filters)
        if fast_quality_page else None
    )
    if (cached_quality_page is not None
            and _connection_catalog_data_generation(c)
            != cached_quality_page["generation"]):
        cached_quality_page = None
    if cached_quality_page is not None and not cached_quality_page["job_ids"]:
        c.close()
        return [], cached_quality_page["total"], page, page_size
    if fast_quality_page or fast_search_quality_page:
        # The list serializer needs only the public opportunity projection;
        # omit governance-only source columns before Hybrid joins and windows.
        opportunity_cte = _opportunity_cte(
            hybrid=hybrid,
            location_terms=requested_location_terms,
            location_indexed=location_indexed,
            slim=True,
            governance_facts_available=governance_facts_available)
    prepage_eligible = (
        meaningful_total_filters
        and effective_sort in ("updated", "deadline", "company")
        and not search_term
        and not re.search(r"\b(?:e|t|g)\.", where_sql)
    )
    query_cte = opportunity_cte
    query_from_sql = from_sql
    query_where_sql = where_sql
    if prepage_eligible:
        query_cte += (", page_opportunities AS (SELECT opp.* FROM opportunities opp"
                      + where_sql + " ORDER BY " + sort_sql[effective_sort]
                      + " LIMIT ? OFFSET ?)")
        query_from_sql = from_sql.replace(
            " FROM opportunities opp", " FROM page_opportunities opp", 1)
        query_where_sql = ""
    sql = (query_cte + " SELECT " + opportunity_fields + "," + enrichment_fields + "," +
           translation_fields + "," + visibility_fields + "," +
           completeness_score + " AS information_completeness," +
           company_rank + " AS company_quality_rank," +
           "CASE WHEN opp.opening_quality IN ('verified','verified_record') THEN 'verified_source' ELSE 'source_traceable' END AS source_reliability," +
           "CASE WHEN TRIM(COALESCE(opp.apply_url,''))<>'' THEN 1 ELSE 0 END AS direct_apply_available" +
           ("" if not include_window_total
            else ",COUNT(*) OVER() AS __catalog_total")
           + query_from_sql + query_where_sql)
    order_sql = sort_sql[effective_sort]
    order_params = []
    search_relevance_sql = ""
    if search_term:
        search_prefix = search_term + "%"
        search_contains = "%" + search_term + "%"
        search_relevance_sql = """CASE
          WHEN opp.job_display_subject=? OR opp.source_display_subject=? THEN 0
          WHEN opp.canonical_employer_name=? THEN 1
          WHEN EXISTS (SELECT 1 FROM employer_aliases rank_alias
               WHERE rank_alias.employer_id=opp.canonical_employer_id
                 AND rank_alias.mapping_status='VERIFIED' AND rank_alias.alias_name=?) THEN 2
          WHEN opp.recruiting_organization_name=? THEN 3
          WHEN opp.job_display_subject LIKE ? OR opp.canonical_employer_name LIKE ?
            OR opp.source_display_subject LIKE ? OR opp.recruiting_organization_name LIKE ? THEN 4
          WHEN opp.job_display_subject LIKE ? OR opp.canonical_employer_name LIKE ?
            OR opp.source_display_subject LIKE ? OR opp.recruiting_organization_name LIKE ? THEN 5
          ELSE 6 END"""
        order_sql = search_relevance_sql + "," + order_sql
        order_params = ([search_term] * 5 + [search_prefix] * 4
                        + [search_contains] * 4)
    sql += " ORDER BY " + order_sql
    if (meaningful_total_filters
            and not fast_quality_page
            and not fast_search_quality_page):
        count_from_sql = " FROM opportunities opp"
        if re.search(r"\be\.", where_sql):
            count_from_sql += (" LEFT JOIN job_enrichments e"
                               " ON e.job_id=COALESCE(opp.parent_job_id,opp.job_id)")
        if re.search(r"\bt\.", where_sql):
            count_from_sql += " LEFT JOIN job_translations t ON t.job_id=opp.job_id"
        if re.search(r"\bg\.", where_sql):
            count_from_sql += (" LEFT JOIN job_graduate_eligibility g"
                               " ON g.job_id=opp.root_job_id")
        filtered_total = c.execute(
            opportunity_cte + " SELECT COUNT(*)" + count_from_sql + where_sql,
            cte_params + params).fetchone()[0]
    page_quality_metadata = None
    if cached_quality_page is not None:
        selected_job_ids = cached_quality_page["job_ids"]
        opportunity_cte = _opportunity_cte(
            hybrid=hybrid, slim=True, selected_job_ids=selected_job_ids,
            preselected_hybrid=bool(hybrid),
            governance_facts_available=governance_facts_available)
        selected_sql = (
            opportunity_cte + " SELECT " + opportunity_fields + ","
            + enrichment_fields + "," + translation_fields + ","
            + visibility_fields + ","
            + "CASE WHEN opp.opening_quality IN ('verified','verified_record') "
            "THEN 'verified_source' ELSE 'source_traceable' END AS source_reliability,"
            + "CASE WHEN TRIM(COALESCE(opp.apply_url,''))<>'' THEN 1 ELSE 0 "
            "END AS direct_apply_available"
            + from_sql + where_sql)
        rows = c.execute(selected_sql, cte_params + params).fetchall()
        if (_connection_catalog_data_generation(c)
                != cached_quality_page["generation"]):
            c.close()
            raise RuntimeError("catalog generation changed during cached page read")
        order_index = {job_id: index for index, job_id in enumerate(selected_job_ids)}
        rows.sort(key=lambda row: order_index.get(row["job_id"], len(order_index)))
        if len(rows) != len(selected_job_ids):
            c.close()
            raise RuntimeError("cached public quality page no longer matches public scope")
        total = cached_quality_page["total"]
    elif fast_search_quality_page:
        # Search keeps the complete 14-field predicate and relevance tiers, but
        # the catalog scan emits only identity and quality-order keys. Hydrate
        # the bounded page in a second, ID-constrained projection so large public
        # rows never flow through the count/window/sort stages.
        c.execute("SET LOCAL work_mem='128MB'")
        c.execute("SET LOCAL jit=off")
        search_input_fields = """opp.job_id,opp.company,opp.deadline_status,
            opp.opening_quality,opp.apply_url,opp.last_change_at,opp.first_seen_at,
            """ + information_quality_score + """ AS information_completeness,
            company_key(opp.company) AS company_group_key,
            """ + search_relevance_sql + """ AS search_relevance"""
        candidate_sql = (opportunity_cte + """,
        catalog_search_inputs AS MATERIALIZED (
            SELECT """ + search_input_fields + from_sql + where_sql + """
        ), catalog_search_ranked AS MATERIALIZED (
            SELECT catalog_search_inputs.*,
                   ROW_NUMBER() OVER (
                     PARTITION BY company_group_key
                     ORDER BY information_completeness DESC,
                              COALESCE(last_change_at,first_seen_at,'') DESC,job_id
                   ) AS company_quality_rank,
                   COUNT(*) OVER() AS __catalog_total
              FROM catalog_search_inputs
        )
        SELECT job_id,information_completeness,company_quality_rank,
               search_relevance,__catalog_total
          FROM catalog_search_ranked
         ORDER BY search_relevance,""" + quality_page_order() + """
         LIMIT ? OFFSET ?""")
        candidate_rows = c.execute(
            candidate_sql,
            cte_params + order_params + params
            + [page_size, (page - 1) * page_size],
        ).fetchall()
        if candidate_rows:
            filtered_total = int(candidate_rows[0]["__catalog_total"] or 0)
        elif page == 1:
            filtered_total = 0
        else:
            filtered_total = int(c.execute(
                opportunity_cte + " SELECT COUNT(*) FROM opportunities opp"
                + from_sql.replace(" FROM opportunities opp", "", 1)
                + where_sql,
                cte_params + params,
            ).fetchone()[0] or 0)
        selected_job_ids = tuple(row["job_id"] for row in candidate_rows)
        page_quality_metadata = {
            row["job_id"]: {
                "information_completeness": int(
                    row["information_completeness"] or 0),
                "company_quality_rank": int(row["company_quality_rank"] or 1),
            }
            for row in candidate_rows
        }
        if selected_job_ids:
            selected_cte = _opportunity_cte(
                hybrid=hybrid, slim=True, selected_job_ids=selected_job_ids,
                preselected_hybrid=bool(hybrid),
                governance_facts_available=governance_facts_available)
            selected_sql = (
                selected_cte + " SELECT " + opportunity_fields + ","
                + enrichment_fields + "," + translation_fields + ","
                + visibility_fields + ","
                + "CASE WHEN opp.opening_quality IN ('verified','verified_record') "
                "THEN 'verified_source' ELSE 'source_traceable' END AS source_reliability,"
                + "CASE WHEN TRIM(COALESCE(opp.apply_url,''))<>'' THEN 1 ELSE 0 "
                "END AS direct_apply_available"
                + from_sql + where_sql)
            rows = c.execute(selected_sql, cte_params + params).fetchall()
            order_index = {
                job_id: index for index, job_id in enumerate(selected_job_ids)}
            rows.sort(key=lambda row: order_index.get(
                row["job_id"], len(order_index)))
            if len(rows) != len(selected_job_ids):
                c.close()
                raise RuntimeError(
                    "search candidate page no longer matches public scope")
        else:
            rows = []
    elif fast_quality_page:
        # The narrow ranking/window stages are roughly 10MB each on the
        # current catalog. Keep their temporary state in this transaction's
        # memory instead of spilling to PostgreSQL temp files. This is local
        # to the request and does not alter the server-wide setting.
        c.execute("SET LOCAL work_mem='128MB'")
        # LLVM setup dominates this one bounded 48k-row ranking query in
        # PostgreSQL 16. Keep the production statement timeout unchanged and
        # disable JIT only for the current read transaction.
        c.execute("SET LOCAL jit=off")
        materialized = " MATERIALIZED"
        rank_input_fields = """opp.job_id,opp.company,opp.deadline_status,
            opp.opening_quality,opp.apply_url,opp.last_change_at,opp.first_seen_at,
            """ + information_quality_score + """ AS information_completeness,
            company_key(opp.company) AS company_group_key"""
        rank_window_fields = """ROW_NUMBER() OVER(
              PARTITION BY company_group_key
              ORDER BY information_completeness DESC,
                       COALESCE(last_change_at,first_seen_at,'') DESC,job_id
            ) AS company_quality_rank"""
        rank_total_field = (",COUNT(*) OVER() AS __catalog_total"
                            if cached_unfiltered_total is None else "")
        rank_cte = (""", catalog_rank_inputs AS""" + materialized + """ (
            SELECT """ + rank_input_fields + from_sql + where_sql + """
        ), catalog_ranked AS""" + materialized + """ (
            SELECT catalog_rank_inputs.*,""" + rank_window_fields + rank_total_field + """
              FROM catalog_rank_inputs
        ), page_opportunities AS""" + materialized + """ (
            SELECT job_id,information_completeness,company_quality_rank,
                   deadline_status,opening_quality,apply_url,last_change_at,first_seen_at"""
            + (",__catalog_total" if cached_unfiltered_total is None else "") + """
              FROM catalog_ranked
             ORDER BY """ + quality_page_order() + """
             LIMIT ? OFFSET ?
        )""")
        page_from_sql = from_sql.replace(
            " FROM opportunities opp",
            " FROM opportunities opp JOIN page_opportunities"
            " ON page_opportunities.job_id=opp.job_id", 1)
        sql = (opportunity_cte + rank_cte + " SELECT " + opportunity_fields + ","
               + enrichment_fields + "," + translation_fields + ","
               + visibility_fields + ","
               + "page_opportunities.information_completeness AS information_completeness,"
               + "page_opportunities.company_quality_rank AS company_quality_rank,"
               + "CASE WHEN opp.opening_quality IN ('verified','verified_record') "
               "THEN 'verified_source' ELSE 'source_traceable' END AS source_reliability,"
               + "CASE WHEN TRIM(COALESCE(opp.apply_url,''))<>'' THEN 1 ELSE 0 "
               "END AS direct_apply_available"
               + ("" if cached_unfiltered_total is not None
                  else ",page_opportunities.__catalog_total")
               + page_from_sql + " ORDER BY "
               + quality_page_order("page_opportunities."))
        rows = c.execute(sql, cte_params + params
                         + [page_size, (page - 1) * page_size]).fetchall()
    elif prepage_eligible:
        row_params = (cte_params + params
                      + [page_size, (page - 1) * page_size] + order_params)
        rows = c.execute(sql, row_params).fetchall()
    else:
        rows = c.execute(sql + " LIMIT ? OFFSET ?",
                         cte_params + params + order_params
                         + [page_size, (page - 1) * page_size]).fetchall()
    if cached_quality_page is not None:
        total = cached_quality_page["total"]
    elif cached_unfiltered_total is not None:
        total = cached_unfiltered_total
    elif filtered_total is not None:
        total = filtered_total
    elif rows and include_window_total:
        total = int(rows[0]["__catalog_total"] or 0)
    else:
        # An out-of-range page still reports the real total.  Normal page loads
        # avoid this second CTE entirely.
        total = c.execute(opportunity_cte + " SELECT COUNT(*)" + from_sql + where_sql,
                          cte_params + params).fetchone()[0]
    c.close()
    items = []
    for row in rows:
        item = dict(row)
        item.pop("__catalog_total", None)
        if str(item.get("governance_industry") or "").strip():
            item["industry"] = item["governance_industry"]
        if governance_facts_available:
            item["industry_status"] = str(
                item.get("governance_industry_status") or item.get("industry_status")
                or "PENDING_REVIEW").strip().upper()
        else:
            item["industry_status"] = str(
                item.get("industry_status") or
                ("CONFIRMED" if str(item.get("industry") or "").strip()
                 else "PENDING_REVIEW")
            ).strip().upper()
        if governance_facts_available and item["industry_status"] != "CONFIRMED":
            item["industry"] = governance_facts.INDUSTRY_PENDING_LABEL
        item["job_work_location_status"] = str(
            item.get("job_work_location_status") or
            ("CONFIRMED" if (not governance_facts_available and
                              str(item.get("location") or "").strip())
             else "PENDING_REVIEW")).strip().upper()
        if governance_facts_available and item["job_work_location_status"] != "CONFIRMED":
            item["location"] = governance_facts.JOB_LOCATION_PENDING_LABEL
        item.pop("governance_industry", None)
        item.pop("governance_industry_status", None)
        if cached_quality_page is not None or page_quality_metadata is not None:
            quality_metadata = (
                cached_quality_page["metadata"][item["job_id"]]
                if cached_quality_page is not None
                else page_quality_metadata[item["job_id"]])
            item["information_completeness"] = quality_metadata[
                "information_completeness"]
            item["company_quality_rank"] = quality_metadata[
                "company_quality_rank"]
        if not list_view:
            item["legacy_enterprise_nature"] = item.get("enterprise_nature")
            item["enterprise_nature"] = item.pop("canonical_enterprise_nature", None)
            item["enterprise_nature_display"] = company_org.display_enterprise_nature(
                item.get("enterprise_nature"), item.get("enterprise_nature_status"))
        # Keep direct store consumers (including detail/list parity audits) on
        # the same public subject contract as the HTTP serializer.  This is an
        # in-memory projection only; raw source values remain unchanged.
        item = public_contracts.sanitize_public_subject_fields(item)
        items.append(item)
    return items, total, page, page_size


def project_public_core_fields(job, hybrid=False):
    """Overlay one detail row with the authoritative public field projection.

    Detail reads historically started from ``jobs``/``job_openings`` directly,
    while list reads used ``opportunities``.  This bounded identity query keeps
    the richer detail payload but makes location, industry, enterprise nature,
    and public subject fields obey the exact same governance contract.
    """
    target = dict(job or {})
    job_id = str(target.get("job_id") or target.get("opening_id") or "").strip()
    if not job_id:
        return target
    c = conn()
    try:
        facts_available = _governance_facts_available(c)
        cte = _opportunity_cte(
            hybrid=hybrid,
            selected_job_ids=(job_id,),
            preselected_hybrid=bool(hybrid),
            governance_facts_available=facts_available,
        )
        row = c.execute(
            cte + " SELECT * FROM opportunities WHERE job_id=? LIMIT 1",
            (job_id,),
        ).fetchone()
    finally:
        c.close()
    if not row:
        return target
    projected = dict(row)
    if str(projected.get("governance_industry") or "").strip():
        projected["industry"] = projected["governance_industry"]
    if facts_available:
        projected["industry_status"] = str(
            projected.get("governance_industry_status")
            or "PENDING_REVIEW").strip().upper()
        if projected["industry_status"] != "CONFIRMED":
            projected["industry"] = governance_facts.INDUSTRY_PENDING_LABEL
    else:
        projected["industry_status"] = str(
            projected.get("industry_status")
            or ("CONFIRMED" if str(projected.get("industry") or "").strip()
                else "PENDING_REVIEW")
        ).strip().upper()
    projected["enterprise_nature"] = projected.get(
        "canonical_enterprise_nature")
    projected["enterprise_nature_display"] = company_org.display_enterprise_nature(
        projected.get("enterprise_nature"),
        projected.get("enterprise_nature_status"),
    )
    projected["company_nature"] = projected["enterprise_nature_display"]
    for key in (
        "location", "job_work_location_status",
        "job_work_location_governance_fact_present",
        "industry", "industry_status", "enterprise_nature",
        "enterprise_nature_status", "enterprise_nature_display",
        "company_nature", "canonical_employer_id", "canonical_employer_name",
        "entity_type", "recruiting_organization_id",
        "recruiting_organization_name", "recruiting_organization_type",
        "job_display_subject", "source_display_subject",
    ):
        if key in projected:
            target[key] = projected[key]
    return target


def public_opportunity_root_ids(hybrid=False):
    """Return root production job IDs in the current public opportunity scope."""
    c = conn()
    rows = c.execute(
        _opportunity_cte(hybrid=hybrid)
        + " SELECT DISTINCT root_job_id FROM opportunities"
    ).fetchall()
    c.close()
    return {str(row["root_job_id"] or "") for row in rows if row["root_job_id"]}


def public_opportunity_target_ids(hybrid=False):
    """Return public job/opening target IDs in the current opportunity scope."""
    c = conn()
    rows = c.execute(
        _opportunity_cte(hybrid=hybrid)
        + " SELECT DISTINCT job_id FROM opportunities"
    ).fetchall()
    c.close()
    return {str(row["job_id"] or "") for row in rows if row["job_id"]}


def is_public_opportunity_target(target_id, hybrid=False):
    """True when a job/opening target is present in the public opportunity scope."""
    target_id = str(target_id or "").strip()
    if not target_id:
        return False
    c = conn()
    row = c.execute(
        _opportunity_cte(hybrid=hybrid)
        + " SELECT 1 FROM opportunities WHERE job_id=? LIMIT 1",
        (target_id,),
    ).fetchone()
    c.close()
    return bool(row)


def get_job_catalog_stats(hybrid=False):
    """Return one auditable set of counts for the public opportunity catalog.

    The formulas intentionally mirror ``search_job_opportunities``.  A recruitment
    record contributes either one direct job or all accepted child openings, never
    both. Unpublished parent records remain auditable but are not user-visible.
    """
    c = conn()
    has_children = """EXISTS (
        SELECT 1 FROM job_openings child
        WHERE child.parent_job_id=jobs.job_id
          AND child.review_status IN ('structured','verified')
          AND TRIM(COALESCE(child.position,''))<>''
    )"""
    base = c.execute(f"""SELECT
        COUNT(*) AS recruitment_records,
        SUM(CASE WHEN NOT {has_children}
          AND (COALESCE(jobs.position_is_single,is_single_position(jobs.position))=1 OR jobs.data_quality='verified_public_platform_single_job')
          THEN 1 ELSE 0 END) AS direct_jobs,
        SUM(CASE WHEN NOT {has_children}
          AND (COALESCE(jobs.position_is_single,is_single_position(jobs.position))=1 OR jobs.data_quality='verified_public_platform_single_job')
          AND COALESCE(jobs.deadline_status,'UNKNOWN') NOT IN ('EXPIRED','OFFICIAL_CLOSED')
          THEN 1 ELSE 0 END) AS active_direct_jobs,
        SUM(CASE WHEN NOT {has_children}
          AND COALESCE(jobs.position_is_multi_scope,is_explicit_multi_position_scope(jobs.position))=1
          THEN 1 ELSE 0 END) AS pending_split_rows,
        SUM(CASE WHEN NOT {has_children}
          AND COALESCE(jobs.position_is_multi_scope,is_explicit_multi_position_scope(jobs.position))=1
          AND COALESCE(jobs.deadline_status,'UNKNOWN') NOT IN ('EXPIRED','OFFICIAL_CLOSED')
          THEN 1 ELSE 0 END) AS active_pending_split_rows,
        SUM(CASE WHEN NOT {has_children}
          AND COALESCE(jobs.position_is_single,is_single_position(jobs.position))=0
          AND COALESCE(jobs.data_quality,'')<>'verified_public_platform_single_job'
          AND COALESCE(jobs.position_is_multi_scope,is_explicit_multi_position_scope(jobs.position))=0
          THEN 1 ELSE 0 END) AS unpublished_rows
        FROM jobs""").fetchone()
    visible = c.execute(_opportunity_cte(hybrid=hybrid) + """ SELECT
        COUNT(*) AS visible_rows,
        SUM(CASE WHEN COALESCE(deadline_status,'UNKNOWN')
                      NOT IN ('EXPIRED','OFFICIAL_CLOSED') THEN 1 ELSE 0 END) AS active_visible_rows,
        SUM(CASE WHEN parent_job_id IS NULL AND recommendation_target='atomic' THEN 1 ELSE 0 END) AS direct_jobs,
        SUM(CASE WHEN parent_job_id IS NOT NULL THEN 1 ELSE 0 END) AS split_jobs,
        SUM(CASE WHEN opening_quality='pending_split' THEN 1 ELSE 0 END) AS pending_split_rows,
        SUM(CASE WHEN opening_quality='verified' THEN 1 ELSE 0 END) AS verified_split_jobs,
        SUM(CASE WHEN opening_quality='structured' THEN 1 ELSE 0 END) AS structured_split_jobs
        FROM opportunities""").fetchone()
    legacy_visible = c.execute(
        _opportunity_cte(hybrid=False) + " SELECT COUNT(*) FROM opportunities"
    ).fetchone()[0]
    source_records = c.execute("SELECT COUNT(*) FROM job_source_records").fetchone()[0]
    source_occurrences = c.execute("SELECT COUNT(*) FROM job_source_occurrences").fetchone()[0]
    c.close()
    unpublished = int(base["unpublished_rows"] or 0)
    return {
        "visibleRows": int(visible["visible_rows"] or 0),
        "legacyVisibleRows": int(legacy_visible or 0),
        "activeVisibleRows": int(visible["active_visible_rows"] or 0),
        "recruitmentRecords": int(base["recruitment_records"] or 0),
        "directJobs": int(visible["direct_jobs"] or 0),
        "splitJobs": int(visible["split_jobs"] or 0),
        "pendingSplitRows": int(visible["pending_split_rows"] or 0),
        "verifiedSplitJobs": int(visible["verified_split_jobs"] or 0),
        "structuredSplitJobs": int(visible["structured_split_jobs"] or 0),
        "confirmedDuplicateReduction": max(
            0, int(legacy_visible or 0) - int(visible["visible_rows"] or 0)),
        "unpublishedRows": unpublished,
        "sourceRecords": int(source_records or 0),
        "sourceOccurrences": int(source_occurrences or 0),
        "countDefinition": "全部可见招聘目标=直接单岗位+已拆分单岗位+有明确岗位范围的待细分招聘信息；真正上游未公开记录仅保留在治理层",
    }


def get_cached_job_catalog_stats(hybrid=False):
    return _cached_catalog_aggregate(
        "job_catalog_stats", hybrid, get_job_catalog_stats)


def peek_cached_job_catalog_stats(hybrid=False):
    """Read an aggregate for a page response without synchronously rebuilding it."""
    return _cached_catalog_aggregate(
        "job_catalog_stats", hybrid, get_job_catalog_stats,
        allow_stale=True, recompute=False)


def get_job_visibility_ledger(hybrid=False):
    """Return a closed, reason-coded ledger for every stored job/opening row."""
    c = conn()
    display = c.execute(_opportunity_cte(hybrid=hybrid) + """ SELECT
        COUNT(*) AS total,
        SUM(CASE WHEN COALESCE(deadline_status,'UNKNOWN')
                      NOT IN ('EXPIRED','OFFICIAL_CLOSED') THEN 1 ELSE 0 END) AS active,
        SUM(CASE WHEN COALESCE(deadline_status,'UNKNOWN')
                      IN ('EXPIRED','OFFICIAL_CLOSED') THEN 1 ELSE 0 END) AS historical,
        SUM(CASE WHEN COALESCE(deadline_status,'UNKNOWN')='UNKNOWN' THEN 1 ELSE 0 END) AS status_unknown
        FROM opportunities""").fetchone()
    legacy_total = c.execute(
        _opportunity_cte(hybrid=False) + " SELECT COUNT(*) FROM opportunities"
    ).fetchone()[0]
    replaced_parent = c.execute("""SELECT COUNT(*) FROM jobs
        WHERE EXISTS (SELECT 1 FROM job_openings child
                       WHERE child.parent_job_id=jobs.job_id
                         AND child.review_status IN ('structured','verified')
                         AND TRIM(COALESCE(child.position,''))<>'')""").fetchone()[0]
    migration_hidden = c.execute("""SELECT COUNT(*) FROM jobs
        WHERE NOT EXISTS (SELECT 1 FROM job_openings child
                          WHERE child.parent_job_id=jobs.job_id
                            AND child.review_status IN ('structured','verified')
                            AND TRIM(COALESCE(child.position,''))<>'')
          AND EXISTS (SELECT 1 FROM company_migration_job_baselines baseline
                      JOIN company_source_migrations migration
                        ON migration.company_id=baseline.company_id
                     WHERE baseline.job_id=jobs.job_id
                       AND baseline.was_legacy_present=0
                       AND migration.migration_state NOT IN
                           ('OFFICIAL_PRIMARY','FALLBACK_ACTIVE','ROLLBACK_REQUIRED'))""").fetchone()[0]
    not_single = c.execute("""SELECT COUNT(*) FROM jobs
        WHERE NOT EXISTS (SELECT 1 FROM job_openings child
                          WHERE child.parent_job_id=jobs.job_id
                            AND child.review_status IN ('structured','verified')
                            AND TRIM(COALESCE(child.position,''))<>'')
          AND NOT EXISTS (SELECT 1 FROM company_migration_job_baselines baseline
                          JOIN company_source_migrations migration
                            ON migration.company_id=baseline.company_id
                         WHERE baseline.job_id=jobs.job_id
                           AND baseline.was_legacy_present=0
                           AND migration.migration_state NOT IN
                               ('OFFICIAL_PRIMARY','FALLBACK_ACTIVE','ROLLBACK_REQUIRED'))
          AND COALESCE(position_is_single,is_single_position(position))=0
          AND COALESCE(data_quality,'')<>'verified_public_platform_single_job'
          AND COALESCE(position_is_multi_scope,is_explicit_multi_position_scope(position))=0""").fetchone()[0]
    pending_opening = c.execute("""SELECT COUNT(*) FROM job_openings
        WHERE review_status NOT IN ('structured','verified')
           OR TRIM(COALESCE(position,''))=''""").fetchone()[0]
    needs_information = c.execute(_opportunity_cte(hybrid=hybrid) + """ SELECT COUNT(*)
        FROM opportunities opp
        LEFT JOIN job_enrichments e ON e.job_id=COALESCE(opp.parent_job_id,opp.job_id)
        WHERE TRIM(COALESCE(opp.company,'')) IN ('','企业未公开')
           OR TRIM(COALESCE(opp.location,''))=''
           OR TRIM(COALESCE(opp.apply_url,''))=''
           OR TRIM(COALESCE(e.description,opp.requirements,''))=''""").fetchone()[0]
    qualification_unknown = c.execute(_opportunity_cte(hybrid=hybrid) + """ SELECT COUNT(*)
        FROM opportunities opp
        LEFT JOIN job_graduate_eligibility g ON g.job_id=opp.root_job_id
        WHERE COALESCE(g.audience_type,'UNCERTAIN') IN ('UNCERTAIN','UNKNOWN')""").fetchone()[0]
    jobs_total = c.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    openings_total = c.execute("SELECT COUNT(*) FROM job_openings").fetchone()[0]
    c.close()
    duplicate = max(0, int(legacy_total or 0) - int(display["total"] or 0))
    excluded = {
        "SPLIT_INTO_OPENINGS": int(replaced_parent or 0),
        "MIGRATION_STATE_HIDDEN": int(migration_hidden or 0),
        "NOT_A_SINGLE_JOB": int(not_single or 0),
        "POSSIBLE_SPLIT_PENDING_REVIEW": int(pending_opening or 0),
        "DUPLICATE_CONFIRMED": duplicate,
    }
    database_records = int(jobs_total or 0) + int(openings_total or 0)
    reconciled = int(display["active"] or 0) + int(display["historical"] or 0) + sum(excluded.values())
    return {
        "databaseRelatedRecords": database_records,
        "totalDisplayable": int(display["total"] or 0),
        "active": int(display["active"] or 0),
        "statusUnknown": int(display["status_unknown"] or 0),
        "needsInformation": int(needs_information or 0),
        "qualificationUnknown": int(qualification_unknown or 0),
        "inactiveOrHistorical": int(display["historical"] or 0),
        "excludedDuplicate": duplicate,
        "excludedByReason": excluded,
        "reconciledTotal": reconciled,
        "gap": database_records - reconciled,
    }


def get_cached_job_visibility_ledger(hybrid=False):
    return _cached_catalog_aggregate(
        "job_visibility_ledger", hybrid, get_job_visibility_ledger)


def peek_cached_job_visibility_ledger(hybrid=False):
    """Read a ledger for a page response without synchronously rebuilding it."""
    return _cached_catalog_aggregate(
        "job_visibility_ledger", hybrid, get_job_visibility_ledger,
        allow_stale=True, recompute=False)

def get_catalog_consistency_audit():
    """Compare the three admin-facing catalog views using one count definition.

    The public job catalog and company catalog intentionally exclude expired or
    officially closed openings.  Source registry counts are kept separately
    because one opening may be reported by several sources; they are therefore
    compared as an audit trail, never added to the public opportunity total.
    """
    catalog = get_job_catalog_stats()
    c = conn()
    company_row = c.execute(_company_catalog_cte() + """ SELECT
            COUNT(*) AS companies, COALESCE(SUM(job_count),0) AS active_jobs
        FROM (
            SELECT company_key(cj.company) AS company_key, COUNT(*) AS job_count
            FROM company_jobs cj
            GROUP BY company_key(cj.company)
        ) grouped""").fetchone()
    watched_row = c.execute(
        "SELECT COUNT(*) AS total, COUNT(DISTINCT company_key) AS companies "
        "FROM company_watches").fetchone()
    watched_active = c.execute(_company_catalog_cte() + """ SELECT COUNT(DISTINCT w.company_key)
        FROM company_watches w
        WHERE EXISTS (SELECT 1 FROM company_jobs cj
                      WHERE company_key(cj.company)=w.company_key)""").fetchone()[0] or 0
    no_company_direct = c.execute("""SELECT COUNT(*) FROM jobs
        WHERE TRIM(COALESCE(company,''))=''
          AND NOT EXISTS (SELECT 1 FROM job_openings child
                          WHERE child.parent_job_id=jobs.job_id
                            AND child.review_status IN ('structured','verified')
                            AND TRIM(COALESCE(child.position,''))<>'')
          AND (COALESCE(position_is_single,is_single_position(position))=1
               OR data_quality='verified_public_platform_single_job'
               OR COALESCE(position_is_multi_scope,is_explicit_multi_position_scope(position))=1)
          AND COALESCE(deadline_status,'UNKNOWN') NOT IN ('EXPIRED','OFFICIAL_CLOSED')""").fetchone()[0] or 0
    no_company_split = c.execute("""SELECT COUNT(*) FROM job_openings o
        JOIN jobs p ON p.job_id=o.parent_job_id
        WHERE o.review_status IN ('structured','verified')
          AND TRIM(COALESCE(o.position,''))<>''
          AND TRIM(COALESCE(o.company,p.company,''))=''
          AND COALESCE(NULLIF(o.deadline_status,''),p.deadline_status,'UNKNOWN')
              NOT IN ('EXPIRED','OFFICIAL_CLOSED')""").fetchone()[0] or 0
    c.close()

    registry = get_company_source_registry_rows(include_pending=True)
    registry_recruitment = sum(int(row.get("recruitmentRecords") or 0) for row in registry)
    registry_independent = sum(int(row.get("independentJobCount") or 0) for row in registry)
    registry_active = sum(int(row.get("activeVisibleRows") or 0) for row in registry)
    health = {}
    for row in registry:
        state = str(row.get("health_status") or row.get("state") or "not_run")
        health[state] = health.get(state, 0) + 1

    company_active_jobs = int(company_row["active_jobs"] or 0)
    checks = {
        "jobCompanyActiveRows": {
            "ok": company_active_jobs + int(no_company_direct) + int(no_company_split) == int(catalog["activeVisibleRows"]),
            "jobCatalog": int(catalog["activeVisibleRows"]),
            "companyCatalog": company_active_jobs,
            "withoutCompany": int(no_company_direct) + int(no_company_split),
            "difference": company_active_jobs + int(no_company_direct) + int(no_company_split) - int(catalog["activeVisibleRows"]),
        },
        "recruitmentRecords": {
            "ok": int(catalog["visibleRows"]) == (
                int(catalog["directJobs"]) + int(catalog["pendingSplitRows"]) + int(catalog["splitJobs"])
            ),
            "recruitmentRecords": int(catalog["recruitmentRecords"]),
            "visibleRows": int(catalog["visibleRows"]),
            "directJobs": int(catalog["directJobs"]),
            "pendingSplitRows": int(catalog["pendingSplitRows"]),
            "splitJobs": int(catalog["splitJobs"]),
        },
        "sourceOccurrences": {
            "ok": int(catalog["sourceOccurrences"]) >= int(catalog["sourceRecords"]),
            "sourceRecords": int(catalog["sourceRecords"]),
            "sourceOccurrences": int(catalog["sourceOccurrences"]),
        },
        "watchedCompanies": {
            "ok": int(watched_active) <= int(watched_row["total"] or 0),
            "total": int(watched_row["total"] or 0),
            "active": int(watched_active),
        },
    }
    return {
        "generatedAt": now_iso(),
        "ok": all(item["ok"] for item in checks.values()),
        "checks": checks,
        "catalog": catalog,
        "companyCatalog": {
            "activeCompanies": int(company_row["companies"] or 0),
            "activeJobRows": company_active_jobs,
            "withoutCompanyRows": int(no_company_direct) + int(no_company_split),
        },
        "watch": {
            "watchedRows": int(watched_row["total"] or 0),
            "watchedCompanies": int(watched_row["companies"] or 0),
            "watchedActiveCompanies": int(watched_active),
        },
        "sourceRegistry": {
            "registeredSources": len(registry),
            "verifiedSources": sum(1 for row in registry if row.get("review_status") == "verified"),
            "recruitmentRecordsAcrossSources": registry_recruitment,
            "independentJobsAcrossSources": registry_independent,
            "activeRowsAcrossSources": registry_active,
            "health": health,
        },
        "definition": "岗位库与公司库均按当前在招的直接单岗位+已结构化拆分岗位计数；来源注册表为来源维度审计，重复上报不合并进岗位库总数。",
    }

def _company_catalog_cte(hybrid=False, active_only=True):
    """Use the exact public opportunity identity for every company aggregation."""
    active = (" AND COALESCE(deadline_status,'UNKNOWN') "
              "NOT IN ('EXPIRED','OFFICIAL_CLOSED')") if active_only else ""
    return _opportunity_cte(hybrid=hybrid) + """, company_jobs AS (
        SELECT job_id,root_job_id,canonical_employer_id AS employer_id,
               canonical_employer_name AS company,source_display_subject,
               recruiting_organization_id,recruiting_organization_name,
               location,industry,canonical_enterprise_nature AS enterprise_nature,
               deadline_status,last_change_at,hybrid_canonical_job_id
          FROM opportunities
         WHERE TRIM(COALESCE(canonical_employer_name,''))<>''
           AND canonical_employer_name<>'企业未公开'""" + active + "\n    )"


def get_company_visibility_audit():
    """Explain why an upstream company is or is not present in the public catalog."""
    c = conn()
    source = c.execute("""SELECT
        COUNT(DISTINCT TRIM(company)) AS names,
        COUNT(DISTINCT company_key(company)) AS entities
        FROM (
          SELECT company FROM job_source_records
          UNION ALL
          SELECT company FROM source_company_leads
        ) WHERE TRIM(COALESCE(company,''))<>''""").fetchone()
    active = c.execute("""SELECT
        COUNT(DISTINCT TRIM(company)) AS names,
        COUNT(DISTINCT company_key(company)) AS entities
        FROM (
          SELECT company FROM jobs
           WHERE COALESCE(deadline_status,'UNKNOWN')
                 NOT IN ('EXPIRED','OFFICIAL_CLOSED')
          UNION ALL
          SELECT company FROM source_company_leads WHERE active=1
        ) WHERE TRIM(COALESCE(company,''))<>''""").fetchone()
    visible = c.execute(_company_catalog_cte() + """ SELECT
        COUNT(DISTINCT TRIM(company)) AS names,
        COUNT(DISTINCT company_key(company)) AS entities,
        COUNT(*) AS jobs FROM company_jobs""").fetchone()
    governance_only = c.execute(_company_catalog_cte() + """,
        active_companies AS (
          SELECT DISTINCT company_key(company) AS company_id
          FROM jobs WHERE TRIM(COALESCE(company,''))<>''
            AND COALESCE(deadline_status,'UNKNOWN') NOT IN ('EXPIRED','OFFICIAL_CLOSED')
          UNION
          SELECT DISTINCT company_key(company) AS company_id
          FROM source_company_leads
          WHERE active=1 AND TRIM(COALESCE(company,''))<>''
        ),
        visible_companies AS (
          SELECT DISTINCT company_key(company) AS company_id FROM company_jobs
        )
        SELECT COUNT(*) FROM active_companies a
        WHERE NOT EXISTS (
          SELECT 1 FROM visible_companies v WHERE v.company_id=a.company_id
        )""").fetchone()[0] or 0
    closed_only = c.execute("""WITH source_companies AS (
          SELECT DISTINCT company_key(company) AS company_id
          FROM job_source_records WHERE TRIM(COALESCE(company,''))<>''
          UNION
          SELECT DISTINCT company_key(company) AS company_id
          FROM source_company_leads WHERE TRIM(COALESCE(company,''))<>''
        ), active_companies AS (
          SELECT DISTINCT company_key(company) AS company_id
          FROM jobs WHERE TRIM(COALESCE(company,''))<>''
            AND COALESCE(deadline_status,'UNKNOWN') NOT IN ('EXPIRED','OFFICIAL_CLOSED')
          UNION
          SELECT DISTINCT company_key(company) AS company_id
          FROM source_company_leads
          WHERE active=1 AND TRIM(COALESCE(company,''))<>''
        )
        SELECT COUNT(*) FROM source_companies s
        WHERE NOT EXISTS (
          SELECT 1 FROM active_companies a WHERE a.company_id=s.company_id
        )""").fetchone()[0] or 0
    direct = c.execute("""SELECT COUNT(DISTINCT company_key(j.company))
        FROM jobs j
        WHERE TRIM(COALESCE(j.company,''))<>''
          AND COALESCE(j.deadline_status,'UNKNOWN') NOT IN ('EXPIRED','OFFICIAL_CLOSED')
          AND NOT EXISTS (
            SELECT 1 FROM job_openings child
            WHERE child.parent_job_id=j.job_id
              AND child.review_status IN ('structured','verified')
              AND TRIM(COALESCE(child.position,''))<>''
          )
          AND (COALESCE(j.position_is_single,is_single_position(j.position))=1
               OR j.data_quality='verified_public_platform_single_job'
               OR COALESCE(j.position_is_multi_scope,is_explicit_multi_position_scope(j.position))=1)""").fetchone()[0] or 0
    split = c.execute("""SELECT COUNT(DISTINCT company_key(
          COALESCE(NULLIF(o.company,''),p.company)))
        FROM job_openings o JOIN jobs p ON p.job_id=o.parent_job_id
        WHERE o.review_status IN ('structured','verified')
          AND TRIM(COALESCE(o.position,''))<>''
          AND COALESCE(NULLIF(o.deadline_status,''),p.deadline_status,'UNKNOWN')
              NOT IN ('EXPIRED','OFFICIAL_CLOSED')""").fetchone()[0] or 0
    by_source = c.execute("""WITH source_visibility AS (
        SELECT r.source_id,company_key(r.company) AS company_id,
          CASE WHEN (
            EXISTS (
              SELECT 1 FROM job_openings child
              WHERE child.parent_job_id=j.job_id
                AND child.review_status IN ('structured','verified')
                AND TRIM(COALESCE(child.position,''))<>''
            ) OR (
              (COALESCE(j.position_is_single,is_single_position(j.position))=1
               OR j.data_quality='verified_public_platform_single_job'
               OR COALESCE(j.position_is_multi_scope,is_explicit_multi_position_scope(j.position))=1)
            )
          ) AND COALESCE(j.deadline_status,'UNKNOWN')
                NOT IN ('EXPIRED','OFFICIAL_CLOSED')
          THEN 1 ELSE 0 END AS visible
        FROM job_source_records r JOIN jobs j ON j.job_id=r.job_id
        WHERE TRIM(COALESCE(r.company,''))<>''
        UNION ALL
        SELECT source_id,company_key(company) AS company_id,0 AS visible
          FROM source_company_leads
         WHERE TRIM(COALESCE(company,''))<>''
      )
      SELECT source_id,COUNT(DISTINCT company_id) AS upstream_companies,
             COUNT(DISTINCT CASE WHEN visible=1 THEN company_id END) AS visible_companies
        FROM source_visibility GROUP BY source_id
       ORDER BY upstream_companies DESC""").fetchall()
    c.close()
    active_entities = int(active["entities"] or 0)
    visible_entities = int(visible["entities"] or 0)
    return {
        "generatedAt": now_iso(),
        "sourceCompanyNames": int(source["names"] or 0),
        "sourceCompanyEntities": int(source["entities"] or 0),
        "activeRecruitmentCompanyNames": int(active["names"] or 0),
        "activeRecruitmentCompanies": active_entities,
        "visibleCompanyNames": int(visible["names"] or 0),
        "visibleCompanies": visible_entities,
        "visibleJobs": int(visible["jobs"] or 0),
        "directVisibleCompanies": int(direct),
        "splitVisibleCompanies": int(split),
        "governanceOnlyActiveCompanies": int(governance_only),
        "closedOnlyCompanies": int(closed_only),
        "visibilityRate": round(
            visible_entities * 100 / active_entities, 1) if active_entities else 0,
        "bySource": [dict(row) for row in by_source],
        "definition": "有上游招聘记录不等于已有独立岗位；只有岗位名和企业证据足够明确的记录进入公司库，未公开岗位名的公司继续保留在治理层等待来源补充。",
    }

def _company_job_locations_aggregate_sql():
    """Return the portable public display aggregation for company job locations.

    The historical PostgreSQL ``group_concat`` compatibility aggregate appends
    text once per input row. It is suitable for small reports, but becomes
    quadratic when the full public opportunity relation is grouped before a
    company filter. PostgreSQL has a native, set-oriented aggregate; SQLite
    retains its compatible built-in expression.
    """
    if db.database_backend(DB_PATH) == "postgresql":
        aggregate = "STRING_AGG(DISTINCT {value},',')"
    else:
        aggregate = "GROUP_CONCAT(DISTINCT {value})"
    job_locations = aggregate.format(value="company_jobs.location")
    translated_locations = aggregate.format(
        value="NULLIF(location_translation.location_zh,'')")
    return ("COALESCE(" + job_locations + ",'') || ',' || "
            "COALESCE(" + translated_locations + ",'')")


def _company_governance_projection_cte():
    """Project company governance fields once for public catalog reads.

    The fact table has one current row per subject and field. A set-based
    projection avoids evaluating correlated fact lookups for every public
    company in a filtered, paginated catalog request.
    """
    return """,
    company_governance_projection AS (
        SELECT subject_id AS employer_id,
               MAX(CASE WHEN field_name='industry' THEN status END) AS industry_status,
               MAX(CASE WHEN field_name='industry' AND status='CONFIRMED'
                        THEN normalized_value END) AS confirmed_industry,
               MAX(CASE WHEN field_name='enterprise_nature' THEN status END)
                 AS enterprise_nature_status,
               MAX(CASE WHEN field_name='enterprise_nature' AND status='CONFIRMED'
                        THEN normalized_value END) AS confirmed_enterprise_nature,
               MAX(CASE WHEN field_name='hq_location' THEN status END) AS hq_location_status,
               MAX(CASE WHEN field_name='hq_location' AND status='CONFIRMED'
                        THEN normalized_value END) AS confirmed_hq_location
          FROM governance_facts
         WHERE subject_type='company'
           AND field_name IN ('industry','enterprise_nature','hq_location')
         GROUP BY subject_id
    )"""


def _employer_catalog_cte(hybrid=False, location_terms=(), location_indexed=False):
    base = _company_catalog_cte(hybrid=hybrid, active_only=False) + """,
    company_job_aggregates AS (
        SELECT employer_id,
               /*
                * public_job_count is the identity count for the current
                * public opportunity projection.  Historical status is a
                * separate fact (historical_job_count); it must not make the
                * company card/detail totals diverge from the projection.
                */
               COUNT(DISTINCT company_jobs.job_id) AS public_job_count,
               COUNT(DISTINCT company_jobs.job_id) AS visible_job_count,
               COUNT(DISTINCT CASE WHEN COALESCE(deadline_status,'UNKNOWN')
                              IN ('OPEN','CLOSING_SOON','DUE_TODAY','ROLLING')
                              THEN company_jobs.job_id END) AS active_job_count,
               COUNT(DISTINCT CASE WHEN COALESCE(deadline_status,'UNKNOWN')
                              IN ('EXPIRED','OFFICIAL_CLOSED')
                              THEN company_jobs.job_id END) AS historical_job_count,
               COUNT(DISTINCT CASE WHEN deadline_status IN ('CLOSING_SOON','DUE_TODAY')
                              THEN company_jobs.job_id END) AS urgent_count,
               MIN(industry) AS job_industry,MIN(enterprise_nature) AS job_company_nature,
               """ + _company_job_locations_aggregate_sql() + """ AS locations,
               MAX(last_change_at) AS last_updated
          FROM company_jobs
          LEFT JOIN job_translations location_translation
            ON location_translation.job_id=company_jobs.job_id
         GROUP BY employer_id
    )"""
    return base + _company_location_filter_cte(location_terms, location_indexed)


def _company_location_filter_cte(location_terms=(), location_indexed=False):
    """Return a company match CTE using the same public job-location facts.

    Company cards expose recruitment regions derived from public opportunities.
    This relation deliberately joins those same opportunity rows instead of
    using an employer address or a truncated display string.  The indexed path
    is used by PostgreSQL after v0022; SQLite and unknown free text retain the
    bounded LIKE/translation fallback used by older local fixtures.
    """
    terms = tuple(str(value).strip() for value in (location_terms or ())
                  if str(value).strip())
    if not terms:
        return ""
    literals = ",".join("'" + value.replace("'", "''") + "'" for value in terms)
    if location_indexed:
        return """,
    company_location_matches AS (
        SELECT DISTINCT cj.employer_id
          FROM company_jobs cj
          JOIN job_location_terms location_filter
            ON location_filter.job_id=cj.job_id
         WHERE location_filter.location_term IN (""" + literals + ")\n    )"
    clauses = []
    for value in terms:
        literal = "'%' || '" + value.replace("'", "''") + "' || '%'"
        clauses.append(
            "(cj.location LIKE " + literal + " OR EXISTS (SELECT 1 FROM job_translations jt "
            "WHERE jt.job_id=cj.job_id AND jt.location_zh LIKE " + literal + "))"
        )
    return """,
    company_location_matches AS (
        SELECT DISTINCT cj.employer_id
          FROM company_jobs cj
         WHERE """ + " OR ".join(clauses) + "\n    )"


def _public_recruitment_regions(stored_value="", job_locations=(), limit=0):
    """Expose only locations reproducible from current public opportunities.

    ``employer_entities.recruitment_regions`` remains a migration/governance
    field. It may contain stale source rows and therefore cannot add a public
    card location that the public opportunity relation cannot reproduce.
    """
    del stored_value
    values = public_contracts.normalize_regions(job_locations)
    return values[:int(limit)] if limit else values


def _public_company_location_fields(item):
    """Expose only reviewed company-level location facts.

    Recruitment regions are populated separately from job rows and must never
    be promoted to a headquarters or registered-office location here.
    """
    stored_value = public_contracts.normalize_text(item.pop("company_location", ""))
    stored_kind = public_contracts.normalize_text(item.pop("company_location_type", "")).upper()
    stored_source = public_contracts.normalize_text(item.pop("company_location_source", ""))
    stored_verified_at = public_contracts.normalize_text(item.pop("company_location_verified_at", ""))
    try:
        evidence = json.loads(item.pop("public_quality_evidence", "{}") or "{}")
    except (TypeError, ValueError):
        evidence = {}
    value, kind, source = public_contracts.verified_company_location(evidence)
    if (stored_value and stored_kind in public_contracts.LOCATION_TYPES and stored_source
            and value and kind and source
            and (stored_value, stored_kind, stored_source) == (value, kind, source)):
        item["company_location"] = stored_value
        item["location_type"] = stored_kind
        if stored_verified_at:
            item["company_location_verified_at"] = stored_verified_at
    elif value and kind and source:
        item["company_location"] = value
        item["location_type"] = kind
    else:
        item["company_location"] = ""
        item["location_type"] = ""
    return item


def _public_company_sources(connection, employer_id):
    rows = connection.execute("""SELECT careers_url,verified_at
        FROM company_source_registry
        WHERE company_id=? AND review_status='verified'
          AND TRIM(COALESCE(careers_url,''))<>''
        ORDER BY source_priority DESC,careers_url""", (employer_id,)).fetchall()
    sources, seen = [], set()
    for row in rows:
        url = str(row["careers_url"] or "").strip()
        if not url or url in seen:
            continue
        seen.add(url)
        sources.append({"label": "官方招聘网站", "url": url})
    verified_values = [str(row["verified_at"] or "").strip() for row in rows
                       if str(row["verified_at"] or "").strip()]
    return sources[:5], max(verified_values) if verified_values else ""


def _company_identity_predicates(alias="e", include_non_public=False):
    prefix = str(alias).strip() + "."
    display_name = "TRIM(COALESCE(" + prefix + "canonical_name,''))"
    predicates = [
        prefix + "employer_status='ACTIVE'",
        prefix + "mapping_status='MAPPED'",
    ]
    if include_non_public:
        return predicates
    # Fail closed for technical display values even before an operator has run
    # the quality backfill. This prevents a missed rollout step leaking IDs.
    predicates.extend([
        display_name + "<>''",
        prefix + "canonical_name NOT LIKE '$%'",
        "LOWER(" + prefix + "canonical_name) NOT LIKE 'http%'",
        "LOWER(" + prefix + "canonical_name) NOT LIKE 'www.%'",
        prefix + "canonical_name NOT LIKE '%@%'",
        prefix + "canonical_name<>" + prefix + "employer_id",
        # Portable fail-closed guards used by both SQLite and PostgreSQL.  The
        # quality ledger remains authoritative, but these prevent a missed
        # backfill from exposing the most common raw technical identifiers.
        "NOT (LENGTH(" + display_name + ")=36"
        " AND SUBSTR(" + display_name + ",9,1)='-'"
        " AND SUBSTR(" + display_name + ",14,1)='-'"
        " AND SUBSTR(" + display_name + ",19,1)='-'"
        " AND SUBSTR(" + display_name + ",24,1)='-')",
        "NOT (LENGTH(" + display_name + ")>=15 AND ("
        "LOWER(SUBSTR(" + display_name + ",1,3))='co_' OR "
        "LOWER(SUBSTR(" + display_name + ",1,4))='emp_' OR "
        "LOWER(SUBSTR(" + display_name + ",1,8))='company_' OR "
        "LOWER(SUBSTR(" + display_name + ",1,7))='entity_'))",
        "LOWER(" + display_name + ") NOT LIKE 'sha1:%'",
        "LOWER(" + display_name + ") NOT LIKE 'sha256:%'",
        "LOWER(" + display_name + ") NOT LIKE 'md5:%'",
        # Keep the SQL projection aligned with public_contracts' fail-closed
        # identifier matcher. These are structured lineage/key values, not
        # human-facing employer names.
        "LOWER(" + display_name + ") NOT IN ("
        "'company_key','employer_id','employer_entity_id',"
        "'canonical_employer_id','source_id','source_record_id',"
        "'source_record_key','opening_id','canonical_job_id','job_id',"
        "'record_id','row_id','option_id','hash')",
        "NOT (LOWER(SUBSTR(" + display_name + ",1,4)) IN "
        "('opt_','opt:','opt-','org_','org:','org-'))",
        # Provider option IDs also occur as ``optABC123``.  Keep ordinary
        # names such as ``Optiver`` (all-lowercase suffix) while rejecting
        # mixed-case or numeric opaque tokens, matching public_contracts.
        "NOT (LOWER(SUBSTR(" + display_name + ",1,3))='opt' AND "
        "LENGTH(" + display_name + ")>=6 AND (("
        + display_name + " NOT LIKE '% %' AND ("
        "LOWER(SUBSTR(" + display_name + ",4))<>SUBSTR(" + display_name + ",4) OR "
        "SUBSTR(" + display_name + ",4) LIKE '%0%' OR "
        "SUBSTR(" + display_name + ",4) LIKE '%1%' OR "
        "SUBSTR(" + display_name + ",4) LIKE '%2%' OR "
        "SUBSTR(" + display_name + ",4) LIKE '%3%' OR "
        "SUBSTR(" + display_name + ",4) LIKE '%4%' OR "
        "SUBSTR(" + display_name + ",4) LIKE '%5%' OR "
        "SUBSTR(" + display_name + ",4) LIKE '%6%' OR "
        "SUBSTR(" + display_name + ",4) LIKE '%7%' OR "
        "SUBSTR(" + display_name + ",4) LIKE '%8%' OR "
        "SUBSTR(" + display_name + ",4) LIKE '%9%')) OR "
        "LOWER(" + display_name + ") LIKE '% opt%'))",
        "NOT (LOWER(SUBSTR(" + display_name + ",1,3)) IN "
        "('co_','co:','co-','j_','j:','j-'))",
        "NOT (LOWER(SUBSTR(" + display_name + ",1,7)) IN "
        "('source_','source:','source-'))",
        "NOT (LOWER(SUBSTR(" + display_name + ",1,8)) IN "
        "('opening_','opening:','opening-'))",
        prefix + "public_quality_status NOT IN "
        "('INVALID_PLACEHOLDER','IDENTITY_CONFLICT','DISABLED')",
        "(" + prefix + "public_quality_rule_version<>"
        + "'" + company_public_quality.RULE_VERSION + "' OR "
        + prefix + "public_quality_status IN ('PUBLIC_READY','LOCATION_PENDING'))",
    ])
    return predicates


_COMPANY_NAME_PLACEHOLDERS_SQL = (
    "'','企业未公开','公司名称待确认','主体待确认','未知','未知公司',"
    "'未命名公司','未公开','待确认','待补充','暂无','无','n/a','na',"
    "'null','none','unknown','unnamed','company'"
)


def _company_name_pending_sql(alias="e"):
    """Portable SQL predicate for names that cannot be shown as identity facts."""
    prefix = str(alias).strip() + "."
    name = "TRIM(COALESCE(" + prefix + "canonical_name,''))"
    lower = "LOWER(" + name + ")"
    return "(" + " OR ".join((
        prefix + "public_quality_status IN ('INVALID_PLACEHOLDER','DISABLED')",
        lower + " IN (" + _COMPANY_NAME_PLACEHOLDERS_SQL + ")",
        lower + " LIKE 'http%'",
        lower + " LIKE 'www.%'",
        name + " LIKE '$%'",
        name + " LIKE '%@%'",
        name + "=" + prefix + "employer_id",
        "(LENGTH(" + name + ")=36 AND SUBSTR(" + name + ",9,1)='-'"
        " AND SUBSTR(" + name + ",14,1)='-' AND SUBSTR(" + name + ",19,1)='-'"
        " AND SUBSTR(" + name + ",24,1)='-')",
        "(LOWER(" + name + ") LIKE 'co_%' OR LOWER(" + name + ") LIKE 'emp_%'"
        " OR LOWER(" + name + ") LIKE 'company_%' OR LOWER(" + name + ") LIKE 'entity_%')",
        "LOWER(" + name + ") LIKE 'sha1:%'",
        "LOWER(" + name + ") LIKE 'sha256:%'",
        "LOWER(" + name + ") LIKE 'md5:%'",
    )) + ")"


def _company_name_status_sql(alias="e"):
    prefix = str(alias).strip() + "."
    return ("CASE WHEN " + prefix + "public_quality_status='IDENTITY_CONFLICT' THEN 'ENTITY_REVIEW'"
            " WHEN " + _company_name_pending_sql(alias) + " THEN 'NAME_PENDING'"
            " ELSE 'VERIFIED' END")


def _company_entity_review_sql(alias="e"):
    prefix = str(alias).strip() + "."
    return prefix + "public_quality_status='IDENTITY_CONFLICT'"


_COMPANY_ORGANIZATION_CONTINUATIONS = (
    "集团", "控股", "有限", "股份", "科技", "物流", "零售", "国际", "金融",
    "数科", "数字", "贸易", "汽车", "工业", "电器", "医药", "健康", "银行",
    "保险", "证券", "基金", "航空", "地产", "能源", "电子", "通信", "网络",
    "软件", "信息", "智能", "制造", "实业", "投资", "资本", "商业", "服务",
    "餐饮", "教育", "文化", "传媒", "咨询", "研究", "设计", "工程", "建设",
    "供应", "中国", "事业", "业务", "区域", "中心", "总部", "分公", "分行",
    "支行", "北京", "上海", "天津", "重庆", "河北", "山西", "辽宁", "吉林",
    "黑龙", "江苏", "浙江", "安徽", "福建", "江西", "山东", "河南", "湖北",
    "湖南", "广东", "海南", "四川", "贵州", "云南", "陕西", "甘肃", "青海",
    "内蒙", "广西", "西藏", "宁夏", "新疆", "香港", "澳门", "华东", "华南",
    "华北", "华中", "西南", "西北", "东北", "亚太", "全球",
)
_COMPANY_ORGANIZATION_CONTINUATIONS_SQL = ",".join(
    "'" + value + "'" for value in _COMPANY_ORGANIZATION_CONTINUATIONS)
_COMPANY_PARENTHETICAL_CONTINUATIONS_SQL = (
    "'(中国','(集团','(全球','(亚太','（中国','（集团','（全球','（亚太'"
)
_COMPANY_SEARCH_SUFFIXES = (
    "供应链", "有限公司", "集团", "控股", "科技", "物流", "零售", "国际",
    "金融", "数科", "数字", "贸易", "汽车", "工业", "电器", "医药",
    "健康", "银行", "保险", "证券", "基金", "航空", "地产", "能源",
    "电子", "通信", "网络", "软件", "信息", "智能", "制造", "实业",
    "投资", "资本", "商业", "服务", "餐饮", "教育", "文化", "传媒",
    "咨询", "研究", "设计", "工程", "建设", "股份",
)


def _company_search_sources(alias="e"):
    return (
        ("employer_aliases", "employer_id", "alias_name",
         "mapping_status='VERIFIED'"),
        ("company_source_assets", "company_id", "company_name",
         "identity_status NOT IN ('invalid','placeholder')"),
        ("company_source_registry", "company_id", "company_name",
         "review_status='verified'"),
        ("company_source_evidence", "company_id", "company_name",
         "confidence>=0.7"),
        ("recruiting_organizations", "canonical_employer_id", "full_name",
         "manual_confirmation_status='CONFIRMED'"),
    )


def _trusted_company_source_sql(name_column):
    return (
        "TRIM(COALESCE(src.{},''))<>'' AND LOWER(TRIM(COALESCE(src.{},'')))"
        " NOT IN (" + _COMPANY_NAME_PLACEHOLDERS_SQL + ")"
        " AND LOWER(TRIM(COALESCE(src.{},''))) NOT LIKE 'http%'"
        " AND LOWER(TRIM(COALESCE(src.{},''))) NOT LIKE 'www.%'"
        " AND TRIM(COALESCE(src.{},'')) NOT LIKE '$%'"
    ).format(name_column, name_column, name_column, name_column, name_column)


def _company_organization_boundary_sql(expr):
    return (
        "(SUBSTR(" + expr + ",LENGTH(?) + 1,2) IN ("
        + _COMPANY_ORGANIZATION_CONTINUATIONS_SQL + ") OR SUBSTR("
        + expr + ",LENGTH(?) + 1,3) IN ("
        + _COMPANY_PARENTHETICAL_CONTINUATIONS_SQL + "))"
    )


def _company_name_relation_sql(expr, keyword):
    """Return exact/organization-boundary matching for one trusted name expression."""
    raw_term = str(keyword or "").strip().casefold()
    term = unicodedata.normalize("NFKC", raw_term)
    exact_terms = list(dict.fromkeys((term, raw_term)))
    exact_sql = "(" + " OR ".join(expr + "=?" for _ in exact_terms) + ")"
    exact_values = exact_terms
    prefix_sql = (
        "(" + expr + " LIKE ? AND " + _company_organization_boundary_sql(expr) + ")"
    )
    prefix_values = [term + "%", term, term]
    relation_parts = [exact_sql, prefix_sql]
    relation_values = exact_values + prefix_values
    # A suffix query may match the same corporate suffix after an intervening
    # organization modifier. The boundary still excludes arbitrary substrings.
    for suffix in _COMPANY_SEARCH_SUFFIXES:
        if term.endswith(suffix) and len(term) > len(suffix):
            brand = term[:-len(suffix)]
            relation_parts.append(
                "(" + expr + " LIKE ? AND " + _company_organization_boundary_sql(expr)
                + " AND " + expr + " LIKE ?)"
            )
            relation_values += [brand + "%", brand, brand, "%" + suffix + "%"]
            break
    return "(" + " OR ".join(relation_parts) + ")", relation_values, exact_sql, exact_values


def _company_name_search_sql(keyword, alias="e", strong=False):
    """Build tiered public-name search SQL and a stable relevance order.

    Strong search is limited to exact trusted names and reusable Chinese
    organization-boundary relations. Ordinary substring/industry matching is
    retained only as a fallback when the strong result set is empty.
    """
    term = unicodedata.normalize("NFKC", str(keyword or "")).strip().casefold()
    contains = "%" + term + "%"
    canonical = "LOWER(TRIM(COALESCE({}.canonical_name,'')))".format(alias)
    canonical_relation, canonical_values, canonical_exact, canonical_exact_values = (
        _company_name_relation_sql(canonical, term))
    predicates = [canonical_relation if strong else canonical + " LIKE ?"]
    values = list(canonical_values if strong else [contains])
    source_relations = []
    source_exacts = []
    source_contains = []
    source_relation_values = []
    source_exact_values = []
    source_contains_values = []
    for table, id_column, name_column, extra in _company_search_sources(alias):
        expr = "LOWER(TRIM(COALESCE(src.{},'')))".format(name_column)
        trusted = _trusted_company_source_sql(name_column)
        relation, relation_values, exact, exact_values = _company_name_relation_sql(expr, term)
        prefix = ("EXISTS (SELECT 1 FROM " + table + " src WHERE src." + id_column
                  + "=" + alias + ".employer_id AND " + extra + " AND " + trusted + " AND ")
        source_relations.append(prefix + relation + ")")
        source_exacts.append(prefix + exact + ")")
        source_contains.append(prefix + expr + " LIKE ?)")
        source_relation_values += relation_values
        source_exact_values += exact_values
        source_contains_values.append(contains)
    if strong:
        predicates += source_relations
        values += source_relation_values
    else:
        predicates.append("LOWER(TRIM(COALESCE({}.industry,''))) LIKE ?".format(alias))
        values.append(contains)
        predicates += source_contains
        values += source_contains_values
    rank_parts = ["WHEN " + canonical_exact + " THEN 0"]
    rank_values = list(canonical_exact_values)
    rank_parts.append("WHEN (" + " OR ".join(source_exacts) + ") THEN 1")
    rank_values += source_exact_values
    rank_parts.append("WHEN " + canonical_relation + " THEN 2")
    rank_values += canonical_values
    rank_parts.append("WHEN (" + " OR ".join(source_relations) + ") THEN 3")
    rank_values += source_relation_values
    if not strong:
        rank_parts.append("WHEN " + canonical + " LIKE ? THEN 4")
        rank_values.append(contains)
        rank_parts.append("WHEN (" + " OR ".join(source_contains) + ") THEN 5")
        rank_values += source_contains_values
    return (
        "(" + " OR ".join(predicates) + ")",
        values,
        "CASE " + " ".join(rank_parts) + " ELSE 6 END",
        rank_values,
    )


def _company_location_ready_predicate(alias="e"):
    prefix = str(alias).strip() + "."
    return (
        "(" + prefix + "public_quality_status='PUBLIC_READY' OR ("
        "TRIM(COALESCE(" + prefix + "company_location,''))<>''"
        " AND " + prefix + "company_location_type IN ('HEADQUARTERS','REGISTERED_OFFICE')"
        " AND TRIM(COALESCE(" + prefix + "company_location_source,''))<>''))"
    )


def _company_recruitment_region_ready_predicate(alias="e"):
    prefix = str(alias).strip() + "."
    return "TRIM(COALESCE(" + prefix + "recruitment_regions,'')) NOT IN ('','[]','null')"


def _pending_polluted_company_directory_predicate(alias="e"):
    """Keep source-level identity pollution out of the ordinary company catalog.

    These entities represent a reused raw source value, not one real employer.
    Their associated jobs remain public with field-specific safe copy while the
    source-level remediation moves each record to its verified employer.  The
    predicate deliberately relies on preserved governance provenance rather
    than name patterns, so a legitimate Pending company is not hidden.
    """
    prefix = str(alias).strip() + "."
    status = "COALESCE(NULLIF(TRIM(COALESCE(" + prefix + \
        "enterprise_nature_status,'')),''),'PENDING_REVIEW')"
    conflict = "LOWER(COALESCE(" + prefix + "enterprise_nature_conflict_reason,''))"
    return ("NOT (" + status
            + " IN ('PENDING_REVIEW','BLOCKED_CONFLICT','INVALID_SOURCE_ONLY')"
            + " AND " + conflict
            + " LIKE '%invalid_or_polluted_primary_source_value%')")


def _public_company_predicates(alias="e", include_non_public=False, jobs_alias="jobs"):
    """Return the one Beta public company scope used by every catalog surface.

    ``PUBLIC_READY`` remains a strict quality-ledger status.  It is one valid
    route into the Beta scope, not the only route: companies with a qualified
    identity, current real jobs and non-empty recruitment regions may publish
    without a verified company location.  Job locations are never used as a
    company-location predicate.
    """
    predicates = _company_identity_predicates(alias, include_non_public)
    if include_non_public:
        return predicates
    # A polluted source value can aggregate unrelated employers into one card.
    # Keep it out of every ordinary company-directory surface until the
    # source-record remediation has rebound the associated jobs precisely.
    predicates.append(_pending_polluted_company_directory_predicate(alias))
    location_ready = _company_location_ready_predicate(alias)
    recruitment_ready = _company_recruitment_region_ready_predicate(alias)
    legacy_gate = ("(" + location_ready + " OR (COALESCE("
                   + str(jobs_alias).strip() + ".public_job_count,0)>0 AND "
                   + recruitment_ready + "))")
    tier_gate = (
        "(" + str(alias).strip() + ".public_tier_rule_version='"
        + company_public_quality.TIER_RULE_VERSION + "' AND "
        + str(alias).strip() + ".public_tier IN ('A','B','C'))")
    predicates.append("(" + tier_gate + " OR ("
                      + str(alias).strip() + ".public_tier_rule_version<>'"
                      + company_public_quality.TIER_RULE_VERSION + "' AND "
                      + legacy_gate + "))")
    return predicates


def _company_summary_from_catalog_facts(item, count_unit="个公开招聘岗位"):
    pending_name = str(item.get("company_name_status") or "").upper() == "NAME_PENDING"
    company = "" if pending_name else str(item.get("company") or item.get("canonical_name") or "").strip()
    public_jobs_value = item.get("public_job_count")
    if public_jobs_value is None:
        public_jobs_value = item.get("visible_job_count")
    if public_jobs_value is None:
        public_jobs_value = item.get("job_count")
    public_jobs = int(public_jobs_value or 0)
    regions = public_contracts.normalize_regions(
        item.get("recruitment_regions") or item.get("locations") or [])[:4]
    location = str(item.get("company_location") or "").strip()
    location_type = str(item.get("company_location_type") or item.get("location_type") or "")
    if public_jobs:
        text = f"目前有 {public_jobs} {count_unit}"
        if regions:
            text += "，招聘地区覆盖" + "、".join(regions)
        text += "。"
    elif location:
        label = "注册地" if location_type == "REGISTERED_OFFICE" else "公司所在地"
        text = f"公开资料显示{label}为{location}，当前暂无公开在招岗位。"
    else:
        text = f"{company}当前暂无公开在招岗位。" if company else "公司主体名称待核验，当前暂无公开在招岗位。"
    evidence = {
        "publicJobCount": public_jobs,
        "recruitmentRegions": regions,
        "companyLocation": location,
        "companyLocationType": location_type,
    }
    return text, json.dumps(evidence, ensure_ascii=False, separators=(",", ":"))


def refresh_company_public_summaries(limit=0):
    """Cache deterministic summaries from public catalog facts; never overwrite sourced copy."""
    c = conn()
    public_where = " AND ".join(_public_company_predicates("e", jobs_alias="jobs"))
    sql = _employer_catalog_cte(hybrid=False) + """ SELECT
        e.employer_id AS company_key,e.canonical_name AS company,
        COALESCE(jobs.public_job_count,0) AS public_job_count,
        jobs.locations,jobs.last_updated,e.company_location,e.company_location_type,
        e.company_location_verified_at,e.recruitment_regions
        FROM employer_entities e
        LEFT JOIN company_job_aggregates jobs ON jobs.employer_id=e.employer_id
        WHERE """ + public_where + " ORDER BY e.employer_id"
    params = []
    if limit and int(limit) > 0:
        sql += " LIMIT ?"
        params.append(min(int(limit), 10000))
    rows = c.execute(sql, params).fetchall()
    ts = now_iso()
    changed = 0
    for row in rows:
        item = dict(row)
        stored_regions = public_contracts.normalize_regions(item.get("recruitment_regions"))
        job_regions = public_contracts.normalize_regions(
            [value.strip() for value in str(item.get("locations") or "").split(",")
             if value.strip()])
        item["recruitment_regions"] = _public_recruitment_regions(
            stored_regions, job_regions)
        summary, evidence = _company_summary_from_catalog_facts(item)
        last_verified = (item.get("company_location_verified_at")
                         or item.get("last_updated") or ts)
        result = c.execute("""INSERT INTO company_public_summaries(
            company_key,summary_text,summary_source,source_url,source_record,
            generated_at,confidence,generated_by_ai,verification_status,last_verified_at)
            VALUES(?,?,'verified_catalog_facts',NULL,?,?,?,?, 'SOURCE_BACKED',?)
            ON CONFLICT(company_key) DO UPDATE SET
              summary_text=excluded.summary_text,source_record=excluded.source_record,
              generated_at=excluded.generated_at,confidence=excluded.confidence,
              generated_by_ai=excluded.generated_by_ai,
              verification_status=excluded.verification_status,
              last_verified_at=excluded.last_verified_at
            WHERE company_public_summaries.summary_source='verified_catalog_facts'
              AND company_public_summaries.source_record<>excluded.source_record""",
            (item["company_key"], summary, evidence, ts, 0.9, False, last_verified))
        changed += max(0, int(result.rowcount or 0))
    c.commit(); c.close()
    return {"processed": len(rows), "changed": changed,
            "source": "verified_catalog_facts", "generatedByAi": False}


def _list_companies_uncached(uid, keyword="", industry="", company_nature="", watched_only=False,
                             page=1, page_size=24, sort="quality", status="all", hybrid=False,
                             include_non_public=False, company_location="", recruitment_region="",
                             company_name_status="", enterprise_nature=""):
    """List every active canonical employer, including zero-job entities."""
    page = max(1, int(page)); page_size = max(1, min(int(page_size), 50))
    requested_name_status = str(company_name_status or "").strip().upper()
    if not requested_name_status and str(status or "").strip().lower() in ("name_pending", "entity_review"):
        requested_name_status = "NAME_PENDING" if str(status).strip().lower() == "name_pending" else "ENTITY_REVIEW"
        status = "all"
    if requested_name_status not in ("", "VERIFIED", "NAME_PENDING", "ENTITY_REVIEW"):
        requested_name_status = ""
    c = conn()
    facts_available = _governance_facts_available(c)
    def fact_value(field, status=None):
        if not facts_available:
            return "NULL"
        if status not in (None, "CONFIRMED"):
            raise ValueError("unsupported company governance fact status")
        return {
            "industry": "governance.confirmed_industry",
            "enterprise_nature": "governance.confirmed_enterprise_nature",
            "hq_location": "governance.confirmed_hq_location",
        }[field]
    def fact_status(field):
        if not facts_available:
            return "NULL"
        return {
            "industry": "governance.industry_status",
            "enterprise_nature": "governance.enterprise_nature_status",
            "hq_location": "governance.hq_location_status",
        }[field]
    # Placeholder copy is a structured state, never a free-text company search.
    if keyword and str(keyword).strip().casefold() in {
        "企业未公开", "公司名称待确认", "主体待确认", "未公开", "待确认",
    }:
        return [], 0, page, page_size
    if requested_name_status == "NAME_PENDING":
        where = _company_identity_predicates("e", include_non_public=True)
        where.append(_company_name_pending_sql("e"))
        if not include_non_public:
            where.append(_pending_polluted_company_directory_predicate("e"))
    elif requested_name_status == "ENTITY_REVIEW":
        where = _company_identity_predicates("e", include_non_public=True)
        where.append(_company_entity_review_sql("e"))
        if not include_non_public:
            where.append(_pending_polluted_company_directory_predicate("e"))
    elif requested_name_status == "VERIFIED":
        where = _public_company_predicates("e", include_non_public, jobs_alias="jobs")
        where.append("NOT " + _company_name_pending_sql("e"))
    else:
        where = _public_company_predicates("e", include_non_public, jobs_alias="jobs")
    params = [uid]
    if facts_available:
        effective_industry = ("CASE WHEN " + fact_status("industry") + "='CONFIRMED' THEN "
                              "COALESCE(NULLIF(" + fact_value("industry", "CONFIRMED") + ",''),'" +
                              governance_facts.INDUSTRY_PENDING_LABEL + "') ELSE '" +
                              governance_facts.INDUSTRY_PENDING_LABEL + "' END")
    else:
        effective_industry = "COALESCE(NULLIF(e.industry,''),'')"
    effective_hq_location = "COALESCE(NULLIF(" + fact_value("hq_location", "CONFIRMED") + ",''),NULLIF(e.company_location,''),'')"
    effective_nature_status = (
        "CASE WHEN " + fact_status("enterprise_nature") + "='CONFIRMED' "
        "THEN 'MANUAL_CONFIRMED' ELSE COALESCE(NULLIF(" +
        fact_status("enterprise_nature") + ",''),e.enterprise_nature_status) END"
    )
    effective_nature = ("CASE WHEN " + effective_nature_status + " IN ("
                        + ",".join("'" + value + "'" for value in company_org.EXPLICIT_STATUSES)
                        + ") THEN COALESCE(NULLIF(" + fact_value("enterprise_nature", "CONFIRMED")
                        + ",''),e.enterprise_nature) ELSE NULL END")
    search_keyword = str(keyword or "").strip()
    requested_industries = [value.strip() for value in re.split(
        r"[,，;；|｜]+", str(industry or "")) if value.strip()]
    if requested_industries:
        clauses = []
        explicit_industries = [value for value in requested_industries
                               if value != governance_facts.INDUSTRY_PENDING_LABEL]
        if explicit_industries:
            if facts_available:
                clauses.append("(" + fact_status("industry") + "='CONFIRMED' AND "
                               + fact_value("industry", "CONFIRMED") + " IN ("
                               + ",".join("?" for _ in explicit_industries) + "))")
            else:
                clauses.append("COALESCE(e.industry,'') IN (" +
                               ",".join("?" for _ in explicit_industries) + ")")
            params.extend(explicit_industries)
        if governance_facts.INDUSTRY_PENDING_LABEL in requested_industries:
            if facts_available:
                clauses.append("COALESCE(" + fact_status("industry") + ",'PENDING_REVIEW')<>'CONFIRMED'")
            else:
                clauses.append("TRIM(COALESCE(e.industry,''))=''")
        if clauses:
            where.append("(" + " OR ".join(clauses) + ")")
    requested_natures = company_org.split_enterprise_natures(enterprise_nature)
    if requested_natures:
        clauses = []
        explicit_values = [value for value in requested_natures
                           if value != company_org.PENDING_LABEL]
        if explicit_values:
            clauses.append("(" + effective_nature_status + " IN ("
                           + ",".join("?" for _ in company_org.EXPLICIT_STATUSES)
                           + ") AND " + effective_nature + " IN ("
                           + ",".join("?" for _ in explicit_values) + "))")
            params += list(company_org.EXPLICIT_STATUSES) + explicit_values
        if company_org.PENDING_LABEL in requested_natures:
            clauses.append(effective_nature_status + " IN ("
                           + ",".join("?" for _ in company_org.PENDING_STATUSES) + ")")
            params += list(company_org.PENDING_STATUSES)
        where.append("(" + " OR ".join(clauses) + ")")
    if company_location:
        values = [value.strip() for value in re.split(
            r"[,，、;；|｜]+", str(company_location)) if value.strip()][:20]
        if values:
            where.append("(" + " OR ".join(effective_hq_location + " LIKE ?" for _ in values) + ")")
            params += ["%" + value + "%" for value in values]
    requested_recruitment_terms = location_terms.expand_location_filter(
        recruitment_region) if recruitment_region else ()
    if recruitment_region:
        if requested_recruitment_terms:
            where.append("EXISTS (SELECT 1 FROM company_location_matches location_filter "
                         "WHERE location_filter.employer_id=e.employer_id)")
    if watched_only or status == "watched":
        where.append("w.user_id IS NOT NULL")
    elif status == "active":
        where.append("COALESCE(jobs.active_job_count,0)>0")
    elif status == "inactive":
        where.append("COALESCE(jobs.active_job_count,0)=0")
    where_sql = " WHERE " + " AND ".join(where)
    from_sql = """ FROM employer_entities e
        LEFT JOIN company_job_aggregates jobs ON jobs.employer_id=e.employer_id
        """ + ("LEFT JOIN company_governance_projection governance "
               "ON governance.employer_id=e.employer_id\n        " if facts_available else "") + """
        LEFT JOIN company_watches w ON w.user_id=? AND w.company_key=e.employer_id
        LEFT JOIN company_public_summaries s ON s.company_key=e.employer_id
        LEFT JOIN company_brand_priorities bp ON bp.company_key=e.employer_id"""
    # Unknown free text and SQLite fixtures retain the compatibility fallback;
    # formal PostgreSQL filters use the indexed derived relation.
    recruitment_region_indexed = bool(
        requested_recruitment_terms
        and location_terms.all_terms_are_indexed(requested_recruitment_terms)
        and _location_terms_index_available(c))
    cte = _employer_catalog_cte(
        hybrid=hybrid,
        location_terms=requested_recruitment_terms,
        location_indexed=recruitment_region_indexed)
    if facts_available:
        cte += _company_governance_projection_cte()
    last_verified_sql = (
        "COALESCE(CAST(s.last_verified_at AS TEXT),"
        "CAST(e.company_location_verified_at AS TEXT),"
        "CAST(e.public_tier_updated_at AS TEXT),"
        "CAST(e.public_quality_updated_at AS TEXT),"
        "CAST(e.updated_at AS TEXT),'')"
    )
    # Active recruitment outranks brand recognition.  The active count is
    # derived only from current public opportunities with an explicit opening
    # status; UNKNOWN records remain visible but never promote a company.
    quality_order = (
        "CASE WHEN COALESCE(jobs.active_job_count,0)>0 THEN 1 ELSE 0 END DESC,"
        "COALESCE(bp.priority,0) DESC,"
        "COALESCE(e.profile_completeness_score,0) DESC,"
        "COALESCE(jobs.public_job_count,0) DESC,"
        "COALESCE(e.source_reliability_score,0) DESC,"
        + last_verified_sql + " DESC,"
        "company,company_key"
    )
    order_sql = {
        "quality": quality_order,
        "updated": "last_updated DESC,public_job_count DESC,company,company_key",
        "name": "company,company_key",
        "watched": "is_watched DESC," + quality_order,
        "jobs": "public_job_count DESC,last_updated DESC,company,company_key",
    }.get(sort, quality_order)
    select_sql = (
        cte + """ SELECT e.employer_id AS company_key,
        e.canonical_name AS company,e.employer_id AS canonical_employer_id,
        e.canonical_name AS canonical_employer_name,e.entity_type,
        """ + effective_industry + """ AS industry,
        """ + effective_nature + """ AS enterprise_nature,
        """ + effective_nature + """ AS company_nature,
        """ + effective_nature_status + """ AS enterprise_nature_status,
        COALESCE(""" + fact_status("industry") + """,'PENDING_REVIEW') AS industry_status,
        """ + fact_status("enterprise_nature") + """ AS governance_enterprise_nature_status,
        """ + fact_status("hq_location") + """ AS hq_location_status,
        COALESCE(jobs.public_job_count,0) AS public_job_count,
        COALESCE(jobs.public_job_count,0) AS job_count,
        COALESCE(jobs.active_job_count,0) AS active_job_count,
        COALESCE(jobs.visible_job_count,0) AS visible_job_count,
        COALESCE(jobs.historical_job_count,0) AS historical_job_count,
        COALESCE(jobs.urgent_count,0) AS urgent_count,
        jobs.locations,jobs.last_updated,w.updated_at AS watch_updated_at,
        e.public_quality_status,e.public_quality_reasons,e.public_quality_evidence,
        """ + effective_hq_location + """ AS company_location,e.company_location_type,e.company_location_source,
        e.company_location_verified_at,e.recruitment_regions,
        CASE WHEN COALESCE(jobs.active_job_count,0)>0 THEN 1 ELSE 0 END
          AS has_verified_active_openings,
        COALESCE(bp.priority,0) AS brand_priority,
        bp.rationale AS brand_priority_rationale,bp.source AS brand_priority_source,
        COALESCE(e.profile_completeness_score,0) AS company_quality_score,
        COALESCE(jobs.active_job_count,0) AS active_opening_count,
        COALESCE(e.source_reliability_score,0) AS official_source_reliability,
        """ + _company_name_status_sql("e") + """ AS company_name_status,
        """ + last_verified_sql + """ AS last_verified_at,
        s.summary_text,s.summary_source,s.source_url AS summary_source_url,
        s.source_record AS summary_source_record,s.generated_at AS summary_generated_at,
        s.confidence AS summary_confidence,s.generated_by_ai AS summary_generated_by_ai,
        COUNT(*) OVER() AS __catalog_total,
        CASE WHEN w.user_id IS NOT NULL THEN 1 ELSE 0 END AS is_watched
        """ + from_sql
    )

    def fetch_rows(search_spec=None):
        effective_where = where_sql
        effective_params = list(params)
        effective_order = order_sql
        order_params = []
        if search_spec:
            search_sql, search_params, relevance_sql, relevance_params = search_spec
            effective_where += " AND " + search_sql
            effective_params += search_params
            effective_order = relevance_sql + "," + order_sql
            order_params = relevance_params
        result = c.execute(
            select_sql + effective_where + " ORDER BY " + effective_order
            + " LIMIT ? OFFSET ?",
            effective_params + order_params + [page_size, (page - 1) * page_size],
        ).fetchall()
        if result:
            result_total = int(result[0]["__catalog_total"] or 0)
        else:
            result_total = int(c.execute(
                cte + " SELECT COUNT(*)" + from_sql + effective_where,
                effective_params,
            ).fetchone()[0] or 0)
        return result, result_total

    if search_keyword:
        rows, total = fetch_rows(_company_name_search_sql(
            search_keyword, alias="e", strong=True))
        if total == 0:
            rows, total = fetch_rows(_company_name_search_sql(
                search_keyword, alias="e", strong=False))
    else:
        rows, total = fetch_rows()
    c.close()
    reputation_map = verified_company_reputations()
    items = []
    for row in rows:
        item = dict(row)
        item.pop("__catalog_total", None)
        stored_regions = public_contracts.normalize_regions(item.pop("recruitment_regions", ""))
        locations = []
        for chunk in str(item.pop("locations") or "").split(","):
            for value in re.split(r"[/、;；|｜]+", chunk):
                value = value.strip()
                if value and value not in locations:
                    locations.append(value)
        item["recruitment_regions"] = _public_recruitment_regions(
            stored_regions, locations, limit=8)
        item["job_locations"] = list(item["recruitment_regions"])
        # Compatibility alias for existing clients. New public UI must use the
        # explicitly named recruitment_regions field.
        item["locations"] = list(item["recruitment_regions"])
        _public_company_location_fields(item)
        try:
            item["public_quality_reasons"] = json.loads(
                item.get("public_quality_reasons") or "[]")
        except (TypeError, ValueError):
            item["public_quality_reasons"] = []
        item["is_watched"] = bool(item["is_watched"])
        item["enterprise_nature_display"] = company_org.display_enterprise_nature(
            item.get("enterprise_nature"), item.get("enterprise_nature_status"))
        if (not str(item.get("summary_text") or "").strip()
                or item.get("summary_source") == "verified_catalog_facts"):
            item["summary_text"], item["summary_source_record"] = _company_summary_from_catalog_facts(item)
            item["summary_source"] = "verified_catalog_facts"
            item["summary_generated_at"] = item.get("last_updated") or now_iso()
            item["summary_confidence"] = 0.9
            item["summary_generated_by_ai"] = False
        else:
            item["summary_generated_by_ai"] = bool(item.get("summary_generated_by_ai"))
        item["has_verified_active_openings"] = bool(
            item.get("has_verified_active_openings"))
        item["final_sort_reason"] = (
            "verified active Hybrid public openings first; "
            f"brand_priority={int(item.get('brand_priority') or 0)}; "
            f"company_quality_score={float(item.get('company_quality_score') or 0):g}; "
            f"active_opening_count={int(item.get('active_opening_count') or 0)}; "
            f"official_source_reliability={float(item.get('official_source_reliability') or 0):g}; "
            f"last_verified_at={item.get('last_verified_at') or 'unknown'}"
        )
        item["reputation"] = reputation_map.get(item["company_key"])
        items.append(item)
    return items, total, page, page_size


def _company_list_cache_key(uid, keyword="", industry="", company_nature="",
                            watched_only=False, page=1, page_size=24,
                            sort="quality", status="all", hybrid=False,
                            include_non_public=False, company_location="",
                            recruitment_region="", company_name_status="",
                            enterprise_nature="", generation=""):
    """Build a generation-bound key for the public company read result.

    This is deliberately process-local and short lived. It is a request
    coalescer for repeated navigation, not a persisted public snapshot.
    """
    return (
        str(generation), str(uid), str(keyword or ""), str(industry or ""),
        str(company_nature or ""), bool(watched_only), int(page or 1),
        int(page_size or 24), str(sort or "quality"), str(status or "all"),
        bool(hybrid), bool(include_non_public), str(company_location or ""),
        str(recruitment_region or ""), str(company_name_status or ""),
        str(enterprise_nature or ""),
    )


def _is_unfiltered_company_list_request(keyword="", industry="", company_nature="",
                                        watched_only=False, status="all",
                                        include_non_public=False, company_location="",
                                        recruitment_region="", company_name_status="",
                                        enterprise_nature=""):
    return not any((str(keyword or "").strip(), str(industry or "").strip(),
                    str(company_nature or "").strip(), bool(watched_only),
                    str(status or "all").strip().lower() != "all",
                    bool(include_non_public), str(company_location or "").strip(),
                    str(recruitment_region or "").strip(),
                    str(company_name_status or "").strip(),
                    str(enterprise_nature or "").strip()))


def get_cached_public_company_total(hybrid=False):
    """Return a current-generation company total already computed by a list read."""
    generation = get_catalog_data_generation()
    key = (str(generation), bool(hybrid))
    now = time.monotonic()
    with _COMPANY_LIST_CACHE_LOCK:
        cached = _PUBLIC_COMPANY_TOTAL_CACHE.get(key)
        if (cached and now - cached["created_monotonic"]
                <= _COMPANY_LIST_CACHE_TTL_SECONDS):
            return int(cached["value"])
    return None


def _clear_company_list_cache(uid=None):
    with _COMPANY_LIST_CACHE_LOCK:
        if uid is None:
            _COMPANY_LIST_CACHE.clear()
            _PUBLIC_COMPANY_TOTAL_CACHE.clear()
            return
        for key in list(_COMPANY_LIST_CACHE):
            if len(key) > 1 and key[1] == str(uid):
                _COMPANY_LIST_CACHE.pop(key, None)


def list_companies(uid, keyword="", industry="", company_nature="", watched_only=False,
                   page=1, page_size=24, sort="quality", status="all", hybrid=False,
                   include_non_public=False, company_location="", recruitment_region="",
                   company_name_status="", enterprise_nature=""):
    """Read the public company catalog with bounded request coalescing.

    The underlying result is still computed from the Hybrid public projection.
    A catalog generation change invalidates the key, while an in-flight event
    prevents repeated route loads from running the same expensive CTE in
    parallel and exhausting the PostgreSQL statement timeout.
    """
    generation = get_catalog_data_generation()
    key = _company_list_cache_key(
        uid, keyword, industry, company_nature, watched_only, page, page_size,
        sort, status, hybrid, include_non_public, company_location,
        recruitment_region, company_name_status, enterprise_nature, generation)
    while True:
        wait_event = None
        now = time.monotonic()
        with _COMPANY_LIST_CACHE_LOCK:
            cached = _COMPANY_LIST_CACHE.get(key)
            if (cached and now - cached["created_monotonic"]
                    <= _COMPANY_LIST_CACHE_TTL_SECONDS):
                return copy.deepcopy(cached["value"])
            wait_event = _COMPANY_LIST_INFLIGHT.get(key)
            if wait_event is None:
                wait_event = threading.Event()
                _COMPANY_LIST_INFLIGHT[key] = wait_event
                break
        # A duplicate navigation waits for the owner to finish once, then
        # reads the same generation-bound result instead of starting another
        # full Hybrid CTE. If the owner failed, the next pass retries normally.
        if wait_event.wait(timeout=20):
            continue
        break
    try:
        value = _list_companies_uncached(
            uid, keyword=keyword, industry=industry, company_nature=company_nature,
            watched_only=watched_only, page=page, page_size=page_size, sort=sort,
            status=status, hybrid=hybrid, include_non_public=include_non_public,
            company_location=company_location, recruitment_region=recruitment_region,
            company_name_status=company_name_status, enterprise_nature=enterprise_nature)
        with _COMPANY_LIST_CACHE_LOCK:
            _COMPANY_LIST_CACHE[key] = {
                "created_monotonic": time.monotonic(),
                "value": copy.deepcopy(value),
            }
            if _is_unfiltered_company_list_request(
                    keyword, industry, company_nature, watched_only, status,
                    include_non_public, company_location, recruitment_region,
                    company_name_status, enterprise_nature):
                _PUBLIC_COMPANY_TOTAL_CACHE[(str(generation), bool(hybrid))] = {
                    "created_monotonic": time.monotonic(),
                    "value": int(value[1]),
                }
        return copy.deepcopy(value)
    finally:
        with _COMPANY_LIST_CACHE_LOCK:
            event = _COMPANY_LIST_INFLIGHT.pop(key, None)
            if event:
                event.set()


def get_company_catalog_stats(hybrid=False):
    c = conn()
    catalog_cte = _employer_catalog_cte(hybrid=hybrid)
    public_where = " AND ".join(_public_company_predicates("e", jobs_alias="jobs"))
    row = c.execute(catalog_cte + """ SELECT
        COUNT(*) AS total_employers,
        SUM(CASE WHEN COALESCE(jobs.public_job_count,0)>0 THEN 1 ELSE 0 END) AS with_visible_jobs,
        SUM(CASE WHEN COALESCE(jobs.active_job_count,0)>0 THEN 1 ELSE 0 END) AS with_active_jobs,
        SUM(CASE WHEN COALESCE(jobs.active_job_count,0)=0 THEN 1 ELSE 0 END) AS without_active_jobs,
        SUM(CASE WHEN COALESCE(jobs.public_job_count,0)=0 THEN 1 ELSE 0 END) AS without_any_jobs
        FROM employer_entities e
        LEFT JOIN company_job_aggregates jobs ON jobs.employer_id=e.employer_id
        WHERE """ + public_where).fetchone()
    identity_where = " AND ".join(_company_identity_predicates("e"))
    location_ready = _company_location_ready_predicate("e")
    recruitment_ready = _company_recruitment_region_ready_predicate("e")
    metrics = c.execute(catalog_cte + """ SELECT
        SUM(CASE WHEN """ + identity_where + """ THEN 1 ELSE 0 END) AS identity_ready_total,
        SUM(CASE WHEN """ + identity_where + " AND " + location_ready
        + """ THEN 1 ELSE 0 END) AS company_location_ready_total,
        SUM(CASE WHEN """ + identity_where + " AND NOT " + location_ready
        + """ AND COALESCE(jobs.public_job_count,0)>0 AND """ + recruitment_ready
        + """ THEN 1 ELSE 0 END) AS recruitment_region_ready_total,
        SUM(CASE WHEN """ + identity_where + " AND " + location_ready
        + """ AND COALESCE(jobs.public_job_count,0)=0 THEN 1 ELSE 0 END) AS zero_job_location_ready_total,
        SUM(CASE WHEN """ + identity_where + " AND NOT " + location_ready
        + """ THEN 1 ELSE 0 END) AS location_pending_total
        FROM employer_entities e
        LEFT JOIN company_job_aggregates jobs ON jobs.employer_id=e.employer_id""").fetchone()
    canonical_total = c.execute("""SELECT COUNT(*) FROM employer_entities e
        WHERE e.employer_status='ACTIVE' AND e.mapping_status='MAPPED'""").fetchone()[0]
    strict_governance_ready_total = c.execute("""SELECT COUNT(*) FROM employer_entities e
        WHERE e.employer_status='ACTIVE' AND e.mapping_status='MAPPED'
          AND e.public_quality_status='PUBLIC_READY'
          AND e.public_quality_rule_version=?""",
        (company_public_quality.RULE_VERSION,)).fetchone()[0]
    result = {key: int(value or 0) for key, value in dict(row).items()}
    metric_values = {key: int(value or 0) for key, value in dict(metrics).items()}
    beta_public_total = int(dict(row).get("total_employers") or 0)
    tier_metrics = c.execute("""SELECT
        SUM(CASE WHEN public_tier_rule_version=? AND public_tier='A' THEN 1 ELSE 0 END) tier_a_total,
        SUM(CASE WHEN public_tier_rule_version=? AND public_tier='B' THEN 1 ELSE 0 END) tier_b_total,
        SUM(CASE WHEN public_tier_rule_version=? AND public_tier='C' THEN 1 ELSE 0 END) tier_c_total,
        SUM(CASE WHEN public_tier_rule_version=? AND public_tier='Q' THEN 1 ELSE 0 END) tier_q_total
        FROM employer_entities""", (company_public_quality.TIER_RULE_VERSION,) * 4).fetchone()
    tier_values = {key: int(value or 0) for key, value in dict(tier_metrics).items()}
    c.close()
    result.update({
        "canonical_total": int(canonical_total or 0),
        **metric_values,
        "beta_public_total": beta_public_total,
        "public_company_total": beta_public_total,
        "high_quality_company_total": (
            tier_values["tier_a_total"] + tier_values["tier_b_total"]
            if sum(tier_values.values()) else beta_public_total),
        **tier_values,
        # The directory scope and strict evidence ledger are deliberately
        # separate dimensions. Keep the old key as a compatibility alias for
        # the strict ledger so callers cannot mistake it for visibility.
        "public_display_ready_total": beta_public_total,
        "strict_governance_ready_total": int(strict_governance_ready_total or 0),
        "public_ready_total": int(strict_governance_ready_total or 0),
        "public_quality_enforced": bool(config.ENFORCE_COMPANY_PUBLIC_QUALITY),
    })
    return result


def get_company_identity_totals(public_total=None):
    """Return stable company headline totals without rebuilding job aggregates."""
    c = conn()
    row = c.execute("""SELECT
        SUM(CASE WHEN employer_status='ACTIVE' AND mapping_status='MAPPED' THEN 1 ELSE 0 END)
          AS canonical_total,
        SUM(CASE WHEN employer_status='ACTIVE' AND mapping_status='MAPPED'
                  AND public_tier_rule_version=? THEN 1 ELSE 0 END) AS assessed_total,
        SUM(CASE WHEN employer_status='ACTIVE' AND mapping_status='MAPPED'
                  AND public_tier_rule_version=? AND public_tier IN ('A','B') THEN 1 ELSE 0 END)
          AS high_quality_total
        FROM employer_entities""", (
            company_public_quality.TIER_RULE_VERSION,
            company_public_quality.TIER_RULE_VERSION,
        )).fetchone()
    c.close()
    canonical = int(row["canonical_total"] or 0)
    assessed = int(row["assessed_total"] or 0)
    public_value = int(public_total or 0)
    return {
        "canonicalCompanyTotal": canonical,
        "highQualityCompanyTotal": (
            int(row["high_quality_total"] or 0) if assessed else public_value),
    }


def get_public_company_total(hybrid=False):
    """Count the exact unfiltered company public scope used by list/detail/search."""
    c = conn()
    cte = _employer_catalog_cte(hybrid=hybrid)
    where = " AND ".join(_public_company_predicates("e", jobs_alias="jobs"))
    total = c.execute(cte + """ SELECT COUNT(*) FROM employer_entities e
        LEFT JOIN company_job_aggregates jobs ON jobs.employer_id=e.employer_id
        WHERE """ + where).fetchone()[0]
    c.close()
    return int(total or 0)


def get_public_opportunity_total(hybrid=False):
    """Count the exact unfiltered public job scope, including Hybrid deduplication."""
    c = conn()
    total = c.execute(
        _opportunity_cte(hybrid=hybrid) + " SELECT COUNT(*) FROM opportunities"
    ).fetchone()[0]
    c.close()
    return int(total or 0)


def get_cached_company_catalog_stats(hybrid=False):
    return _cached_catalog_aggregate(
        "company_catalog_stats:public-tier-v1:" + company_public_quality.TIER_RULE_VERSION,
        hybrid, get_company_catalog_stats)


def peek_cached_company_catalog_stats(hybrid=False):
    """Read a company summary for a page response without rebuilding Hybrid jobs."""
    return _cached_catalog_aggregate(
        "company_catalog_stats:public-tier-v1:" + company_public_quality.TIER_RULE_VERSION,
        hybrid, get_company_catalog_stats,
        allow_stale=True, recompute=False)


def _company_display_groups(company_key, page, page_size, hybrid=False):
    """Page company-detail cards by root job, then aggregate opening facts."""
    page = max(1, int(page or 1))
    page_size = max(1, min(int(page_size or 40), config.ABUSE_PAGE_SIZE))
    active_statuses = "'OPEN','CLOSING_SOON','DUE_TODAY','ROLLING','UNKNOWN'"
    c = conn()
    opportunity_cte = _opportunity_cte(
        hybrid=hybrid,
        governance_facts_available=_governance_facts_available(c),
    )
    grouped_cte = opportunity_cte + """,
    ranked_company_members AS (
      SELECT opp.root_job_id,opp.job_id,opp.position,opp.location,opp.batch,
             opp.jiebie_years,opp.apply_url,
             ROW_NUMBER() OVER (
               PARTITION BY opp.root_job_id
               ORDER BY COALESCE(
                 (SELECT opening.created_at FROM job_openings opening
                   WHERE opening.opening_id=opp.job_id),
                 opp.first_seen_at,''),opp.job_id
             ) AS display_rank,
             COUNT(*) OVER (PARTITION BY opp.root_job_id) AS opening_count,
             MAX(COALESCE(opp.last_change_at,opp.first_seen_at,'')) OVER (
               PARTITION BY opp.root_job_id) AS group_updated_at
        FROM opportunities opp
       WHERE opp.opening_quality<>'unpublished'
         AND TRIM(COALESCE(opp.position,''))<>''
         AND opp.canonical_employer_id=?
         AND COALESCE(opp.deadline_status,'UNKNOWN') IN (""" + active_statuses + """ )
    ), company_display_groups AS (
      SELECT root_job_id,job_id,opening_count,group_updated_at,
             COUNT(*) OVER () AS group_total
        FROM ranked_company_members
       WHERE display_rank=1
    ), paged_company_display_groups AS (
      SELECT root_job_id,job_id,opening_count,group_updated_at,group_total
        FROM company_display_groups
       ORDER BY group_updated_at DESC,root_job_id
       LIMIT ? OFFSET ?
    )"""
    member_rows = c.execute(
        grouped_cte + """ SELECT page.root_job_id,page.job_id AS primary_job_id,
                                  page.opening_count,page.group_updated_at,page.group_total,
                                  member.job_id,member.position,member.location,member.batch,
                                  member.jiebie_years,member.apply_url
                             FROM paged_company_display_groups page
                             JOIN ranked_company_members member
                               ON member.root_job_id=page.root_job_id
                            ORDER BY page.group_updated_at DESC,page.root_job_id,
                                     member.job_id""",
        (company_key, page_size, (page - 1) * page_size),
    ).fetchall()
    if member_rows:
        total = int(member_rows[0]["group_total"] or 0)
    else:
        count_cte = opportunity_cte + """,
        company_display_groups AS (
          SELECT opp.root_job_id
            FROM opportunities opp
           WHERE opp.opening_quality<>'unpublished'
             AND TRIM(COALESCE(opp.position,''))<>''
             AND opp.canonical_employer_id=?
             AND COALESCE(opp.deadline_status,'UNKNOWN') IN (""" + active_statuses + """ )
           GROUP BY opp.root_job_id
        )"""
        total = int(c.execute(
            count_cte + " SELECT COUNT(*) FROM company_display_groups",
            (company_key,),
        ).fetchone()[0] or 0)
    if not member_rows:
        c.close()
        return [], total, page, page_size

    group_rows = []
    seen_roots = set()
    for row in member_rows:
        root_id = str(row["root_job_id"])
        if root_id not in seen_roots:
            group_rows.append(row)
            seen_roots.add(root_id)
    primary_ids = [str(row["primary_job_id"]) for row in group_rows]
    root_ids = [str(row["root_job_id"]) for row in group_rows]
    member_ids = list(dict.fromkeys(
        root_ids + [str(row["job_id"]) for row in member_rows]
    ))
    placeholders = ",".join("?" for _ in member_ids)
    source_rows = c.execute(
        """SELECT job_id,source_id
             FROM job_source_records
            WHERE job_id IN (""" + placeholders + ")",
        member_ids,
    ).fetchall()
    c.close()

    primary_rows, _, _, _ = search_job_opportunities(
        {"_job_ids": primary_ids, "sort": "updated",
         "deadline_status": "OPEN,CLOSING_SOON,DUE_TODAY,ROLLING,UNKNOWN"},
        1, len(primary_ids), hybrid=hybrid, list_view=True)
    primary_by_id = {str(row["job_id"]): row for row in primary_rows}
    members_by_root = {}
    for row in member_rows:
        members_by_root.setdefault(str(row["root_job_id"]), []).append(dict(row))
    member_root_by_id = {
        str(row["job_id"]): str(row["root_job_id"])
        for row in member_rows
    }
    member_root_by_id.update({root_id: root_id for root_id in root_ids})
    source_counts = {}
    source_ids_by_root = {}
    for row in source_rows:
        root_id = member_root_by_id.get(str(row["job_id"]))
        if not root_id:
            continue
        source_ids_by_root.setdefault(root_id, set()).add(str(row["source_id"]))
    source_counts = {
        root_id: len(source_ids)
        for root_id, source_ids in source_ids_by_root.items()
    }

    def unique_text(rows, field):
        return list(dict.fromkeys(
            str(row.get(field) or "").strip() for row in rows
            if str(row.get(field) or "").strip()))

    def years_from(value):
        if isinstance(value, str):
            try:
                value = json.loads(value or "[]")
            except (TypeError, ValueError):
                value = re.findall(r"\d{2,4}", value)
        years = []
        for candidate in value if isinstance(value, (list, tuple)) else []:
            try:
                year = int(candidate)
            except (TypeError, ValueError):
                continue
            if year < 100:
                year += 2000
            if 2020 <= year <= 2035:
                years.append(year)
        return years

    items = []
    for group_row in group_rows:
        root_id = str(group_row["root_job_id"])
        primary_id = str(group_row["primary_job_id"])
        primary = dict(primary_by_id.get(primary_id) or {})
        if not primary:
            continue
        members = members_by_root.get(root_id) or [primary]
        directions = unique_text(members, "position")
        locations = _public_recruitment_regions(
            "", unique_text(members, "location"), limit=0)
        apply_urls = unique_text(members, "apply_url")
        years = sorted({
            year for member in members
            for year in years_from(member.get("jiebie_years"))
        })
        source_values = primary.get("sources") or []
        if isinstance(source_values, str):
            try:
                source_values = json.loads(source_values or "[]")
            except (TypeError, ValueError):
                source_values = []
        targets = []
        for field, label in (
                ("accepts_current_students", "在校生"),
                ("accepts_fresh_graduates", "应届毕业生"),
                ("accepts_past_graduates", "往届毕业生")):
            if primary.get(field):
                targets.append(label)
        primary.update({
            "display_group_id": root_id,
            "directions": directions,
            "direction_count": len(directions),
            "display_locations": locations,
            "location": "、".join(locations) or primary.get("location") or "",
            "recruitment_targets": targets,
            "graduation_cohorts": [f"{year} 届" for year in years],
            "jiebie_years": years or primary.get("jiebie_years") or [],
            "opening_count": len(members),
            "source_count": max(
                source_counts.get(root_id, 0),
                len(set(source_values))),
            "apply_urls": apply_urls,
            "apply_url": primary.get("apply_url") or (apply_urls[0] if apply_urls else ""),
        })
        items.append(primary)
    return items, total, page, page_size


def get_company_catalog(uid, key, page=1, page_size=40, hybrid=False,
                        include_non_public=False):
    c = conn()
    facts_available = _governance_facts_available(c)
    public_where = " AND ".join(
        _public_company_predicates("e", include_non_public, jobs_alias="jobs"))
    detail_cte = (_company_catalog_cte(hybrid=hybrid, active_only=False)
                  + (_company_governance_projection_cte()
                     if facts_available else "")) + """,
    company_job_aggregates AS (
        SELECT employer_id,
               COUNT(DISTINCT company_jobs.job_id) AS public_job_count,
               COUNT(DISTINCT company_jobs.job_id) AS visible_job_count,
               COUNT(DISTINCT CASE WHEN COALESCE(deadline_status,'UNKNOWN')
                              IN ('OPEN','CLOSING_SOON','DUE_TODAY','ROLLING')
                              THEN company_jobs.job_id END) AS active_job_count,
               COUNT(DISTINCT CASE WHEN COALESCE(deadline_status,'UNKNOWN')
                              IN ('EXPIRED','OFFICIAL_CLOSED')
                              THEN company_jobs.job_id END) AS historical_job_count,
               COUNT(DISTINCT CASE WHEN deadline_status IN ('CLOSING_SOON','DUE_TODAY')
                              THEN company_jobs.job_id END) AS urgent_count,
               """ + _company_job_locations_aggregate_sql() + """ AS locations,
               MAX(last_change_at) AS last_updated
          FROM company_jobs
          LEFT JOIN job_translations location_translation
            ON location_translation.job_id=company_jobs.job_id
         WHERE employer_id=?
         GROUP BY employer_id
    ), organization_assignment_state AS (
        SELECT organization.recruiting_organization_id,
               COUNT(DISTINCT assignment.assignment_id) AS confirmed_assignment_count,
               COUNT(DISTINCT CASE WHEN assigned_job.job_id IS NULL
                                   THEN assignment.assignment_id END)
                 AS unresolved_assignment_count
          FROM recruiting_organizations organization
          LEFT JOIN job_subject_assignments assignment
            ON assignment.recruiting_organization_id=
               organization.recruiting_organization_id
           AND assignment.assignment_status='CONFIRMED'
          LEFT JOIN company_jobs assigned_job
            ON assigned_job.employer_id=organization.canonical_employer_id
           AND (
                assigned_job.job_id=assignment.canonical_job_id
                OR assigned_job.root_job_id=assignment.root_job_id
                OR assigned_job.hybrid_canonical_job_id=assignment.canonical_job_id
                OR assigned_job.hybrid_canonical_job_id=assignment.fusion_canonical_job_id
           )
         WHERE organization.canonical_employer_id=?
         GROUP BY organization.recruiting_organization_id
    ), organization_job_aggregates AS (
        SELECT organization.recruiting_organization_id,
               organization.full_name AS recruiting_organization_name,
               organization.organization_type AS recruiting_organization_type,
               COUNT(DISTINCT company_jobs.job_id) AS current_job_count,
               COALESCE(state.confirmed_assignment_count,0) AS confirmed_assignment_count,
               COALESCE(state.unresolved_assignment_count,0) AS unresolved_assignment_count
          FROM recruiting_organizations organization
          LEFT JOIN company_jobs
            ON company_jobs.recruiting_organization_id=
               organization.recruiting_organization_id
          LEFT JOIN organization_assignment_state state
            ON state.recruiting_organization_id=
               organization.recruiting_organization_id
         WHERE organization.canonical_employer_id=?
         GROUP BY organization.recruiting_organization_id,organization.full_name,
                  organization.organization_type,state.confirmed_assignment_count,
                  state.unresolved_assignment_count
    )"""
    if facts_available:
        detail_industry = (
            "CASE WHEN governance.industry_status='CONFIRMED' THEN "
            "COALESCE(NULLIF(governance.confirmed_industry,''),'" +
            governance_facts.INDUSTRY_PENDING_LABEL + "') ELSE '" +
            governance_facts.INDUSTRY_PENDING_LABEL + "' END"
        )
        detail_industry_status = (
            "COALESCE(NULLIF(governance.industry_status,''),'PENDING_REVIEW')")
        detail_nature_status = (
            "CASE WHEN governance.enterprise_nature_status='CONFIRMED' "
            "THEN 'MANUAL_CONFIRMED' ELSE COALESCE(NULLIF("
            "governance.enterprise_nature_status,''),"
            "NULLIF(e.enterprise_nature_status,''),'PENDING_REVIEW') END"
        )
        detail_nature = (
            "CASE WHEN " + detail_nature_status + " IN (" +
            ",".join("'" + value + "'" for value in company_org.EXPLICIT_STATUSES) +
            ") THEN COALESCE(NULLIF(governance.confirmed_enterprise_nature,''),"
            "NULLIF(e.enterprise_nature,'')) ELSE NULL END"
        )
        detail_governance_nature_status = (
            "governance.enterprise_nature_status")
        detail_governance_join = (
            " LEFT JOIN company_governance_projection governance "
            "ON governance.employer_id=e.employer_id")
    else:
        detail_industry = "COALESCE(NULLIF(e.industry,''),'')"
        detail_industry_status = (
            "CASE WHEN TRIM(COALESCE(e.industry,''))<>'' "
            "THEN 'CONFIRMED' ELSE 'PENDING_REVIEW' END")
        detail_nature_status = (
            "COALESCE(NULLIF(e.enterprise_nature_status,''),'PENDING_REVIEW')")
        detail_nature = (
            "CASE WHEN e.enterprise_nature_status IN ("
            "'MANUAL_CONFIRMED','SAFE_NORMALIZED','CONDITIONAL_NORMALIZED') "
            "THEN e.enterprise_nature ELSE NULL END")
        detail_governance_nature_status = "NULL"
        detail_governance_join = ""
    detail_rows = c.execute(detail_cte + """ SELECT
        e.employer_id AS company_key,e.employer_id AS canonical_employer_id,
        e.canonical_name AS company,e.canonical_name AS canonical_employer_name,
        e.entity_type,
        """ + detail_industry + """ AS industry,
        """ + detail_industry_status + """ AS industry_status,
        """ + detail_nature + """ AS enterprise_nature,
        """ + detail_nature + """ AS company_nature,
        """ + detail_nature_status + """ AS enterprise_nature_status,
        """ + detail_governance_nature_status + """
          AS governance_enterprise_nature_status,
        COALESCE(jobs.public_job_count,0) AS public_job_count,
        COALESCE(jobs.public_job_count,0) AS job_count,
        COALESCE(jobs.active_job_count,0) AS active_job_count,
        COALESCE(jobs.visible_job_count,0) AS visible_job_count,
        COALESCE(jobs.historical_job_count,0) AS historical_job_count,
        COALESCE(jobs.urgent_count,0) AS urgent_count,
        jobs.locations,jobs.last_updated,e.public_quality_status,e.public_quality_reasons,
        e.public_quality_evidence,e.company_location,e.company_location_type,
        e.company_location_source,e.company_location_verified_at,e.recruitment_regions,
        """ + _company_name_status_sql("e") + """ AS company_name_status,
        s.summary_text,s.summary_source,s.source_url AS summary_source_url,
        s.source_record AS summary_source_record,s.generated_at AS summary_generated_at,
        s.confidence AS summary_confidence,s.generated_by_ai AS summary_generated_by_ai,
        organization.recruiting_organization_id AS detail_organization_id,
        organization.recruiting_organization_name AS detail_organization_name,
        organization.recruiting_organization_type AS detail_organization_type,
        organization.current_job_count AS detail_organization_job_count,
        organization.confirmed_assignment_count AS detail_organization_assignment_count,
        organization.unresolved_assignment_count AS detail_organization_unresolved_assignment_count
        FROM employer_entities e
        LEFT JOIN company_job_aggregates jobs ON jobs.employer_id=e.employer_id
        """ + detail_governance_join + """
        LEFT JOIN company_public_summaries s ON s.company_key=e.employer_id
        LEFT JOIN organization_job_aggregates organization ON 1=1
        WHERE e.employer_id=? AND """ + public_where,
        (key, key, key, key)).fetchall()
    row = detail_rows[0] if detail_rows else None
    def organization_job_display(detail):
        current = int(detail["detail_organization_job_count"] or 0)
        unresolved = int(detail["detail_organization_unresolved_assignment_count"] or 0)
        if unresolved and current == 0:
            return "PENDING_SPLIT", "岗位数据整理中"
        if unresolved:
            return "PARTIAL_PENDING_SPLIT", f"{current} 个岗位 · 仍在整理"
        if current:
            return "PUBLIC", f"{current} 个岗位"
        return "NO_PUBLIC_JOBS", "0 个岗位"
    organization_rows = [{
        "recruiting_organization_id": detail["detail_organization_id"],
        "recruiting_organization_name": detail["detail_organization_name"],
        "recruiting_organization_type": detail["detail_organization_type"],
        "current_job_count": int(detail["detail_organization_job_count"] or 0),
        "confirmed_assignment_count": int(detail["detail_organization_assignment_count"] or 0),
        "unresolved_assignment_count": int(detail["detail_organization_unresolved_assignment_count"] or 0),
        "current_job_count_status": organization_job_display(detail)[0],
        "current_job_count_display": organization_job_display(detail)[1],
    } for detail in detail_rows if detail["detail_organization_id"]]
    organization_rows.sort(key=lambda item: (
        -item["current_job_count"], item["recruiting_organization_name"]))
    reputation = c.execute("""SELECT worklife_score,benefits_score,overtime_risk,summary,evidence_title,
        evidence_date FROM company_reputations WHERE company_key=? AND review_status='verified'""",
        (key,)).fetchone()
    watched = c.execute("SELECT 1 FROM company_watches WHERE user_id=? AND company_key=?",
                        (uid, key)).fetchone()
    official_sources, last_verified_at = _public_company_sources(c, key)
    c.close()
    if not row:
        return None
    company = dict(row)
    for field in (
            "detail_organization_id", "detail_organization_name",
            "detail_organization_type", "detail_organization_job_count"):
        company.pop(field, None)
    for field in (
            "detail_organization_assignment_count",
            "detail_organization_unresolved_assignment_count"):
        company.pop(field, None)
    try:
        company["public_quality_reasons"] = json.loads(
            company.get("public_quality_reasons") or "[]")
    except (TypeError, ValueError):
        company["public_quality_reasons"] = []
    stored_regions = public_contracts.normalize_regions(company.pop("recruitment_regions", ""))
    recruitment_regions = [value.strip() for value in
                           str(company.pop("locations") or "").split(",") if value.strip()]
    recruitment_regions = _public_recruitment_regions(
        stored_regions, recruitment_regions, limit=12)
    company["recruitment_regions"] = recruitment_regions
    company["job_locations"] = list(recruitment_regions)
    company["locations"] = list(recruitment_regions)
    _public_company_location_fields(company)
    company["official_sources"] = official_sources
    company["last_verified_at"] = last_verified_at
    company["is_watched"] = bool(watched)
    company["enterprise_nature_display"] = company_org.display_enterprise_nature(
        company.get("enterprise_nature"), company.get("enterprise_nature_status"))
    jobs, total, page, page_size = search_job_opportunities(
        {"canonical_employer_id": key, "sort": "updated"},
        page=page, page_size=page_size,
        hybrid=hybrid, list_view=True)
    company["job_count"] = total
    company["public_job_count"] = total
    if (not str(company.get("summary_text") or "").strip()
            or company.get("summary_source") == "verified_catalog_facts"):
        company["summary_text"], company["summary_source_record"] = (
            _company_summary_from_catalog_facts(
                company, count_unit="条公开招聘信息"))
        company["summary_source"] = "verified_catalog_facts"
        company["summary_generated_at"] = company.get("last_updated") or now_iso()
        company["summary_confidence"] = 0.9
        company["summary_generated_by_ai"] = False
    else:
        company["summary_generated_by_ai"] = bool(company.get("summary_generated_by_ai"))
    company["reputation"] = dict(reputation) if reputation else None
    return {"company": company, "recruitingOrganizations": [
                public_contracts.sanitize_public_subject_option(dict(row))
                for row in organization_rows],
            "items": jobs, "page": page, "pageSize": page_size,
            "total": total, "totalPages": max(1, (total + page_size - 1) // page_size)}


def _get_company_filter_facets_uncached(hybrid=False):
    c = conn()
    facts_available = _governance_facts_available(c)
    public_where = " AND ".join(_public_company_predicates("e", jobs_alias="jobs"))
    cte = _employer_catalog_cte(hybrid=hybrid)
    base = """ FROM employer_entities e
        LEFT JOIN company_job_aggregates jobs ON jobs.employer_id=e.employer_id
        WHERE """ + public_where
    if facts_available:
        industry_status = ("(SELECT gf.status FROM governance_facts gf WHERE "
                           "gf.subject_type='company' AND gf.subject_id=e.employer_id "
                           "AND gf.field_name='industry' ORDER BY gf.version DESC LIMIT 1)")
        industry_fact = ("(SELECT COALESCE(NULLIF(gf.display_value,''),gf.normalized_value) "
                         "FROM governance_facts gf WHERE gf.subject_type='company' "
                         "AND gf.subject_id=e.employer_id AND gf.field_name='industry' "
                         "AND gf.status='CONFIRMED' ORDER BY gf.version DESC LIMIT 1)")
        nature_status = ("(SELECT gf.status FROM governance_facts gf WHERE "
                         "gf.subject_type='company' AND gf.subject_id=e.employer_id "
                         "AND gf.field_name='enterprise_nature' ORDER BY gf.version DESC LIMIT 1)")
        nature_fact = ("(SELECT COALESCE(NULLIF(gf.display_value,''),gf.normalized_value) "
                       "FROM governance_facts gf WHERE gf.subject_type='company' "
                       "AND gf.subject_id=e.employer_id AND gf.field_name='enterprise_nature' "
                       "AND gf.status='CONFIRMED' ORDER BY gf.version DESC LIMIT 1)")
    else:
        industry_status, industry_fact = "NULL", "NULL"
        nature_status, nature_fact = "NULL", "NULL"
    if facts_available:
        industry_value = ("CASE WHEN " + industry_status + "='CONFIRMED' THEN "
                          "COALESCE(NULLIF(" + industry_fact + ",''),'" +
                          governance_facts.INDUSTRY_PENDING_LABEL + "') ELSE '" +
                          governance_facts.INDUSTRY_PENDING_LABEL + "' END")
    else:
        industry_value = ("COALESCE(NULLIF(TRIM(e.industry),''),'" +
                          governance_facts.INDUSTRY_PENDING_LABEL + "')")
    # A field-level pending/conflict fact must mask the legacy value.  The
    # legacy status is only a reusable authority when no governance fact for
    # this field exists at all; otherwise facets must agree with list output
    # and keep the company in the explicit pending bucket.
    nature_value = ("CASE WHEN " + nature_status + "='CONFIRMED' THEN " + nature_fact +
                    " WHEN " + nature_status + " IS NOT NULL THEN '" +
                    company_org.PENDING_LABEL + "' WHEN e.enterprise_nature_status IN ("
                    "'MANUAL_CONFIRMED','SAFE_NORMALIZED','CONDITIONAL_NORMALIZED') "
                    "THEN e.enterprise_nature ELSE '" + company_org.PENDING_LABEL + "' END")
    rows = c.execute(cte + """ SELECT
          """ + industry_value + """ AS industry_value,
          """ + nature_value + """ AS nature_value,
          COUNT(*) AS n""" + base + " GROUP BY industry_value,nature_value").fetchall()
    industry_counts = {}
    counts = {}
    for row in rows:
        value = row["industry_value"]
        count = int(row["n"] or 0)
        industry_counts[value] = industry_counts.get(value, 0) + count
        nature = row["nature_value"]
        counts[nature] = counts.get(nature, 0) + count
    industries = [value for value in (*governance_facts.INDUSTRY_TAXONOMY,
                                      governance_facts.INDUSTRY_PENDING_LABEL)
                  if industry_counts.get(value, 0) > 0]
    company_natures = [value for value in (*company_org.ENTERPRISE_NATURES,
                                            company_org.PENDING_LABEL)
                       if counts.get(value, 0) > 0]
    c.close()
    return {"industries": industries, "companyNatures": company_natures,
            "enterpriseNatures": [
                {"value": value, "label": value, "count": counts[value]}
                for value in company_natures]}


def get_company_filter_facets(hybrid=False):
    return _cached_public_filter_facets(
        "company_filter_facets", hybrid, _get_company_filter_facets_uncached)


def list_company_public_quality(status="", reason="", page=1, page_size=50):
    """Superadmin-only quality ledger; caller enforces authorization."""
    page = max(1, int(page or 1))
    page_size = max(1, min(int(page_size or 50), 200))
    clauses, params = [], []
    if status:
        clauses.append("public_quality_status=?")
        params.append(str(status).upper())
    if reason:
        clauses.append("public_quality_reasons LIKE ?")
        params.append('%"' + str(reason).upper() + '"%')
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    c = conn()
    total = int(c.execute(
        "SELECT COUNT(*) FROM employer_entities" + where, params).fetchone()[0] or 0)
    rows = c.execute("""SELECT employer_id,canonical_name,country,province,city,
            employer_status,mapping_status,entity_type,public_quality_status,
            public_quality_reasons,public_quality_rule_version,public_quality_evidence,
            public_quality_updated_at,company_location,company_location_type,
            company_location_source,company_location_verified_at,recruitment_regions
          FROM employer_entities""" + where +
        " ORDER BY public_quality_status,canonical_name,employer_id LIMIT ? OFFSET ?",
        params + [page_size, (page - 1) * page_size]).fetchall()
    row_ids = [row["employer_id"] for row in rows]
    source_names = {}
    original_names = {}
    if row_ids:
        placeholders = ",".join("?" for _ in row_ids)
        for table, id_column, name_column in (
                ("employer_aliases", "employer_id", "alias_name"),
                ("company_source_assets", "company_id", "company_name"),
                ("company_source_registry", "company_id", "company_name"),
                ("company_source_evidence", "company_id", "company_name")):
            evidence_rows = c.execute(
                f"SELECT {id_column} employer_id,{name_column} source_name "
                f"FROM {table} WHERE {id_column} IN ({placeholders})",
                row_ids).fetchall()
            for evidence_row in evidence_rows:
                source_name = str(evidence_row["source_name"] or "").strip()
                if source_name:
                    source_names.setdefault(evidence_row["employer_id"], set()).add(source_name)
        audit_rows = c.execute(
            "SELECT employer_id,before_json FROM employer_public_quality_audit "
            f"WHERE employer_id IN ({placeholders}) ORDER BY created_at,audit_id",
            row_ids).fetchall()
        for audit_row in audit_rows:
            if audit_row["employer_id"] in original_names:
                continue
            try:
                before = json.loads(audit_row["before_json"] or "{}")
            except (TypeError, ValueError):
                before = {}
            original_name = str(before.get("canonical_name") or "").strip()
            if original_name:
                original_names[audit_row["employer_id"]] = original_name
    status_rows = c.execute("""SELECT public_quality_status,COUNT(*) n
        FROM employer_entities GROUP BY public_quality_status""").fetchall()
    canonical_total = int(c.execute("SELECT COUNT(*) FROM employer_entities").fetchone()[0] or 0)
    public_total = int(c.execute(
        _employer_catalog_cte() + """ SELECT COUNT(*)
          FROM employer_entities e
          LEFT JOIN company_job_aggregates jobs ON jobs.employer_id=e.employer_id
         WHERE """ + " AND ".join(
             _public_company_predicates("e", jobs_alias="jobs"))).fetchone()[0] or 0)
    c.close()
    scope_stats = get_company_catalog_stats()
    items = []
    for row in rows:
        item = dict(row)
        for key, fallback in (("public_quality_reasons", []), ("public_quality_evidence", {})):
            try:
                item[key] = json.loads(item.get(key) or ("[]" if isinstance(fallback, list) else "{}"))
            except (TypeError, ValueError):
                item[key] = fallback
        item["recruitment_regions"] = public_contracts.normalize_regions(
            item.get("recruitment_regions"))
        item["company_key"] = item["employer_id"]
        item["original_name"] = original_names.get(item["employer_id"], item["canonical_name"])
        item["source_names"] = sorted(source_names.get(item["employer_id"], set()))[:20]
        items.append(item)
    by_status = {row["public_quality_status"]: int(row["n"] or 0) for row in status_rows}
    return {
        "items": items, "page": page, "pageSize": page_size, "total": total,
        "totalPages": max(1, (total + page_size - 1) // page_size),
        "summary": {
            "canonical_total": canonical_total,
            "public_total": public_total,
            "identity_ready_total": scope_stats["identity_ready_total"],
            "company_location_ready_total": scope_stats["company_location_ready_total"],
            "recruitment_region_ready_total": scope_stats["recruitment_region_ready_total"],
            "zero_job_location_ready_total": scope_stats["zero_job_location_ready_total"],
            "beta_public_total": scope_stats["beta_public_total"],
            "location_pending_total": scope_stats["location_pending_total"],
            # ``public_total`` is the actual public display scope. The legacy
            # field remains the strict evidence-complete ledger count.
            "public_display_ready_total": public_total,
            "strict_governance_ready_total": scope_stats["strict_governance_ready_total"],
            "public_ready_total": scope_stats["strict_governance_ready_total"],
            "name_pending": by_status.get("NAME_PENDING", 0),
            "location_pending": by_status.get("LOCATION_PENDING", 0),
            "name_and_location_pending": by_status.get("NAME_AND_LOCATION_PENDING", 0),
            "invalid_placeholder": by_status.get("INVALID_PLACEHOLDER", 0),
            "identity_conflict": by_status.get("IDENTITY_CONFLICT", 0),
            "disabled": by_status.get("DISABLED", 0),
            "rule_version": company_public_quality.RULE_VERSION,
            "strict_public_gate": bool(config.ENFORCE_COMPANY_PUBLIC_QUALITY),
        },
    }


def list_enterprise_nature_pending_governance():
    """Return the bounded raw Pending queue for the designated governor."""
    pending_statuses = tuple(sorted(company_org.PENDING_STATUSES))
    placeholders = ",".join("?" for _ in pending_statuses)
    c = conn()
    rows = c.execute(f"""SELECT employer_id,canonical_name,enterprise_nature_status,
            enterprise_nature_conflict_reason,enterprise_nature_source_type,
            enterprise_nature_evidence_id,enterprise_nature_review_batch_id,
            public_quality_status,public_quality_reasons,mapping_status,employer_status
          FROM employer_entities
         WHERE enterprise_nature IS NULL
           AND enterprise_nature_status IN ({placeholders})
         ORDER BY enterprise_nature_status,canonical_name,employer_id""",
        pending_statuses).fetchall()
    job_rows = c.execute(_opportunity_cte(hybrid=True) + f""" SELECT
            canonical_employer_id,COUNT(*) AS public_job_count
          FROM opportunities
         WHERE opening_quality<>'unpublished'
           AND TRIM(COALESCE(position,''))<>''
           AND canonical_enterprise_nature IS NULL
           AND enterprise_nature_status IN ({placeholders})
         GROUP BY canonical_employer_id""", pending_statuses).fetchall()
    evidence_rows = c.execute(f"""SELECT company_key,COUNT(*) AS evidence_count
          FROM company_field_evidence
         WHERE company_key IN (
           SELECT employer_id FROM employer_entities
            WHERE enterprise_nature IS NULL
              AND enterprise_nature_status IN ({placeholders})
         ) GROUP BY company_key""", pending_statuses).fetchall()
    c.close()
    job_counts = {row["canonical_employer_id"]: int(row["public_job_count"])
                  for row in job_rows}
    evidence_counts = {row["company_key"]: int(row["evidence_count"])
                       for row in evidence_rows}
    items = []
    for row in rows:
        item = dict(row)
        try:
            item["public_quality_reasons"] = json.loads(
                item.get("public_quality_reasons") or "[]")
        except (TypeError, ValueError):
            item["public_quality_reasons"] = []
        item["public_job_count"] = job_counts.get(item["employer_id"], 0)
        item["evidence_count"] = evidence_counts.get(item["employer_id"], 0)
        item["pending_reason"] = (item.get("enterprise_nature_conflict_reason")
                                  or item["enterprise_nature_status"])
        items.append(item)
    return {"items": items, "total": len(items)}


def get_enterprise_nature_pending_governance(employer_id, page=1, page_size=50):
    """Return raw evidence and linked jobs for one exact Pending employer ID."""
    page = max(1, int(page or 1))
    page_size = max(1, min(int(page_size or 50), 200))
    pending_statuses = tuple(sorted(company_org.PENDING_STATUSES))
    placeholders = ",".join("?" for _ in pending_statuses)
    c = conn()
    entity = c.execute(f"""SELECT * FROM employer_entities
         WHERE employer_id=? AND enterprise_nature IS NULL
           AND enterprise_nature_status IN ({placeholders})""",
        (employer_id, *pending_statuses)).fetchone()
    if not entity:
        c.close()
        return None
    scope = """opening_quality<>'unpublished'
        AND TRIM(COALESCE(position,''))<>'' AND canonical_employer_id=?"""
    total = int(c.execute(_opportunity_cte(hybrid=True)
        + " SELECT COUNT(*) FROM opportunities WHERE " + scope,
        (employer_id,)).fetchone()[0] or 0)
    jobs = [dict(row) for row in c.execute(_opportunity_cte(hybrid=True) + """ SELECT
            job_id,root_job_id,parent_job_id,company,position,apply_url,notice_url,
            canonical_employer_id,canonical_employer_name,job_display_subject,
            source_display_subject,recruiting_organization_id,
            recruiting_organization_name,enterprise_nature_status
          FROM opportunities WHERE """ + scope
        + " ORDER BY position,job_id LIMIT ? OFFSET ?",
        (employer_id, page_size, (page - 1) * page_size)).fetchall()]
    evidence = [dict(row) for row in c.execute("""SELECT evidence_id,field_name,
            field_value,source_type,source_ref,confidence,verification_status,
            verified_at,rule_version,created_at
          FROM company_field_evidence WHERE company_key=?
         ORDER BY verified_at DESC,evidence_id""", (employer_id,)).fetchall()]
    assignments = [dict(row) for row in c.execute("""SELECT assignment_id,
            recruiting_organization_id,job_display_subject,raw_source_name,
            raw_record_id,source_record_id,fusion_canonical_job_id,canonical_job_id,
            root_job_id,review_id,review_batch_id,assignment_status,created_at,updated_at
          FROM job_subject_assignments WHERE canonical_employer_id=?
         ORDER BY created_at,assignment_id""", (employer_id,)).fetchall()]
    aliases = [dict(row) for row in c.execute("""SELECT alias_id,alias_name,
            alias_type,mapping_status,evidence,created_at
          FROM employer_aliases WHERE employer_id=? ORDER BY alias_name,alias_id""",
        (employer_id,)).fetchall()]
    c.close()
    entity = dict(entity)
    for key in ("public_quality_reasons", "public_quality_evidence"):
        try:
            entity[key] = json.loads(entity.get(key) or ("[]" if key.endswith("reasons") else "{}"))
        except (TypeError, ValueError):
            entity[key] = [] if key.endswith("reasons") else {}
    entity["pending_reason"] = (entity.get("enterprise_nature_conflict_reason")
                                or entity.get("enterprise_nature_status"))
    return {
        "entity": entity,
        "jobs": jobs,
        "evidence": evidence,
        "assignments": assignments,
        "aliases": aliases,
        "page": page,
        "pageSize": page_size,
        "totalJobs": total,
        "totalPages": max(1, (total + page_size - 1) // page_size),
    }

def set_company_watch(uid, key, company_name, enabled=True, email_enabled=True):
    c = conn(); ts = now_iso()
    if enabled:
        c.execute("""INSERT INTO company_watches(user_id,company_key,company_name,email_enabled,created_at,updated_at)
            VALUES(?,?,?,?,?,?) ON CONFLICT(user_id,company_key) DO UPDATE SET
            company_name=excluded.company_name,email_enabled=excluded.email_enabled,updated_at=excluded.updated_at""",
            (uid, key, str(company_name or "").strip(), 1 if email_enabled else 0, ts, ts))
    else:
        c.execute("DELETE FROM company_watches WHERE user_id=? AND company_key=?", (uid, key))
    c.commit(); c.close()
    _clear_company_list_cache(uid)

def get_recommendation_preferences(uid):
    c = conn()
    row = c.execute("SELECT preference_text,structured_json,pending_json,updated_at FROM user_recommendation_preferences WHERE user_id=?",
                    (uid,)).fetchone()
    c.close()
    if not row:
        return {"preferenceText": "", "structured": {}, "pendingProposal": None,
                "recommendationMode": None, "discoveryConfirmed": False, "updatedAt": None}
    try:
        pending = json.loads(row["pending_json"] or "{}")
    except (TypeError, ValueError):
        pending = {}
    structured = json.loads(row["structured_json"] or "{}")
    mode = structured.get("recommendation_mode")
    return {"preferenceText": row["preference_text"] or "",
            "structured": structured,
            "pendingProposal": pending or None,
            "recommendationMode": mode if mode in ("AI_DISCOVERY", "HYBRID", "USER_INTENT") else None,
            "discoveryConfirmed": bool(structured.get("discovery_confirmed")),
            "updatedAt": row["updated_at"]}


def save_recommendation_mode(uid, mode):
    if mode not in ("AI_DISCOVERY", "HYBRID", "USER_INTENT"):
        return None
    state = get_recommendation_preferences(uid)
    structured = dict(state.get("structured") or {})
    # This records the user's choice of strategy only. Candidate directions stay
    # ephemeral and are never copied into the formal profile without a separate edit.
    structured["recommendation_mode"] = mode
    structured["discovery_confirmed"] = True
    save_recommendation_preferences(uid, state.get("preferenceText"), structured)
    return get_recommendation_preferences(uid)

def save_recommendation_preferences(uid, preference_text, structured):
    # Chat preference updates must not silently erase an already confirmed
    # recommendation strategy.
    previous = get_recommendation_preferences(uid)
    structured = dict(structured or {})
    for key in ("recommendation_mode", "discovery_confirmed"):
        if key not in structured and key in (previous.get("structured") or {}):
            structured[key] = previous["structured"][key]
    ts = now_iso(); c = conn()
    c.execute("""INSERT INTO user_recommendation_preferences(
        user_id,preference_text,structured_json,pending_json,updated_at)
        VALUES(?,?,?,'{}',?) ON CONFLICT(user_id) DO UPDATE SET
        preference_text=excluded.preference_text,structured_json=excluded.structured_json,
        pending_json='{}',updated_at=excluded.updated_at""",
        (uid, str(preference_text or "")[:4000],
         json.dumps(structured, ensure_ascii=False, separators=(",", ":")), ts))
    c.commit(); c.close()


def save_recommendation_proposal(uid, preference_text, proposal):
    ts = now_iso(); c = conn()
    c.execute("""INSERT INTO user_recommendation_preferences(
        user_id,preference_text,structured_json,pending_json,updated_at)
        VALUES(?,?,'{}',?,?) ON CONFLICT(user_id) DO UPDATE SET
        preference_text=excluded.preference_text,pending_json=excluded.pending_json,
        updated_at=excluded.updated_at""",
        (uid, str(preference_text or "")[:4000],
         json.dumps(proposal or {}, ensure_ascii=False, separators=(",", ":")), ts))
    c.commit(); c.close()


def reject_recommendation_proposal(uid):
    c = conn()
    changed = c.execute("""UPDATE user_recommendation_preferences
        SET pending_json='{}',updated_at=? WHERE user_id=?""", (now_iso(), uid)).rowcount
    c.commit(); c.close()
    return changed > 0

def add_recommendation_message(uid, role, content, parsed=None):
    # The nanosecond prefix preserves insertion order when created_at shares a second.
    message_id = "rm_" + str(time.time_ns()).zfill(20) + "_" + secrets.token_hex(5); c = conn()
    c.execute("""INSERT INTO recommendation_messages(message_id,user_id,role,content,parsed_json,created_at)
        VALUES(?,?,?,?,?,?)""", (message_id, uid, role, str(content or "")[:6000],
        json.dumps(parsed, ensure_ascii=False) if parsed is not None else None, now_iso()))
    c.commit(); c.close()
    return message_id

def list_recommendation_messages(uid, limit=20):
    c = conn()
    rows = c.execute("""SELECT message_id,role,content,parsed_json,created_at
        FROM recommendation_messages WHERE user_id=? ORDER BY created_at DESC,message_id DESC LIMIT ?""",
        (uid, max(1, min(int(limit), 50)))).fetchall()
    c.close()
    result = []
    for row in reversed(rows):
        item = dict(row)
        item["parsed"] = json.loads(item.pop("parsed_json") or "{}")
        result.append(item)
    return result

def set_job_feedback(uid, job_id, outcome, reason="", note=""):
    allowed = ("not_interested", "poor_fit", "applied_no_response", "rejected", "interviewed", "offer")
    if outcome not in allowed:
        return "invalid_outcome"
    if not (get_job_opportunity_target(job_id) or get_opening_target(job_id)):
        return "not_found"
    ts = now_iso(); c = conn()
    c.execute("""INSERT INTO user_job_feedback(user_id,job_id,outcome,reason,note,created_at,updated_at)
        VALUES(?,?,?,?,?,?,?) ON CONFLICT(user_id,job_id) DO UPDATE SET outcome=excluded.outcome,
        reason=excluded.reason,note=excluded.note,updated_at=excluded.updated_at""",
        (uid, job_id, outcome, str(reason or "")[:200], str(note or "")[:1000], ts, ts))
    c.commit(); c.close()
    return "ok"

def feedback_job_ids(uid, outcomes=("not_interested", "poor_fit")):
    c = conn()
    placeholders = ",".join("?" for _ in outcomes)
    rows = c.execute(f"SELECT job_id FROM user_job_feedback WHERE user_id=? AND outcome IN ({placeholders})",
                     [uid] + list(outcomes)).fetchall()
    c.close()
    return {row["job_id"] for row in rows}

def verified_company_reputations():
    c = conn()
    rows = c.execute("""SELECT company_key,company_name,worklife_score,benefits_score,overtime_risk,
        summary,evidence_title,evidence_date FROM company_reputations WHERE review_status='verified'""").fetchall()
    c.close()
    return {row["company_key"]: dict(row) for row in rows}

def get_notification_preferences(uid):
    c = conn()
    row = c.execute("""SELECT email_enabled,frequency,min_score,quiet_start,quiet_end,
        daily_recommendations_enabled,updated_at
        FROM notification_preferences WHERE user_id=?""", (uid,)).fetchone()
    c.close()
    if not row:
        return {"emailEnabled": True, "frequency": "daily", "minScore": 75,
                "quietStart": "22:00", "quietEnd": "08:00",
                "dailyRecommendationsEnabled": True, "updatedAt": None}
    return {"emailEnabled": bool(row["email_enabled"]), "frequency": row["frequency"],
            "minScore": row["min_score"], "quietStart": row["quiet_start"],
            "quietEnd": row["quiet_end"],
            "dailyRecommendationsEnabled": bool(row["daily_recommendations_enabled"]),
            "updatedAt": row["updated_at"]}

def save_notification_preferences(uid, email_enabled, frequency, min_score,
                                  quiet_start="22:00", quiet_end="08:00",
                                  daily_recommendations_enabled=True):
    if frequency not in ("instant", "daily", "weekly"):
        return "invalid_frequency"
    try: min_score = max(60, min(int(min_score), 95))
    except (TypeError, ValueError): return "invalid_score"
    quiet_start = str(quiet_start or "22:00")
    quiet_end = str(quiet_end or "08:00")
    if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", quiet_start):
        return "invalid_quiet_time"
    if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", quiet_end):
        return "invalid_quiet_time"
    c = conn(); ts = now_iso()
    c.execute("""INSERT INTO notification_preferences(
        user_id,email_enabled,frequency,min_score,quiet_start,quiet_end,
        daily_recommendations_enabled,updated_at)
        VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET
        email_enabled=excluded.email_enabled,frequency=excluded.frequency,
        min_score=excluded.min_score,quiet_start=excluded.quiet_start,
        quiet_end=excluded.quiet_end,
        daily_recommendations_enabled=excluded.daily_recommendations_enabled,
        updated_at=excluded.updated_at""",
        (uid, 1 if email_enabled else 0, frequency, min_score, quiet_start, quiet_end,
         1 if daily_recommendations_enabled else 0, ts))
    c.commit(); c.close()
    return "ok"

def get_privacy_preferences(uid):
    c = conn()
    row = c.execute("""SELECT recommendation_learning,usage_analytics,updated_at
        FROM user_privacy_preferences WHERE user_id=?""", (uid,)).fetchone()
    c.close()
    if not row:
        return {"recommendationLearning": True, "usageAnalytics": False, "updatedAt": None}
    return {
        "recommendationLearning": bool(row["recommendation_learning"]),
        "usageAnalytics": bool(row["usage_analytics"]),
        "updatedAt": row["updated_at"],
    }

def save_privacy_preferences(uid, recommendation_learning, usage_analytics):
    ts = now_iso()
    c = conn()
    c.execute("""INSERT INTO user_privacy_preferences(
        user_id,recommendation_learning,usage_analytics,updated_at)
        VALUES(?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET
        recommendation_learning=excluded.recommendation_learning,
        usage_analytics=excluded.usage_analytics,updated_at=excluded.updated_at""",
        (uid, 1 if recommendation_learning else 0, 1 if usage_analytics else 0, ts))
    c.commit(); c.close()
    return "ok"

def recommendation_learning_enabled(uid):
    return bool(get_privacy_preferences(uid)["recommendationLearning"])

def _get_job_filter_facets_uncached(hybrid=False):
    """只从岗位实体生成筛选选项；空字段继续补全但不制造虚假筛选值。"""
    c = conn()
    facts_available = _governance_facts_available(c)
    opportunity_cte = _opportunity_cte(
        hybrid=hybrid, governance_facts_available=facts_available)
    published = """WITH published AS (
        SELECT industry,company_nature,batch,jiebie_years
        FROM jobs
        WHERE NOT EXISTS (
            SELECT 1 FROM job_openings child
            WHERE child.parent_job_id=jobs.job_id
              AND child.review_status IN ('structured','verified')
              AND TRIM(COALESCE(child.position,''))<>''
        )
          AND (COALESCE(jobs.position_is_single,is_single_position(jobs.position))=1
               OR jobs.data_quality='verified_public_platform_single_job'
               OR COALESCE(jobs.position_is_multi_scope,is_explicit_multi_position_scope(jobs.position))=1)
        UNION ALL
        SELECT COALESCE(NULLIF(o.industry,''),p.industry),p.company_nature,
               COALESCE(NULLIF(o.batch,''),p.batch),COALESCE(NULLIF(o.jiebie_years,''),p.jiebie_years)
        FROM job_openings o JOIN jobs p ON p.job_id=o.parent_job_id
        WHERE o.review_status IN ('structured','verified')
          AND TRIM(COALESCE(o.position,''))<>''
    )"""
    def top_values(column, limit):
        rows = c.execute(
            published + f" SELECT TRIM({column}) AS value,COUNT(*) AS n FROM published "
            f"WHERE TRIM(COALESCE({column},''))<>'' GROUP BY TRIM({column}) ORDER BY n DESC,value LIMIT ?",
            (limit,),
        ).fetchall()
        return [row["value"] for row in rows]
    industry_rows = c.execute(opportunity_cte + """
        SELECT COALESCE(NULLIF(governance_industry,''),'所属行业待确认') AS value,
               COUNT(*) AS n
          FROM opportunities
         GROUP BY value""").fetchall()
    industry_counts = {row["value"]: int(row["n"] or 0) for row in industry_rows}
    industries = [value for value in (*governance_facts.INDUSTRY_TAXONOMY,
                                      governance_facts.INDUSTRY_PENDING_LABEL)
                  if industry_counts.get(value, 0) > 0]
    nature_rows = c.execute(opportunity_cte + """
        SELECT CASE WHEN enterprise_nature_status IN (
          'MANUAL_CONFIRMED','SAFE_NORMALIZED','CONDITIONAL_NORMALIZED'
        ) THEN canonical_enterprise_nature ELSE '待确认' END AS value,
        COUNT(*) AS n
        FROM opportunities
        GROUP BY value""").fetchall()
    nature_counts = {row["value"]: int(row["n"] or 0) for row in nature_rows}
    company_natures = [value for value in (*company_org.ENTERPRISE_NATURES,
                                            company_org.PENDING_LABEL)
                       if nature_counts.get(value, 0) > 0]
    organization_rows = c.execute(opportunity_cte + """
        SELECT recruiting_organization_id AS value,
               recruiting_organization_name AS label,
               canonical_employer_id,canonical_employer_name,
               recruiting_organization_type AS organization_type,
               COUNT(*) AS count
          FROM opportunities
         WHERE recruiting_organization_id IS NOT NULL
         GROUP BY recruiting_organization_id,recruiting_organization_name,
                  canonical_employer_id,canonical_employer_name,
                  recruiting_organization_type
         ORDER BY label,value""").fetchall()
    batches = top_values("batch", 30)
    years = set()
    for row in c.execute(published + " SELECT jiebie_years FROM published WHERE TRIM(COALESCE(jiebie_years,'')) NOT IN ('','[]')"):
        for raw in re.findall(r"\d{2,4}", row["jiebie_years"] or ""):
            year = int(raw)
            if year < 100:
                year += 2000
            if 2020 <= year <= 2035:
                years.add(year)
    audience_row = c.execute(
        opportunity_cte + """
        SELECT
          SUM(CASE WHEN COALESCE(g.accepts_current_students,FALSE) THEN 1 ELSE 0 END)
            AS student,
          SUM(CASE WHEN COALESCE(g.accepts_fresh_graduates,FALSE) THEN 1 ELSE 0 END)
            AS fresh,
          SUM(CASE WHEN COALESCE(g.accepts_past_graduates,FALSE) THEN 1 ELSE 0 END)
            AS previous,
          SUM(CASE WHEN COALESCE(g.audience_type,'UNCERTAIN')='EARLY_CAREER'
            THEN 1 ELSE 0 END) AS early_career,
          SUM(CASE WHEN COALESCE(g.audience_type,'UNCERTAIN')='NON_TARGET_SOCIAL_RECRUITMENT'
            THEN 1 ELSE 0 END) AS social,
          SUM(CASE WHEN g.job_id IS NULL OR COALESCE(g.audience_type,'UNCERTAIN')
            IN ('UNCERTAIN','UNKNOWN','') THEN 1 ELSE 0 END) AS unknown
        FROM opportunities opp
        LEFT JOIN job_graduate_eligibility g ON g.job_id=opp.root_job_id
        """
    ).fetchone()
    audience_labels = (
        ("student", "在校生"),
        ("fresh", "应届毕业生"),
        ("previous", "往届毕业生"),
        ("early_career", "职场新人"),
        ("social", "社会招聘"),
        ("unknown", "招聘对象待确认"),
    )
    audience_options = [
        {"value": value, "label": label, "count": int(audience_row[value] or 0)}
        for value, label in audience_labels if int(audience_row[value] or 0) > 0
    ]
    c.close()
    return {"industries": industries, "companyNatures": company_natures,
            "enterpriseNatures": [
                {"value": value, "label": value, "count": nature_counts[value]}
                for value in company_natures],
            "recruitingOrganizations": [
                public_contracts.sanitize_public_subject_option(dict(row))
                for row in organization_rows],
            "batches": batches, "recruitmentTargets": sorted(years, reverse=True),
            "audienceOptions": audience_options}


def get_job_filter_facets(hybrid=False):
    return _cached_public_filter_facets(
        "job_filter_facets", hybrid, _get_job_filter_facets_uncached)


def search_matches(uid, filters=None, page=1, page_size=30, hybrid=False):
    """用户匹配搜索/过滤(用于「为我推荐」「即将截止」页)。
    filters: company/location/position/jiebie/rec_level/deadline_status/app_status。
    返回 (items, total, page, page_size)。
    """
    filters = filters or {}
    if page_size is None: page_size = 30
    page_size = max(1, min(int(page_size), config.ABUSE_PAGE_SIZE))
    page = max(1, int(page))
    c = conn()
    where = ["m.user_id=?"]
    params = [uid]
    scope_prefix = ""
    scope_join = ""
    target = "j"
    if hybrid:
        scope_prefix = _opportunity_cte(hybrid=True) + " "
        scope_join = " JOIN opportunities opp ON opp.root_job_id=j.job_id"
        target = "opp"
    OPEN = ("OPEN","CLOSING_SOON","DUE_TODAY","ROLLING","UNKNOWN")
    if filters.get("tab") == "closing_soon":
        where.append(f"m.eligible=1 AND {target}.deadline_status IN ('CLOSING_SOON','DUE_TODAY')")
    elif filters.get("tab") != "all":
        where.append(
            f"m.eligible=1 AND {target}.deadline_status IN "
            "('OPEN','CLOSING_SOON','DUE_TODAY','ROLLING','UNKNOWN')")
    if filters.get("company"):
        where.append(f"{target}.company LIKE ?"); params.append("%" + filters["company"] + "%")
    if filters.get("keyword"):
        keyword = "%" + filters["keyword"] + "%"
        where.append(
            f"({target}.company LIKE ? OR {target}.position LIKE ? OR "
            f"{target}.industry LIKE ? OR {target}.requirements LIKE ?)")
        params += [keyword, keyword, keyword, keyword]
    if filters.get("location"):
        where.append(f"{target}.location LIKE ?"); params.append("%" + filters["location"] + "%")
    if filters.get("position"):
        where.append(f"({target}.position LIKE ? OR {target}.industry LIKE ?)")
        params += ["%" + filters["position"] + "%"] * 2
    if filters.get("rec_level"):
        vals = [v.strip() for v in filters["rec_level"].split(",") if v.strip()]
        if vals:
            ph = ",".join("?" * len(vals)); where.append(f"m.rec_level IN ({ph})"); params += vals
    if filters.get("deadline_status"):
        vals = [v.strip() for v in filters["deadline_status"].split(",") if v.strip()]
        if vals:
            ph = ",".join("?" * len(vals)); where.append(f"{target}.deadline_status IN ({ph})"); params += vals
    if filters.get("app_status"):
        # 投递状态: 有记录则匹配, 'none' 表示未投递
        if filters["app_status"] == "none":
            where.append(
                "NOT EXISTS(SELECT 1 FROM applications app_filter "
                f"WHERE app_filter.user_id=m.user_id AND app_filter.job_id={target}.job_id)")
        else:
            where.append(
                "EXISTS(SELECT 1 FROM applications app_filter "
                f"WHERE app_filter.user_id=m.user_id AND app_filter.job_id={target}.job_id "
                "AND app_filter.status=?)")
            params.append(filters["app_status"])
    sql = scope_prefix + f"""SELECT {target}.job_id,{target}.company,{target}.position,{target}.location,
                    {target}.industry,{target}.batch,{target}.jiebie_years,
                    {target}.requirements,{target}.apply_url,{target}.deadline_status,{target}.days_left,
                    {target}.deadline_at,{target}.recruit_status,{target}.record_kind,
                    {target}.enterprise_nature,{target}.enterprise_nature_evidence_type,
                    {target}.enterprise_nature_evidence_url,{target}.enterprise_nature_evidence_detail,
                    {target}.enterprise_nature_evidence_captured_at,
                    {target}.enterprise_nature_evidence_confidence,
                    {target}.enterprise_nature_rule_version,
                    m.eligible,m.eligibility,m.eligibility_basis,m.overall_score,m.career_score,m.bg_score,
                    m.pref_score,m.capability_fit,m.capability_evidence,m.preference_fit,m.preference_evidence,
                    m.action_suggestion,m.info_confidence,m.rec_level,m.reasons,m.gaps,m.daily_tier,
                    COALESCE(a.status,'') AS app_status
             FROM user_job_matches m JOIN jobs j ON j.job_id=m.job_id""" + scope_join + """
             LEFT JOIN applications a ON a.user_id=m.user_id AND a.job_id=""" + target + ".job_id" + """
             WHERE """ + " AND ".join(where)
    if filters.get("tab") == "closing_soon":
        sql += f" ORDER BY {target}.days_left ASC"
    else:
        personalized_quality = "+".join([
            f"CASE WHEN LENGTH(TRIM(COALESCE({target}.requirements,'')))>=120 THEN 30 "
            f"WHEN LENGTH(TRIM(COALESCE({target}.requirements,'')))>=40 THEN 20 "
            f"WHEN TRIM(COALESCE({target}.requirements,''))<>'' THEN 8 ELSE 0 END",
            f"CASE WHEN TRIM(COALESCE({target}.location,''))<>'' THEN 15 ELSE 0 END",
            f"CASE WHEN COALESCE({target}.jiebie_years,'') NOT IN ('','[]','null') THEN 15 ELSE 0 END",
            f"CASE WHEN LOWER(TRIM(COALESCE({target}.apply_url,''))) LIKE 'http://%' "
            f"OR LOWER(TRIM(COALESCE({target}.apply_url,''))) LIKE 'https://%' THEN 20 ELSE 0 END",
            f"CASE WHEN COALESCE({target}.deadline_status,'UNKNOWN') IN "
            "('OPEN','CLOSING_SOON','DUE_TODAY','ROLLING') THEN 15 "
            f"WHEN COALESCE({target}.deadline_status,'UNKNOWN')='UNKNOWN' THEN 5 ELSE 0 END",
            f"CASE WHEN TRIM(COALESCE({target}.last_change_at,''))<>'' THEN 5 ELSE 0 END",
        ])
        sql += (f" ORDER BY m.overall_score DESC,({personalized_quality}) DESC,"
                f"COALESCE({target}.last_change_at,{target}.first_seen_at,'') DESC,{target}.job_id")
    total = c.execute(
        scope_prefix
        + "SELECT COUNT(*) FROM user_job_matches m JOIN jobs j ON j.job_id=m.job_id"
        + scope_join
        + f" LEFT JOIN applications a ON a.user_id=m.user_id AND a.job_id={target}.job_id WHERE "
        + " AND ".join(where), params).fetchone()[0]
    rows = c.execute(sql + " LIMIT ? OFFSET ?", params + [page_size, (page-1)*page_size]).fetchall()
    c.close()
    out = []
    for r in rows:
        d = dict(r)
        d["capability_evidence"] = json.loads(d["capability_evidence"] or "{}")
        d["preference_evidence"] = json.loads(d["preference_evidence"] or "{}")
        d["reasons"] = json.loads(d["reasons"] or "[]")
        d["gaps"] = json.loads(d["gaps"] or "[]")
        out.append(d)
    return out, total, page, page_size

def data_quality_report():
    """统计岗位池各字段完整率(验收 #六); 同时统计「网页线索|待核验」占比与 deadline_status 真实分布。
    截止状态分布: UNKNOWN 与 ROLLING 严格分开计数, UNKNOWN 不得并入 ROLLING(验收 #三.6)。
    """
    c = conn()
    total = c.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] or 1
    # company / position / location / jd / jiebie / apply_url / deadline
    comp = c.execute("SELECT COUNT(*) FROM jobs WHERE company IS NOT NULL AND company<>''").fetchone()[0]
    pos = c.execute("SELECT COUNT(*) FROM jobs WHERE position IS NOT NULL AND position<>''").fetchone()[0]
    loc = c.execute("SELECT COUNT(*) FROM jobs WHERE location IS NOT NULL AND location<>''").fetchone()[0]
    jd = c.execute("SELECT COUNT(*) FROM jobs WHERE requirements IS NOT NULL AND requirements<>''").fetchone()[0]
    jb = c.execute("SELECT COUNT(*) FROM jobs WHERE jiebie_years IS NOT NULL AND jiebie_years<>'[]' AND jiebie_years<>''").fetchone()[0]
    au = c.execute("SELECT COUNT(*) FROM jobs WHERE apply_url LIKE 'http%'").fetchone()[0]
    dl = c.execute("SELECT COUNT(*) FROM jobs WHERE deadline_at IS NOT NULL AND deadline_at<>''").fetchone()[0]
    pending = c.execute("SELECT COUNT(*) FROM jobs WHERE data_quality LIKE '%待核验%'").fetchone()[0]
    # deadline_status 真实分布(分状态独立计数, 诚实)
    breakdown = {}
    for st in ("EXPIRED","DUE_TODAY","CLOSING_SOON","OPEN","ROLLING","UNKNOWN","OFFICIAL_CLOSED"):
        n = c.execute("SELECT COUNT(*) FROM jobs WHERE deadline_status=?", (st,)).fetchone()[0]
        if n: breakdown[st] = n
    c.close()
    return {
        "total": total,
        "company": round(comp/total, 4), "position": round(pos/total, 4),
        "location": round(loc/total, 4), "jd": round(jd/total, 4),
        "jiebie": round(jb/total, 4), "apply_url": round(au/total, 4),
        "deadline": round(dl/total, 4),
        "web_clue_pending": pending,
        "deadline_status_breakdown": breakdown,
    }

def count_distinct_sources():
    """统计岗位池中出现的不同来源 id 数(用于验收 sources>=4)。"""
    c = conn()
    rows = c.execute("SELECT sources FROM jobs WHERE sources IS NOT NULL AND sources != ''").fetchall()
    c.close()
    s = set()
    for r in rows:
        try:
            for sid in json.loads(r["sources"]): s.add(sid)
        except Exception:
            pass
    return len(s), sorted(s)

def get_job(job_id):
    c = conn(); r = c.execute("""SELECT jobs.*,e.description AS enriched_requirements,e.salary_text,
        e.education_text,e.experience_text,e.employment_type,e.skills,e.date_posted,e.valid_through,
        CASE WHEN e.status='enriched' THEN e.fetched_at ELSE NULL END AS enriched_at,
        e.source_url AS enrichment_source_url,e.status AS enrichment_status,e.error_code AS enrichment_error,
        t.company_zh,t.position_zh,t.location_zh,t.requirements_zh,t.translation_mode
        FROM jobs LEFT JOIN job_enrichments e ON e.job_id=jobs.job_id
        LEFT JOIN job_translations t ON t.job_id=jobs.job_id
        WHERE jobs.job_id=?""", (job_id,)).fetchone(); c.close()
    return dict(r) if r else None

# ============ 匹配(按 user_id 隔离) ============
def upsert_match(uid, job_id, m, jv, pv, ppv):
    c = conn()
    c.execute("""INSERT INTO user_job_matches(user_id,job_id,eligible,eligibility,eligibility_basis,
                 overall_score,career_score,bg_score,pref_score,capability_fit,capability_evidence,
                 preference_fit,preference_evidence,action_suggestion,info_confidence,rec_level,daily_tier,
                 reasons,gaps,scored_at,job_version,profile_version,preference_version,model_version)
                 VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                 ON CONFLICT(user_id,job_id) DO UPDATE SET
                   eligible=excluded.eligible,eligibility=excluded.eligibility,
                   eligibility_basis=excluded.eligibility_basis,overall_score=excluded.overall_score,
                   career_score=excluded.career_score,bg_score=excluded.bg_score,
                   pref_score=excluded.pref_score,capability_fit=excluded.capability_fit,
                   capability_evidence=excluded.capability_evidence,preference_fit=excluded.preference_fit,
                   preference_evidence=excluded.preference_evidence,action_suggestion=excluded.action_suggestion,
                   info_confidence=excluded.info_confidence,rec_level=excluded.rec_level,
                   daily_tier=excluded.daily_tier,reasons=excluded.reasons,gaps=excluded.gaps,
                   scored_at=excluded.scored_at,job_version=excluded.job_version,
                   profile_version=excluded.profile_version,preference_version=excluded.preference_version,
                   model_version=excluded.model_version""",
              (uid, job_id, m["eligible"], m["eligibility"], m["eligibility_basis"],
               m["overall_score"], m["career_score"], m["bg_score"], m["pref_score"],
               m["capability_fit"], json.dumps(m["capability_evidence"], ensure_ascii=False),
               m["preference_fit"], json.dumps(m["preference_evidence"], ensure_ascii=False),
               m["action_suggestion"], m["info_confidence"], m["rec_level"], m.get("daily_tier"),
               json.dumps(m["reasons"], ensure_ascii=False), json.dumps(m["gaps"], ensure_ascii=False),
               m["scored_at"], jv, pv, ppv, config.MODEL_VERSION))
    c.commit(); c.close()

def get_user_matches(uid, tab="for_me", cursor=0, page_size=30, hybrid=False):
    c = conn()
    scope_prefix = ""
    scope_join = ""
    target = "j"
    if hybrid:
        scope_prefix = _opportunity_cte(hybrid=True) + " "
        scope_join = " JOIN opportunities opp ON opp.root_job_id=j.job_id"
        target = "opp"
    q = scope_prefix + f"""SELECT {target}.job_id,{target}.company,{target}.position,
                  {target}.location,{target}.requirements,{target}.deadline_status,{target}.days_left,
                  m.eligible,m.eligibility,m.eligibility_basis,m.overall_score,m.career_score,m.bg_score,
                  m.pref_score,m.capability_fit,m.capability_evidence,m.preference_fit,m.preference_evidence,
                  m.action_suggestion,m.info_confidence,m.rec_level,m.reasons,m.gaps,m.daily_tier,
                  COALESCE(a.status,'') AS app_status
           FROM user_job_matches m JOIN jobs j ON j.job_id=m.job_id""" + scope_join + """
           LEFT JOIN applications a ON a.user_id=m.user_id AND a.job_id=""" + target + ".job_id" + """
           WHERE m.user_id=? """
    OPEN = ("OPEN","CLOSING_SOON","DUE_TODAY","ROLLING","UNKNOWN")
    if tab == "for_me":
        q += (f"AND m.eligible=1 AND {target}.deadline_status IN "
              "('OPEN','CLOSING_SOON','DUE_TODAY','ROLLING','UNKNOWN') "
              f"ORDER BY m.overall_score DESC, {target}.job_id")
    elif tab == "closing_soon":
        q += (f"AND m.eligible=1 AND {target}.deadline_status IN "
              f"('CLOSING_SOON','DUE_TODAY') ORDER BY {target}.days_left ASC")
    elif tab == "all":
        q += f"ORDER BY m.overall_score DESC, {target}.job_id"
    else:
        q += f"ORDER BY m.overall_score DESC, {target}.job_id"
    q += " LIMIT ? OFFSET ?"
    rows = c.execute(q, (uid, page_size, int(cursor))).fetchall(); c.close()
    out = []
    for r in rows:
        d = dict(r)
        d["capability_evidence"] = json.loads(d["capability_evidence"] or "{}")
        d["preference_evidence"] = json.loads(d["preference_evidence"] or "{}")
        d["reasons"] = json.loads(d["reasons"] or "[]")
        d["gaps"] = json.loads(d["gaps"] or "[]")
        out.append(d)
    return out

def get_user_match(uid, job_id):
    c = conn(); r = c.execute("SELECT * FROM user_job_matches WHERE user_id=? AND job_id=?", (uid, job_id)).fetchone(); c.close()
    return dict(r) if r else None

def count_user_matches(uid, tab="for_me"):
    c = conn()
    q = "SELECT COUNT(*) FROM user_job_matches m JOIN jobs j ON j.job_id=m.job_id WHERE m.user_id=? "
    OPEN = ("OPEN","CLOSING_SOON","DUE_TODAY","ROLLING","UNKNOWN")
    if tab == "for_me":
        q += "AND m.eligible=1 AND j.deadline_status IN ('OPEN','CLOSING_SOON','DUE_TODAY','ROLLING','UNKNOWN')"
    elif tab == "closing_soon":
        q += "AND m.eligible=1 AND j.deadline_status IN ('CLOSING_SOON','DUE_TODAY')"
    n = c.execute(q, (uid,)).fetchone()[0]
    c.close(); return n

def get_user_matches_map(uid):
    """一次查询返回该用户全部匹配, 以 job_id 为键(供重评缓存对比, 避免逐条连接)。"""
    c = conn()
    rows = c.execute("SELECT * FROM user_job_matches WHERE user_id=?", (uid,)).fetchall()
    c.close()
    return {r["job_id"]: dict(r) for r in rows}


def get_user_matches_map_for_jobs(uid, job_ids):
    """Fetch one bounded scoring batch of cached matches."""
    ids = [str(job_id) for job_id in job_ids if job_id]
    if not ids:
        return {}
    c = conn()
    placeholders = ",".join("?" for _ in ids)
    rows = c.execute(
        f"SELECT * FROM user_job_matches WHERE user_id=? AND job_id IN ({placeholders})",
        [uid] + ids).fetchall()
    c.close()
    return {row["job_id"]: dict(row) for row in rows}

def get_user_matches_for_jobs(uid, job_ids):
    """Fetch only the current page's per-user matches for the v2 job workspace."""
    ids = [str(job_id) for job_id in job_ids if job_id]
    if not ids:
        return {}
    c = conn()
    placeholders = ",".join("?" for _ in ids)
    rows = c.execute(
        f"SELECT * FROM user_job_matches WHERE user_id=? AND job_id IN ({placeholders})",
        [uid] + ids,
    ).fetchall()
    c.close()
    return {r["job_id"]: dict(r) for r in rows}

def begin_recommendation_version(uid, profile_version, profile_digest):
    """Create a private build version without changing the readable pointer."""
    version = "rv_" + str(profile_digest)[:16] + "_" + secrets.token_hex(8)
    ts = now_iso()
    c = conn()
    try:
        c.execute("BEGIN")
        c.execute("""INSERT INTO recommendation_versions(
            user_id,recommendation_version,profile_version,profile_hash,status,
            item_count,error_code,created_at,completed_at)
            VALUES(?,?,?,?,'building',0,NULL,?,NULL)""",
            (uid, version, int(profile_version), profile_digest, ts))
        c.execute("""DELETE FROM recommendation_version_items
            WHERE user_id=? AND recommendation_version=?""", (uid, version))
        c.commit()
        return version
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()


def fail_recommendation_version(uid, version, error_code="analysis_failed"):
    c = conn()
    c.execute("""UPDATE recommendation_versions
        SET status='failed',error_code=?,completed_at=?
        WHERE user_id=? AND recommendation_version=? AND status='building'""",
        (str(error_code or "analysis_failed")[:120], now_iso(), uid, version))
    c.commit(); c.close()


def get_recommendation_candidates_batch(uid, phase="atomic", after="", limit=500):
    """Read one final-scoring candidate keyset page from base matches."""
    size = max(1, min(int(limit), 2000))
    fields = """j.job_id,j.company,j.position,j.location,j.industry,j.batch,
        j.jiebie_years,j.requirements,j.apply_url,j.deadline_status,j.days_left,
        j.deadline_at,j.first_seen_at,j.job_version,j.record_kind,j.recruit_status,
        j.sources,j.job_key,j.notice_url,j.deadline_raw,j.deadline_evidence,
        e.description AS enriched_requirements,e.salary_text,e.education_text,
        e.experience_text,e.employment_type,e.skills,e.date_posted,e.valid_through,
        CASE WHEN e.status='enriched' THEN e.fetched_at ELSE NULL END AS enriched_at"""
    c = conn()
    if phase == "atomic":
        rows = c.execute(f"""SELECT {fields},'atomic' AS target_kind
            FROM user_job_matches m JOIN jobs j ON j.job_id=m.job_id
            LEFT JOIN job_enrichments e ON e.job_id=j.job_id
            WHERE m.user_id=? AND (m.eligible=1 OR m.eligibility='needs_verification')
              AND j.record_kind='atomic'
              AND j.deadline_status IN ('OPEN','CLOSING_SOON','DUE_TODAY','ROLLING','UNKNOWN')
              AND j.job_id>?
            ORDER BY j.job_id LIMIT ?""", (uid, str(after or ""), size)).fetchall()
    elif phase == "opening":
        rows = c.execute(f"""SELECT {fields},'opening' AS target_kind,
            o.opening_id AS target_opening_id,o.parent_job_id AS target_parent_job_id,
            o.company AS target_company,o.position AS target_position,
            o.location AS target_location,o.industry AS target_industry,
            o.batch AS target_batch,o.jiebie_years AS target_jiebie_years,
            o.requirements AS target_requirements,o.apply_url AS target_apply_url,
            o.deadline_status AS target_deadline_status,o.deadline_at AS target_deadline_at,
            o.review_status AS target_review_status,o.confidence AS target_confidence,
            o.evidence AS target_evidence,o.extraction_method AS target_extraction_method,
            o.extraction_version AS target_extraction_version
            FROM job_openings o JOIN jobs j ON j.job_id=o.parent_job_id
            JOIN user_job_matches m ON m.job_id=j.job_id AND m.user_id=?
              AND (m.eligible=1 OR m.eligibility='needs_verification')
            LEFT JOIN job_enrichments e ON e.job_id=j.job_id
            WHERE (o.review_status IN ('structured','verified') OR (
                    o.review_status='candidate' AND o.extraction_version=?
                    AND o.extraction_method IN (
                      'delimiter_rule','whitespace_rule','grouped_whitespace_rule',
                      'concatenated_role_rule','classified_atomic')))
              AND o.confidence>=0.84
              AND TRIM(o.position)<>TRIM(COALESCE(j.position,''))
              AND j.deadline_status IN ('OPEN','CLOSING_SOON','DUE_TODAY','ROLLING','UNKNOWN')
              AND o.opening_id>?
            ORDER BY o.opening_id LIMIT ?""",
            (uid, opening_normalization.EXTRACTION_VERSION, str(after or ""), size)).fetchall()
    else:
        c.close()
        raise ValueError("unknown recommendation candidate phase")
    c.close()
    items = [dict(row) for row in rows]
    if not items:
        return [], None
    last = (items[-1].get("target_opening_id") if phase == "opening"
            else items[-1].get("job_id"))
    return items, str(last or "")


def verified_company_reputations_for_companies(companies):
    keys = sorted({company_key(company) for company in companies if company})
    if not keys:
        return {}
    c = conn()
    placeholders = ",".join("?" for _ in keys)
    rows = c.execute(f"""SELECT company_key,company_name,worklife_score,benefits_score,
        overtime_risk,summary,evidence_title,evidence_date
        FROM company_reputations
        WHERE review_status='verified' AND company_key IN ({placeholders})""", keys).fetchall()
    c.close()
    return {row["company_key"]: dict(row) for row in rows}


def write_recommendation_items_batch(uid, version, rows):
    """Persist one bounded final-scoring batch into a non-readable version."""
    if not rows:
        return 0
    sql = """INSERT INTO recommendation_version_items(
        user_id,recommendation_version,target_id,root_job_id,target_kind,
        final_eligible,final_score,rec_level,eligibility,direction_key,
        direction_precision,evidence_gate,recommendation_group,is_today_new,daily_tier,
        sort_quality,direction_exact,opening_quality_rank,normalized_company,
        normalized_position,company,position,location,industry,requirements,
        deadline_status,rank_position,job_json,match_json,created_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL,?,?,?)
        ON CONFLICT(user_id,recommendation_version,target_id) DO UPDATE SET
          root_job_id=excluded.root_job_id,target_kind=excluded.target_kind,
          final_eligible=excluded.final_eligible,final_score=excluded.final_score,
          rec_level=excluded.rec_level,eligibility=excluded.eligibility,
          direction_key=excluded.direction_key,direction_precision=excluded.direction_precision,
          evidence_gate=excluded.evidence_gate,recommendation_group=excluded.recommendation_group,
          is_today_new=excluded.is_today_new,daily_tier=excluded.daily_tier,
          sort_quality=excluded.sort_quality,direction_exact=excluded.direction_exact,
          opening_quality_rank=excluded.opening_quality_rank,
          normalized_company=excluded.normalized_company,
          normalized_position=excluded.normalized_position,company=excluded.company,
          position=excluded.position,location=excluded.location,industry=excluded.industry,
          requirements=excluded.requirements,deadline_status=excluded.deadline_status,
          rank_position=NULL,job_json=excluded.job_json,match_json=excluded.match_json,
          created_at=excluded.created_at"""
    ts = now_iso()
    values = []
    for row in rows:
        values.append((
            uid, version, row["target_id"], row["root_job_id"], row["target_kind"],
            bool(row.get("final_eligible", True)), int(row["final_score"]),
            row.get("rec_level"), row.get("eligibility"), row["direction_key"],
            row.get("direction_precision"), row.get("evidence_gate"),
            row["recommendation_group"], bool(row.get("is_today_new")), "pool",
            int(row.get("sort_quality") or 0), bool(row.get("direction_exact")),
            int(row.get("opening_quality_rank") or 0), row["normalized_company"],
            row["normalized_position"], row["company"], row["position"],
            row.get("location"), row.get("industry"), row.get("requirements"),
            row.get("deadline_status"),
            json.dumps(row["job"], ensure_ascii=False, separators=(",", ":"), default=str),
            json.dumps(row["match"], ensure_ascii=False, separators=(",", ":"), default=str),
            ts,
        ))
    c = conn()
    try:
        c.execute("BEGIN")
        c.executemany(sql, values)
        c.commit()
        return len(values)
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()


def finalize_recommendation_version(uid, version, profile_version, profile_digest,
                                    hybrid=False):
    """Rank a complete build and atomically publish it if its input is current."""
    c = conn()
    try:
        c.execute("BEGIN")
        profile = c.execute(
            "SELECT profile_version FROM user_profiles WHERE user_id=?", (uid,)).fetchone()
        analysis = c.execute(
            "SELECT profile_hash FROM profile_analysis_jobs WHERE user_id=?", (uid,)).fetchone()
        current = bool(profile and int(profile["profile_version"]) == int(profile_version))
        if analysis and analysis.get("profile_hash"):
            current = current and analysis["profile_hash"] == profile_digest
        if not current:
            c.execute("""UPDATE recommendation_versions SET status='superseded',
                error_code='input_changed',completed_at=?
                WHERE user_id=? AND recommendation_version=?""",
                (now_iso(), uid, version))
            c.commit()
            return False
        if hybrid:
            c.execute(_opportunity_cte(hybrid=True) + """
                DELETE FROM recommendation_version_items
                WHERE user_id=? AND recommendation_version=?
                  AND NOT EXISTS (
                    SELECT 1 FROM opportunities
                    WHERE opportunities.root_job_id=
                          recommendation_version_items.root_job_id)""", (uid, version))
        c.execute("""UPDATE recommendation_version_items SET rank_position=NULL,daily_tier='pool'
            WHERE user_id=? AND recommendation_version=?""", (uid, version))
        order_cte = """WITH candidate_order AS (
              SELECT target_id,evidence_gate,direction_key,final_score,
                     ROW_NUMBER() OVER (
                       ORDER BY final_score DESC,sort_quality DESC,direction_exact DESC,
                                opening_quality_rank DESC,company DESC,target_id DESC
                     ) AS global_rank,
                     ROW_NUMBER() OVER (
                       PARTITION BY normalized_company,normalized_position
                       ORDER BY final_score DESC,sort_quality DESC,direction_exact DESC,
                                opening_quality_rank DESC,company DESC,target_id DESC
                     ) AS duplicate_rank
                FROM recommendation_version_items
               WHERE user_id=? AND recommendation_version=? AND final_eligible
            ), deduplicated AS (
              SELECT target_id,evidence_gate,direction_key,final_score,global_rank
                FROM candidate_order WHERE duplicate_rank=1
            ), diversified AS (
              SELECT target_id,evidence_gate,final_score,global_rank,
                     ROW_NUMBER() OVER (
                       PARTITION BY direction_key ORDER BY global_rank
                     ) AS direction_round,
                     MIN(global_rank) OVER (PARTITION BY direction_key) AS direction_first_rank
                FROM deduplicated
            ), final_order AS MATERIALIZED (
              SELECT target_id,ROW_NUMBER() OVER (
                       ORDER BY
                         CASE WHEN COALESCE(evidence_gate,'')='insufficient' THEN 1 ELSE 0 END,
                         CASE WHEN COALESCE(evidence_gate,'')<>'insufficient'
                              THEN direction_round END,
                         CASE WHEN COALESCE(evidence_gate,'')<>'insufficient'
                              THEN final_score END DESC,
                         CASE WHEN COALESCE(evidence_gate,'')<>'insufficient'
                              THEN direction_first_rank END,
                         CASE WHEN COALESCE(evidence_gate,'')='insufficient'
                              THEN global_rank END,
                         target_id DESC
                     ) AS final_rank
                FROM diversified
            ) """
        # PostgreSQL can join the computed order once.  The compatibility
        # SQLite path keeps its CTE-correlated update for older SQLite builds.
        if db.database_backend(DB_PATH) == "postgresql":
            # The planner can estimate the windowed CTE as one row and choose
            # an O(n^2) nested loop for a large per-user version.  Scope this
            # preference to this finalize transaction; it never changes the
            # database-wide planner configuration.
            c.execute("SET LOCAL enable_nestloop = off")
            order_sql = order_cte + """
            UPDATE recommendation_version_items AS items
               SET rank_position=final_order.final_rank,
                   daily_tier=CASE
                     WHEN final_order.final_rank<=10 THEN 'prior'
                     WHEN final_order.final_rank<=30 THEN 'sprint'
                     WHEN final_order.final_rank<=100 THEN 'try'
                     ELSE 'pool' END
              FROM final_order
             WHERE items.user_id=? AND items.recommendation_version=?
               AND items.target_id=final_order.target_id"""
        else:
            order_sql = order_cte + """
            UPDATE recommendation_version_items
               SET rank_position=(SELECT final_rank FROM final_order
                                   WHERE final_order.target_id=recommendation_version_items.target_id),
                   daily_tier=CASE
                     WHEN (SELECT final_rank FROM final_order
                           WHERE final_order.target_id=recommendation_version_items.target_id)<=10 THEN 'prior'
                     WHEN (SELECT final_rank FROM final_order
                           WHERE final_order.target_id=recommendation_version_items.target_id)<=30 THEN 'sprint'
                     WHEN (SELECT final_rank FROM final_order
                           WHERE final_order.target_id=recommendation_version_items.target_id)<=100 THEN 'try'
                     ELSE 'pool' END
             WHERE user_id=? AND recommendation_version=?
               AND target_id IN (SELECT target_id FROM final_order)"""
        c.execute(order_sql, (uid, version, uid, version))
        count = int(c.execute("""SELECT COUNT(*) AS n
            FROM recommendation_version_items
            WHERE user_id=? AND recommendation_version=? AND rank_position IS NOT NULL""",
            (uid, version)).fetchone()["n"] or 0)
        ts = now_iso()
        c.execute("""UPDATE recommendation_versions
            SET status='completed',item_count=?,error_code=NULL,completed_at=?
            WHERE user_id=? AND recommendation_version=? AND status='building'""",
            (count, ts, uid, version))
        if c._last_rowcount != 1:
            raise RuntimeError("recommendation version is not publishable")
        c.execute("""INSERT INTO recommendation_current_versions(
            user_id,recommendation_version,profile_version,profile_hash,updated_at)
            VALUES(?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET
              recommendation_version=excluded.recommendation_version,
              profile_version=excluded.profile_version,profile_hash=excluded.profile_hash,
              updated_at=excluded.updated_at""",
            (uid, version, int(profile_version), profile_digest, ts))
        c.commit()
        return True
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()


def get_current_recommendation_version(uid):
    c = conn()
    row = c.execute("""SELECT c.recommendation_version,c.profile_version,c.profile_hash,
        c.updated_at,v.item_count,v.status
        FROM recommendation_current_versions c
        JOIN recommendation_versions v ON v.user_id=c.user_id
          AND v.recommendation_version=c.recommendation_version
        WHERE c.user_id=? AND v.status='completed'""", (uid,)).fetchone()
    c.close()
    return dict(row) if row else None


def _completed_recommendation_predicate(filters):
    clauses = ["i.user_id=?", "i.recommendation_version=?", "i.final_eligible",
               "i.rank_position IS NOT NULL", "COALESCE(a.status,'')<>'ignored'",
               "NOT EXISTS(SELECT 1 FROM user_job_feedback f WHERE f.user_id=i.user_id "
               "AND f.job_id=i.target_id AND f.outcome IN ('not_interested','poor_fit'))"]
    params = []
    keyword = str(filters.get("keyword") or "").strip().lower()
    if keyword:
        clauses.append("(LOWER(COALESCE(i.company,'')) LIKE ? OR "
                       "LOWER(COALESCE(i.position,'')) LIKE ? OR "
                       "LOWER(COALESCE(i.industry,'')) LIKE ? OR "
                       "LOWER(COALESCE(i.requirements,'')) LIKE ?)")
        params.extend(["%" + keyword + "%"] * 4)
    for key in ("company", "location", "position"):
        value = str(filters.get(key) or "").strip().lower()
        if value:
            clauses.append(f"LOWER(COALESCE(i.{key},'')) LIKE ?")
            params.append("%" + value + "%")
    for key, column in (("rec_level", "i.rec_level"),
                        ("deadline_status", "i.deadline_status")):
        values = [value.strip() for value in str(filters.get(key) or "").split(",")
                  if value.strip()]
        if values:
            clauses.append(column + " IN (" + ",".join("?" for _ in values) + ")")
            params.extend(values)
    app_status = str(filters.get("app_status") or "").strip()
    if app_status == "none":
        clauses.append("(a.status IS NULL OR a.status='')")
    elif app_status:
        clauses.append("a.status=?")
        params.append(app_status)
    group = str(filters.get("group") or "").strip()
    if group == "today_new":
        clauses.append("i.is_today_new")
    elif group == "saved":
        clauses.append("a.status='intended'")
    elif group:
        clauses.append("COALESCE(a.status,'')<>'intended'")
        clauses.append("i.recommendation_group=?")
        params.append(group)
    return " AND ".join(clauses), params


def search_completed_recommendations(uid, filters=None, page=1, page_size=20):
    """Count and page one immutable completed result set with one predicate."""
    filters = filters or {}
    page = max(1, int(page or 1))
    page_size = max(1, min(int(page_size or 20), 40))
    current = get_current_recommendation_version(uid)
    if not current:
        return [], 0, page, page_size
    version = current["recommendation_version"]
    predicate, filter_params = _completed_recommendation_predicate(filters)
    params = [uid, version] + filter_params
    from_sql = """ FROM recommendation_version_items i
        LEFT JOIN applications a ON a.user_id=i.user_id AND a.job_id=i.target_id
        WHERE """ + predicate
    c = conn()
    total = int(c.execute("SELECT COUNT(*)" + from_sql, params).fetchone()[0] or 0)
    rows = c.execute("""SELECT i.job_json,i.match_json,i.recommendation_group,
        i.is_today_new,i.daily_tier,COALESCE(a.status,'') AS app_status"""
        + from_sql + " ORDER BY i.rank_position,i.target_id LIMIT ? OFFSET ?",
        params + [page_size, (page - 1) * page_size]).fetchall()
    c.close()
    items = []
    for row in rows:
        job = json.loads(row["job_json"] or "{}")
        match = json.loads(row["match_json"] or "{}")
        job["app_status"] = row["app_status"] or ""
        match["recommendation_group"] = (
            "saved" if row["app_status"] == "intended" else row["recommendation_group"])
        match["is_today_new"] = bool(row["is_today_new"])
        match["daily_tier"] = row["daily_tier"]
        items.append({"job": job, "match": match})
    return items, total, page, page_size


def upsert_matches_bulk(uid, rows):
    """批量写入匹配(单连接单事务); rows: [(job_id, m, jv, pv, ppv), ...]。"""
    if not rows:
        return
    c = conn()
    c.execute("BEGIN")
    for job_id, m, jv, pv, ppv in rows:
        c.execute("""INSERT INTO user_job_matches(user_id,job_id,eligible,eligibility,eligibility_basis,
                     overall_score,career_score,bg_score,pref_score,capability_fit,capability_evidence,
                     preference_fit,preference_evidence,action_suggestion,info_confidence,rec_level,daily_tier,
                     reasons,gaps,scored_at,job_version,profile_version,preference_version,model_version)
                     VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                     ON CONFLICT(user_id,job_id) DO UPDATE SET
                       eligible=excluded.eligible,eligibility=excluded.eligibility,
                       eligibility_basis=excluded.eligibility_basis,overall_score=excluded.overall_score,
                       career_score=excluded.career_score,bg_score=excluded.bg_score,
                       pref_score=excluded.pref_score,capability_fit=excluded.capability_fit,
                       capability_evidence=excluded.capability_evidence,preference_fit=excluded.preference_fit,
                       preference_evidence=excluded.preference_evidence,action_suggestion=excluded.action_suggestion,
                       info_confidence=excluded.info_confidence,rec_level=excluded.rec_level,
                       daily_tier=excluded.daily_tier,reasons=excluded.reasons,gaps=excluded.gaps,
                       scored_at=excluded.scored_at,job_version=excluded.job_version,
                       profile_version=excluded.profile_version,preference_version=excluded.preference_version,
                       model_version=excluded.model_version""",
                  (uid, job_id, m["eligible"], m["eligibility"], m["eligibility_basis"],
                   m["overall_score"], m["career_score"], m["bg_score"], m["pref_score"],
                   m["capability_fit"], json.dumps(m["capability_evidence"], ensure_ascii=False),
                   m["preference_fit"], json.dumps(m["preference_evidence"], ensure_ascii=False),
                   m["action_suggestion"], m["info_confidence"], m["rec_level"], m.get("daily_tier"),
                   json.dumps(m["reasons"], ensure_ascii=False), json.dumps(m["gaps"], ensure_ascii=False),
                   m["scored_at"], jv, pv, ppv, config.MODEL_VERSION))
    c.commit(); c.close()

# ============ 投递记录(按 user_id 隔离) ============
VALID_APP_STATUSES = ("intended","applied","written","interview","offer","rejected","ignored")

def add_application(uid, job_id, status="intended", note=""):
    if status not in VALID_APP_STATUSES: status = "intended"
    c = conn(); ts = now_iso()
    c.execute("""INSERT INTO applications(user_id,job_id,status,note,created_at,updated_at)
                 VALUES(?,?,?,?,?,?) ON CONFLICT(user_id,job_id) DO UPDATE SET
                   status=excluded.status,note=excluded.note,
                   created_at=excluded.created_at,updated_at=excluded.updated_at""",
              (uid, job_id, status, note, ts, ts))
    c.commit(); c.close()

def update_application(uid, job_id, status=None, note=None):
    """更新投递状态/备注; 状态受限枚举; 同时刷新 updated_at。"""
    c = conn(); ts = now_iso()
    cur = c.execute("SELECT status,note FROM applications WHERE user_id=? AND job_id=?", (uid, job_id)).fetchone()
    if not cur:
        c.close(); return False
    new_status = status if status in VALID_APP_STATUSES else cur["status"]
    new_note = note if note is not None else cur["note"]
    c.execute("UPDATE applications SET status=?, note=?, updated_at=? WHERE user_id=? AND job_id=?",
              (new_status, new_note, ts, uid, job_id))
    c.commit(); c.close()
    return True

def get_application(uid, job_id):
    c = conn()
    row = c.execute("""SELECT a.job_id,a.status,a.note,a.created_at,a.updated_at,
        COALESCE(o.company,j.company,p.company) AS company,
        COALESCE(o.position,j.position) AS position,
        COALESCE(o.location,j.location,p.location) AS location,
        COALESCE(o.industry,j.industry,p.industry) AS industry,
        COALESCE(j.company_nature,p.company_nature) AS company_nature,
        COALESCE(o.batch,j.batch,p.batch) AS batch,
        CASE WHEN o.opening_id IS NOT NULL THEN 'atomic' ELSE j.record_kind END AS record_kind,
        CASE WHEN o.opening_id IS NOT NULL THEN 'opening' ELSE 'atomic' END AS recommendation_target,
        o.parent_job_id
        FROM applications a
        LEFT JOIN jobs j ON j.job_id=a.job_id
        LEFT JOIN job_openings o ON o.opening_id=a.job_id
        LEFT JOIN jobs p ON p.job_id=o.parent_job_id
        WHERE a.user_id=? AND a.job_id=?""", (uid, job_id)).fetchone()
    c.close()
    return (public_contracts.sanitize_public_subject_fields(dict(row))
            if row else None)

def get_applications(uid, hybrid=False):
    c = conn()
    rows = c.execute(_opportunity_cte(hybrid=hybrid) + """ SELECT
                        a.job_id,a.status,a.note,a.created_at,a.updated_at,
                        visible.source_display_subject AS company,
                        visible.position,visible.location,visible.industry,
                        visible.canonical_enterprise_nature AS enterprise_nature,
                        visible.enterprise_nature_status,
                        CASE WHEN visible.canonical_enterprise_nature IS NULL
                          THEN '企业性质待确认'
                          ELSE visible.canonical_enterprise_nature END AS enterprise_nature_display,
                        visible.canonical_enterprise_nature AS company_nature,
                        visible.batch,visible.record_kind,visible.recommendation_target,
                        visible.parent_job_id,visible.canonical_employer_id,
                        visible.canonical_employer_name,visible.entity_type,
                        visible.recruiting_organization_id,
                        visible.recruiting_organization_name,
                        visible.recruiting_organization_type,
                        visible.job_display_subject,visible.source_display_subject
                        FROM applications a
                        JOIN opportunities visible ON visible.job_id=a.job_id
                        WHERE a.user_id=?
                        ORDER BY a.updated_at DESC, a.created_at DESC""", (uid,)).fetchall()
    c.close()
    return [public_contracts.sanitize_public_subject_fields(dict(r)) for r in rows]

def get_application_status_map(uid):
    """返回 {job_id: status} 供岗位卡片显示投递状态。"""
    c = conn()
    rows = c.execute("SELECT job_id,status FROM applications WHERE user_id=?", (uid,)).fetchall()
    c.close()
    return {r["job_id"]: r["status"] for r in rows}


def get_application_statuses_for_jobs(uid, job_ids):
    """Fetch application state only for the current public page."""
    ids = list(dict.fromkeys(str(job_id) for job_id in job_ids if job_id))
    if not ids:
        return {}
    placeholders = ",".join("?" for _ in ids)
    c = conn()
    rows = c.execute(
        f"SELECT job_id,status FROM applications WHERE user_id=? AND job_id IN ({placeholders})",
        [uid] + ids,
    ).fetchall()
    c.close()
    return {row["job_id"]: row["status"] for row in rows}

# ============ 今日更新 / 每日运行 ============
def get_today_diffs(hybrid=False):
    today = today_str()
    c = conn()
    scope_prefix = ""
    scope_join = ""
    if hybrid:
        scope_prefix = (_opportunity_cte(hybrid=True)
                        + ", public_roots AS (SELECT DISTINCT root_job_id FROM opportunities) ")
        scope_join = " JOIN public_roots visible ON visible.root_job_id=j.job_id"
    rows = c.execute(scope_prefix + """SELECT d.job_id,d.change_type,d.changed_fields,d.at,j.company,j.position,j.location,j.deadline_status
                        FROM job_diff_log d JOIN jobs j ON j.job_id=d.job_id""" + scope_join + """
                        WHERE d.at >= ? ORDER BY d.at DESC LIMIT 100""", (today+"T00:00:00",)).fetchall()
    c.close()
    return [public_contracts.sanitize_public_subject_fields(dict(r)) for r in rows]

def get_latest_daily_run():
    c = conn(); r = c.execute("SELECT * FROM daily_runs ORDER BY run_date DESC LIMIT 1").fetchone(); c.close()
    return dict(r) if r else None

# ============ 审计 ============
def audit(actor_user_id, actor_role, action, target_user_id=None, detail="", ip="",
          connection=None):
    own = connection is None
    c = connection or conn()
    c.execute("""INSERT INTO audit_logs(actor_user_id,actor_role,action,target_user_id,detail,ip,created_at)
                 VALUES(?,?,?,?,?,?,?)""",
              (actor_user_id, actor_role, action, target_user_id, str(detail)[:200], ip, now_iso()))
    if own:
        c.commit()
        c.close()

# ============ 来源状态(每日采集对各来源的成功/失败记录) ============
def set_source_status(source_id, state, detail="", job_count=None, attempt_at=None, success=False,
                       capability=None, snapshot_tag=None, last_successful_snapshot_at=None,
                       connection=None):
    """写入/更新某来源状态; 维护连续失败计数与最近成功时间。
    state 诚实四态: baseline_loaded / live_ok / unavailable / error
    capability: direct / client_sync / unavailable
    """
    own = connection is None
    c = connection or conn(); ts = attempt_at or now_iso()
    last_ok = ts if success else None
    lssa = (last_successful_snapshot_at or ts) if success else None
    c.execute(
        """INSERT INTO source_status(
             source_id,state,capability,detail,last_success_at,last_attempt_at,
             last_successful_snapshot_at,consecutive_failures,job_count,
             snapshot_tag,updated_at)
           VALUES(?,?,COALESCE(?,'client_sync'),?,?,?,?,?,?,?,?)
           ON CONFLICT(source_id) DO UPDATE SET
             state=excluded.state,
             capability=COALESCE(?,source_status.capability),
             detail=excluded.detail,
             last_success_at=CASE WHEN ? THEN excluded.last_success_at
                                  ELSE source_status.last_success_at END,
             last_attempt_at=excluded.last_attempt_at,
             last_successful_snapshot_at=CASE WHEN ?
               THEN excluded.last_successful_snapshot_at
               ELSE source_status.last_successful_snapshot_at END,
             consecutive_failures=CASE WHEN ? THEN 0
               ELSE source_status.consecutive_failures+1 END,
             job_count=COALESCE(?,source_status.job_count),
             snapshot_tag=excluded.snapshot_tag,
             updated_at=excluded.updated_at""",
        (
            source_id, state, capability, detail, last_ok, ts, lssa,
            0 if success else 1, job_count if job_count is not None else 0,
            snapshot_tag, ts,
            capability, bool(success), bool(success), bool(success), job_count,
        ),
    )
    if own:
        c.commit()
        c.close()


def upsert_company_source(source, actor_user_id="system", review_status=None):
    """Create or update one public company source without storing credentials."""
    source = dict(source or {})
    source_id = str(source.get("source_id") or "").strip()
    company_name = str(source.get("company_name") or "").strip()
    domain = company_domain(source.get("company_domain") or source.get("careers_url") or "")
    careers_url = canonical_job_url(source.get("careers_url") or "")
    ats_type = str(source.get("ats_type") or "generic_site").strip().lower()
    tenant_key = str(source.get("tenant_key") or "").strip()
    if not source_id or len(company_name) < 2 or not domain or not careers_url:
        return "invalid", None
    company_id = str(source.get("company_id") or company_key(company_name)).strip()
    ts = now_iso()
    c = conn()
    current = c.execute("SELECT * FROM company_source_registry WHERE source_id=?", (source_id,)).fetchone()
    effective_review = (review_status or source.get("review_status")
                        or (current["review_status"] if current else "verified"))
    if effective_review not in ("pending", "verified", "rejected", "paused"):
        effective_review = "pending"
    values = (
        source_id, company_id, company_name, domain, careers_url, ats_type, tenant_key,
        str(source.get("country") or (current["country"] if current else "") or "").strip(),
        int(source.get("source_priority") or (current["source_priority"] if current else 50) or 50),
        str(source.get("discovery_source") or (current["discovery_source"] if current else "manual")).strip(),
        effective_review, 1 if source.get("sync_enabled", current["sync_enabled"] if current else 1) else 0,
        str(source.get("access_status") or (current["access_status"] if current else "not_checked")),
        str(source.get("health_status") or (current["health_status"] if current else "not_run")),
        str(source.get("health_detail") or (current["health_detail"] if current else "") or "")[:500],
        current["last_success_at"] if current else None,
        current["last_attempt_at"] if current else None,
        int(current["last_job_count"] if current else 0),
        int(current["last_recruitment_count"] if current else 0),
        int(current["last_independent_job_count"] if current else 0),
        int(current["consecutive_failures"] if current else 0),
        current["last_snapshot_tag"] if current else None,
        current["verified_at"] if current else (ts if effective_review == "verified" else None),
        current["verified_by"] if current else (actor_user_id if effective_review == "verified" else None),
        current["created_at"] if current else ts, ts,
    )
    try:
        c.execute("""INSERT INTO company_source_registry(
            source_id,company_id,company_name,company_domain,careers_url,ats_type,tenant_key,
            country,source_priority,discovery_source,review_status,sync_enabled,access_status,
            health_status,health_detail,last_success_at,last_attempt_at,last_job_count,
            last_recruitment_count,last_independent_job_count,consecutive_failures,last_snapshot_tag,
            verified_at,verified_by,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(source_id) DO UPDATE SET
              company_id=excluded.company_id,company_name=excluded.company_name,
              company_domain=excluded.company_domain,careers_url=excluded.careers_url,
              ats_type=excluded.ats_type,tenant_key=excluded.tenant_key,country=excluded.country,
              source_priority=excluded.source_priority,discovery_source=excluded.discovery_source,
              review_status=excluded.review_status,sync_enabled=excluded.sync_enabled,
              access_status=excluded.access_status,health_status=excluded.health_status,
              health_detail=excluded.health_detail,verified_at=COALESCE(excluded.verified_at,company_source_registry.verified_at),
              verified_by=COALESCE(excluded.verified_by,company_source_registry.verified_by),
              updated_at=excluded.updated_at""", values)
    except Exception as exc:
        if not db.is_integrity_error(exc):
            c.close()
            raise
        c.rollback(); c.close()
        return "duplicate", None
    c.commit()
    row = c.execute("SELECT * FROM company_source_registry WHERE source_id=?", (source_id,)).fetchone()
    c.close()
    return "ok", dict(row)


def _company_source_metrics(c, source_id):
    raw = c.execute("""SELECT COUNT(*) AS records,
                              COUNT(DISTINCT NULLIF(TRIM(company),'')) AS companies
                         FROM job_source_records WHERE source_id=?""", (source_id,)).fetchone()
    kinds = c.execute("""SELECT
               SUM(CASE WHEN j.record_kind='atomic' THEN 1 ELSE 0 END) AS atomic_records,
               SUM(CASE WHEN j.record_kind='collection' THEN 1 ELSE 0 END) AS collection_records,
               SUM(CASE WHEN j.record_kind='unresolved' THEN 1 ELSE 0 END) AS unresolved_records
             FROM job_source_records r JOIN jobs j ON j.job_id=r.job_id
             WHERE r.source_id=?""", (source_id,)).fetchone()
    split = c.execute("""SELECT COUNT(*) AS n
                           FROM job_openings o
                           WHERE o.review_status IN ('structured','verified')
                             AND EXISTS (SELECT 1 FROM job_source_records r
                                         WHERE r.source_id=? AND r.job_id=o.parent_job_id)""",
                      (source_id,)).fetchone()[0] or 0
    active = c.execute("""SELECT COUNT(DISTINCT o.job_id) FROM job_source_occurrences o
                           JOIN jobs j ON j.job_id=o.job_id
                           WHERE o.source_id=? AND o.active=1
                             AND (j.record_kind='atomic' OR j.deadline_status IN ('OPEN','CLOSING_SOON','DUE_TODAY','ROLLING','UNKNOWN'))""",
                       (source_id,)).fetchone()[0] or 0
    return {
        "recruitmentRecords": int(raw["records"] or 0),
        "companies": int(raw["companies"] or 0),
        "atomicRecords": int(kinds["atomic_records"] or 0),
        "collectionRecords": int(kinds["collection_records"] or 0),
        "unresolvedRecords": int(kinds["unresolved_records"] or 0),
        "splitOpenings": int(split),
        "visibleRows": int(kinds["atomic_records"] or 0) + int(split),
        "activeVisibleRows": int(active),
    }


def get_company_source_registry_rows(include_pending=False):
    """Return public company-source health plus auditable ingestion counts."""
    c = conn()
    where = "" if include_pending else "WHERE r.review_status IN ('verified','paused')"
    rows = c.execute(f"SELECT r.*,s.state AS source_state,s.detail AS source_detail,"
                     "s.last_success_at AS source_last_success_at,s.last_attempt_at AS source_last_attempt_at,"
                     "s.job_count AS source_job_count,s.consecutive_failures AS source_failures "
                     "FROM company_source_registry r LEFT JOIN source_status s ON s.source_id=r.source_id "
                     f"{where} ORDER BY r.source_priority ASC,r.company_name ASC").fetchall()
    result = []
    for row in rows:
        metrics = _company_source_metrics(c, row["source_id"])
        item = dict(row)
        item.update(metrics)
        item["state"] = item.get("source_state") or item.get("health_status") or "not_run"
        item["detail"] = item.get("source_detail") or item.get("health_detail") or ""
        item["lastSuccessAt"] = item.get("source_last_success_at") or item.get("last_success_at")
        item["lastAttemptAt"] = item.get("source_last_attempt_at") or item.get("last_attempt_at")
        item["jobCount"] = int(item.get("source_job_count") or item["recruitmentRecords"])
        item["consecutiveFailures"] = int(item.get("source_failures") or item.get("consecutive_failures") or 0)
        item["rawRecords"] = item["recruitmentRecords"]
        item["companyCount"] = item["companies"]
        item["independentJobCount"] = int(item.get("last_independent_job_count") or item["visibleRows"])
        result.append(item)
    c.close()
    return result


def record_company_source_sync(source_id, state, recruitment_count, independent_job_count,
                               new_count=0, changed_count=0, closed_count=0,
                               reopened_count=0, snapshot_tag="", error="",
                               trigger_kind="scheduler", adapter_type="", duration_ms=0,
                               attempt_number=1, error_code="", processing_status=""):
    """Persist one source run and update its durable health counters atomically."""
    ts = now_iso()
    c = conn()
    current = c.execute("""SELECT consecutive_failures,source_priority
                           FROM company_source_registry WHERE source_id=?""",
                        (source_id,)).fetchone()
    failure_states = {"error", "quarantined", "retrying"}
    current_failures = int(current["consecutive_failures"] if current else 0)
    failures = 0 if state == "healthy" else (
        current_failures + 1 if state in failure_states else current_failures)
    if not processing_status:
        processing_status = {
            "healthy": "ready",
            "adapter_pending": "waiting_adapter",
            "authorization_required": "waiting_authorization",
            "paused": "paused",
            "quarantined": "quarantined",
            "retrying": "retry_scheduled",
            "error": "retry_scheduled",
        }.get(state, "ready")
    priority = int(current["source_priority"] if current else 50)
    interval_minutes = 60 if priority <= 20 else (180 if priority <= 50 else 360)
    try:
        attempt_number = max(1, int(attempt_number or 1))
        duration_ms = max(0, int(duration_ms or 0))
    except (TypeError, ValueError):
        attempt_number, duration_ms = 1, 0
    retry_after = None
    if state in failure_states:
        retry_minutes = min(360, 5 * (2 ** max(0, min(failures - 1, 6))))
        retry_after = (datetime.datetime.now(TZ) + datetime.timedelta(
            minutes=retry_minutes)).strftime("%Y-%m-%dT%H:%M:%S+08:00")
    next_poll = (datetime.datetime.now(TZ) + datetime.timedelta(
        minutes=interval_minutes)).strftime("%Y-%m-%dT%H:%M:%S+08:00")
    c.execute("""INSERT INTO company_source_sync_runs(
        source_id,run_at,snapshot_tag,state,recruitment_count,independent_job_count,
        new_count,changed_count,closed_count,reopened_count,trigger_kind,adapter_type,
        duration_ms,attempt_number,error)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (source_id, ts, snapshot_tag, state, recruitment_count, independent_job_count,
         new_count, changed_count, closed_count, reopened_count,
         str(trigger_kind or "scheduler")[:40], str(adapter_type or "")[:60],
         duration_ms, attempt_number, str(error or "")[:500]))
    c.execute("""UPDATE company_source_registry
        SET health_status=?,health_detail=?,last_success_at=CASE WHEN ?='healthy' THEN ? ELSE last_success_at END,
            last_attempt_at=?,last_job_count=?,last_recruitment_count=?,last_independent_job_count=?,
            consecutive_failures=?,last_snapshot_tag=?,processing_status=?,next_poll_at=?,
            retry_after_at=?,last_run_duration_ms=?,last_error_code=?,updated_at=?
        WHERE source_id=?""",
        (state, str(error or "")[:500], state, ts, ts, recruitment_count, recruitment_count,
         independent_job_count, failures, snapshot_tag, processing_status, next_poll,
         retry_after, duration_ms, str(error_code or "")[:80] or None, ts, source_id))
    c.commit(); c.close()
    return {"state": state, "closed": int(closed_count), "reopened": int(reopened_count)}


def mark_company_source_processing(source_id, status="syncing"):
    """Expose an in-flight source state without manufacturing a completed run."""
    allowed = {
        "queued", "syncing", "normalizing", "ready", "waiting_adapter",
        "waiting_authorization", "retry_scheduled", "quarantined", "paused",
    }
    if status not in allowed:
        return False
    c = conn()
    changed = c.execute("""UPDATE company_source_registry
                           SET processing_status=?,updated_at=? WHERE source_id=?""",
                        (status, now_iso(), source_id)).rowcount
    c.commit(); c.close()
    return bool(changed)


def list_company_source_sync_runs(source_id="", limit=50):
    c = conn()
    if source_id:
        rows = c.execute("""SELECT * FROM company_source_sync_runs WHERE source_id=?
                            ORDER BY run_at DESC LIMIT ?""", (source_id, max(1, min(int(limit), 200)))).fetchall()
    else:
        rows = c.execute("""SELECT * FROM company_source_sync_runs
                            ORDER BY run_at DESC LIMIT ?""", (max(1, min(int(limit), 200)),)).fetchall()
    c.close()
    return [dict(row) for row in rows]


def upsert_source_discovery_candidate(candidate):
    """Upsert a real discovered source into the pending review pool."""
    candidate = dict(candidate or {})
    domain = company_domain(candidate.get("company_domain") or candidate.get("evidence_url"))
    evidence_url = canonical_job_url(candidate.get("evidence_url") or "")
    if len(str(candidate.get("company_name") or "").strip()) < 2 or not domain or not evidence_url:
        return "invalid", None
    detected = str(candidate.get("detected_ats_type") or "generic_site").strip().lower()
    tenant = str(candidate.get("tenant_key") or "").strip()
    candidate_id = str(candidate.get("candidate_id") or
                        "dc_" + hashlib.sha256((domain + "\0" + detected + "\0" + tenant + "\0" + evidence_url).encode("utf-8")).hexdigest()[:24])
    ts = now_iso()
    c = conn()
    existing = c.execute("""SELECT candidate_id FROM source_discovery_candidates
                            WHERE company_domain=? AND detected_ats_type=? AND COALESCE(tenant_key,'')=? AND evidence_url=?""",
                         (domain, detected, tenant, evidence_url)).fetchone()
    if existing:
        c.execute("""UPDATE source_discovery_candidates
                     SET last_seen_at=?,occurrence_count=occurrence_count+1,
                         confidence=CASE WHEN confidence>=? THEN confidence ELSE ? END,
                         careers_url=COALESCE(NULLIF(? ,''),careers_url),reason=COALESCE(NULLIF(? ,''),reason)
                     WHERE candidate_id=?""",
                  (ts, float(candidate.get("confidence") or 0),
                   float(candidate.get("confidence") or 0), candidate.get("careers_url") or "",
                   str(candidate.get("reason") or "")[:500], existing["candidate_id"]))
        candidate_id = existing["candidate_id"]
    else:
        c.execute("""INSERT INTO source_discovery_candidates(
            candidate_id,company_id,company_name,company_domain,careers_url,detected_ats_type,
            tenant_key,discovery_source,evidence_url,confidence,status,reason,first_seen_at,last_seen_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,'pending',?,?,?)""",
                  (candidate_id, candidate.get("company_id") or company_key(candidate["company_name"]),
                   str(candidate["company_name"]).strip(), domain,
                   canonical_job_url(candidate.get("careers_url") or ""),
                   detected, tenant, str(candidate.get("discovery_source") or "job_apply_url"),
                   evidence_url, float(candidate.get("confidence") or 0),
                   str(candidate.get("reason") or "")[:500], ts, ts))
    company_id = candidate.get("company_id") or company_key(candidate["company_name"])
    c.execute("""INSERT INTO company_source_evidence(
            company_id,company_name,evidence_url,evidence_domain,detected_ats_type,
            tenant_key,discovery_source,confidence,first_seen_at,last_seen_at)
        VALUES(?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(company_id,evidence_url) DO UPDATE SET
            company_name=excluded.company_name,
            evidence_domain=excluded.evidence_domain,
            detected_ats_type=excluded.detected_ats_type,
            tenant_key=excluded.tenant_key,
            discovery_source=excluded.discovery_source,
            confidence=CASE
                WHEN company_source_evidence.confidence>=excluded.confidence
                THEN company_source_evidence.confidence
                ELSE excluded.confidence END,
            last_seen_at=excluded.last_seen_at,
            occurrence_count=company_source_evidence.occurrence_count+1""", (
        company_id, str(candidate["company_name"]).strip(), evidence_url, domain,
        detected, tenant, str(candidate.get("discovery_source") or "job_apply_url"),
        float(candidate.get("confidence") or 0), ts, ts,
    ))
    c.commit()
    row = c.execute("SELECT * FROM source_discovery_candidates WHERE candidate_id=?", (candidate_id,)).fetchone()
    c.close()
    return "ok", dict(row)


def list_source_discovery_candidates(status="", limit=100):
    c = conn()
    if status:
        rows = c.execute("""SELECT * FROM source_discovery_candidates WHERE status=?
                            ORDER BY confidence DESC,last_seen_at DESC LIMIT ?""",
                         (status, max(1, min(int(limit), 500)))).fetchall()
    else:
        rows = c.execute("""SELECT * FROM source_discovery_candidates
                            ORDER BY confidence DESC,last_seen_at DESC LIMIT ?""",
                         (max(1, min(int(limit), 500)),)).fetchall()
    c.close()
    return [dict(row) for row in rows]


def count_source_discovery_candidates(status=""):
    """Return the full review-queue size without applying the UI page limit."""
    c = conn()
    if status:
        row = c.execute(
            "SELECT COUNT(*) AS total,COUNT(DISTINCT company_id) AS companies "
            "FROM source_discovery_candidates WHERE status=?",
            (status,),
        ).fetchone()
    else:
        row = c.execute(
            "SELECT COUNT(*) AS total,COUNT(DISTINCT company_id) AS companies "
            "FROM source_discovery_candidates"
        ).fetchone()
    c.close()
    return {
        "total": int(row["total"] or 0),
        "companies": int(row["companies"] or 0),
    }


def upsert_source_company_leads(source_id, leads):
    """Persist company-level recruitment evidence without creating fake jobs."""
    leads = [dict(lead) for lead in (leads or []) if isinstance(lead, dict)]
    if not leads:
        raise ValueError("empty_company_leads")
    ts = now_iso()
    c = conn()
    existing = {
        row["lead_key"]: dict(row)
        for row in c.execute(
            "SELECT * FROM source_company_leads WHERE source_id=?", (source_id,)
        )
    }
    active_before = sum(int(row.get("active") or 0) for row in existing.values())
    safe_to_deactivate = (
        active_before == 0
        or len(leads) >= max(5, int(active_before * 0.35))
    )
    if safe_to_deactivate:
        c.execute(
            "UPDATE source_company_leads SET active=0 WHERE source_id=?",
            (source_id,),
        )
    new_count = changed_count = 0
    fields = (
        "company", "industry", "company_nature", "batch", "jiebie",
        "apply_url", "apply_instruction", "recruit_status",
    )
    for lead in leads:
        lead_key = str(lead.get("lead_key") or "").strip()
        company = str(lead.get("company") or "").strip()
        if not lead_key or len(company) < 2:
            continue
        old = existing.get(lead_key)
        values = [str(lead.get(field) or "").strip() for field in fields]
        if old is None:
            new_count += 1
        elif any(str(old.get(field) or "") != value
                 for field, value in zip(fields, values)):
            changed_count += 1
        c.execute("""INSERT INTO source_company_leads(
                source_id,lead_key,company,industry,company_nature,batch,jiebie,
                apply_url,apply_instruction,recruit_status,first_seen_at,last_seen_at,active)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,1)
            ON CONFLICT(source_id,lead_key) DO UPDATE SET
                company=excluded.company,industry=excluded.industry,
                company_nature=excluded.company_nature,batch=excluded.batch,
                jiebie=excluded.jiebie,apply_url=excluded.apply_url,
                apply_instruction=excluded.apply_instruction,
                recruit_status=excluded.recruit_status,
                last_seen_at=excluded.last_seen_at,active=1""", (
            source_id, lead_key, *values, ts, ts,
        ))
    c.commit()
    active_after = int(c.execute(
        "SELECT COUNT(*) FROM source_company_leads "
        "WHERE source_id=? AND active=1", (source_id,)
    ).fetchone()[0] or 0)
    c.close()
    for lead in leads:
        apply_url = canonical_job_url(lead.get("apply_url") or "")
        if not apply_url:
            continue
        detected = __import__("source_registry").detect_ats(apply_url)
        upsert_source_discovery_candidate({
            "company_id": company_key(lead.get("company")),
            "company_name": lead.get("company"),
            "company_domain": company_domain(apply_url),
            "careers_url": apply_url,
            "detected_ats_type": detected["ats_type"],
            "tenant_key": detected["tenant_key"],
            "discovery_source": f"company_lead:{source_id}",
            "evidence_url": apply_url,
            "confidence": detected["confidence"],
            "reason": "；".join(detected["evidence"]),
        })
    return {
        "rows": active_after,
        "new": new_count,
        "changed": changed_count,
        "deactivationSuppressed": not safe_to_deactivate,
    }


def refresh_company_source_assets():
    """Materialize every source-backed company without promoting unverified URLs.

    The asset pool is deliberately append-preserving: if an upstream document
    is accidentally cleared, companies missing from the current snapshot are
    marked historical and retained instead of being deleted.
    """
    c = conn()
    companies = c.execute("""WITH source_entities AS (
            SELECT company,'job:' || job_id AS record_key,source_id,
                   first_seen_at,last_seen_at
              FROM job_source_records
            UNION ALL
            SELECT company,'lead:' || lead_key AS record_key,source_id,
                   first_seen_at,last_seen_at
              FROM source_company_leads
        ), name_counts AS (
            SELECT company_key(company) AS company_id,TRIM(company) AS company_name,
                   COUNT(*) AS name_count,MIN(first_seen_at) AS first_seen_at,
                   MAX(last_seen_at) AS last_seen_at
              FROM source_entities
             WHERE TRIM(COALESCE(company,''))<>''
             GROUP BY company_key(company),TRIM(company)
        ), ranked AS (
            SELECT *,ROW_NUMBER() OVER (
                PARTITION BY company_id
                ORDER BY name_count DESC,LENGTH(company_name) DESC,company_name ASC
            ) AS rank_number
              FROM name_counts
        ), metrics AS (
            SELECT company_key(company) AS company_id,
                   COUNT(DISTINCT record_key) AS recruitment_records,
                   COUNT(DISTINCT source_id) AS evidence_source_count,
                   GROUP_CONCAT(DISTINCT source_id) AS evidence_sources,
                   MIN(first_seen_at) AS first_seen_at,
                   MAX(last_seen_at) AS last_seen_at
              FROM source_entities
             WHERE TRIM(COALESCE(company,''))<>''
             GROUP BY company_key(company)
        )
        SELECT ranked.company_id,ranked.company_name,metrics.*
          FROM ranked JOIN metrics USING(company_id)
         WHERE ranked.rank_number=1
         ORDER BY ranked.company_name""").fetchall()

    current_company_ids = {row["company_id"] for row in companies}
    active_rows = c.execute("""SELECT company_id,SUM(n) AS n FROM (
            SELECT company_key(company) AS company_id,COUNT(*) AS n
              FROM jobs
             WHERE TRIM(COALESCE(company,''))<>''
               AND COALESCE(deadline_status,'UNKNOWN') NOT IN ('EXPIRED','OFFICIAL_CLOSED')
             GROUP BY company_key(company)
            UNION ALL
            SELECT company_key(company) AS company_id,COUNT(*) AS n
              FROM source_company_leads
             WHERE active=1 AND TRIM(COALESCE(company,''))<>''
             GROUP BY company_key(company)
        ) GROUP BY company_id""").fetchall()
    active_by_company = {row["company_id"]: int(row["n"] or 0) for row in active_rows}
    visible_rows = c.execute(_company_catalog_cte() + """
        SELECT company_key(company) AS company_id,COUNT(*) AS n
          FROM company_jobs GROUP BY company_key(company)""").fetchall()
    visible_by_company = {row["company_id"]: int(row["n"] or 0) for row in visible_rows}

    candidate_rows = c.execute("""SELECT * FROM company_source_evidence
          ORDER BY company_id ASC,
                   CASE WHEN detected_ats_type<>'generic_site' THEN 0 ELSE 1 END,
                   confidence DESC,occurrence_count DESC,last_seen_at DESC""").fetchall()
    candidates = {}
    candidate_counts = {}
    candidate_urls = {}
    for row in candidate_rows:
        company_id = row["company_id"] or company_key(row["company_name"])
        candidate_counts[company_id] = candidate_counts.get(company_id, 0) + 1
        candidate_urls.setdefault(company_id, set()).add(row["evidence_url"])
        candidates.setdefault(company_id, dict(row))

    registry_rows = c.execute("""SELECT * FROM company_source_registry
          WHERE review_status IN ('verified','paused','pending')
          ORDER BY company_id ASC,
                   CASE review_status WHEN 'verified' THEN 0 WHEN 'paused' THEN 1 ELSE 2 END,
                   sync_enabled DESC,source_priority ASC,updated_at DESC""").fetchall()
    registry = {}
    for row in registry_rows:
        registry.setdefault(row["company_id"], dict(row))

    ts = now_iso()
    c.execute("""UPDATE company_source_assets
                    SET identity_status='historical_preserved',refreshed_at=?
                  WHERE identity_status<>'historical_preserved'""", (ts,))
    for row in companies:
        company_id = row["company_id"]
        display_name, name_reasons, name_ready = company_public_quality.natural_display_name(
            row["company_name"], company_id, (row["company_name"],))
        # Raw source records retain the original text. The derived asset layer
        # stores no '$' marker or internal identifier as a company name.
        asset_name = display_name if name_ready else ""
        identity_status = "source_backed" if name_ready else "pending_identity"
        candidate = candidates.get(company_id, {})
        registered = registry.get(company_id, {})
        evidence_url = (
            registered.get("careers_url") or candidate.get("careers_url")
            or candidate.get("evidence_url") or ""
        )
        evidence_domain = company_domain(
            registered.get("company_domain") or candidate.get("company_domain")
            or evidence_url
        )
        review_status = registered.get("review_status")
        if review_status == "verified":
            official_status = "verified"
        elif review_status == "paused":
            official_status = "paused"
        elif candidate.get("detected_ats_type") not in (None, "", "generic_site"):
            official_status = "ats_candidate"
        elif evidence_url:
            official_status = "link_candidate"
        else:
            official_status = "document_only"
        ats_type = (
            registered.get("ats_type") or candidate.get("detected_ats_type")
            or "unknown"
        )
        evidence_sources = sorted(filter(
            None, str(row["evidence_sources"] or "").split(",")
        ))
        active_count = active_by_company.get(company_id, 0)
        visible_count = visible_by_company.get(company_id, 0)
        c.execute("""INSERT INTO company_source_assets(
                company_id,company_name,identity_status,official_source_status,
                detected_ats_type,tenant_key,best_evidence_url,best_evidence_domain,
                canonical_source_id,evidence_sources,evidence_url_count,candidate_count,
                recruitment_record_count,active_recruitment_count,independent_job_count,
                current_open_job_count,first_seen_at,last_seen_at,refreshed_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(company_id) DO UPDATE SET
                company_name=excluded.company_name,
                identity_status=excluded.identity_status,
                official_source_status=excluded.official_source_status,
                detected_ats_type=excluded.detected_ats_type,
                tenant_key=excluded.tenant_key,
                best_evidence_url=excluded.best_evidence_url,
                best_evidence_domain=excluded.best_evidence_domain,
                canonical_source_id=excluded.canonical_source_id,
                evidence_sources=excluded.evidence_sources,
                evidence_url_count=excluded.evidence_url_count,
                candidate_count=excluded.candidate_count,
                recruitment_record_count=excluded.recruitment_record_count,
                active_recruitment_count=excluded.active_recruitment_count,
                independent_job_count=excluded.independent_job_count,
                current_open_job_count=excluded.current_open_job_count,
                first_seen_at=COALESCE(company_source_assets.first_seen_at,excluded.first_seen_at),
                last_seen_at=excluded.last_seen_at,
                refreshed_at=excluded.refreshed_at""", (
            company_id, asset_name, identity_status, official_status, ats_type,
            registered.get("tenant_key") or candidate.get("tenant_key") or "",
            evidence_url, evidence_domain, registered.get("source_id"),
            json.dumps(evidence_sources, ensure_ascii=False),
            len(candidate_urls.get(company_id, set())),
            candidate_counts.get(company_id, 0),
            int(row["recruitment_records"] or 0), active_count, visible_count,
            visible_count, row["first_seen_at"], row["last_seen_at"], ts,
        ))
    c.commit()
    totals = c.execute("""SELECT COUNT(*) AS total,
            SUM(CASE WHEN identity_status='source_backed' THEN 1 ELSE 0 END) AS current_assets,
            SUM(CASE WHEN official_source_status='verified' THEN 1 ELSE 0 END) AS verified,
            SUM(CASE WHEN official_source_status='ats_candidate' THEN 1 ELSE 0 END) AS ats_candidates,
            SUM(CASE WHEN official_source_status='link_candidate' THEN 1 ELSE 0 END) AS link_candidates,
            SUM(CASE WHEN official_source_status='document_only' THEN 1 ELSE 0 END) AS document_only,
            SUM(CASE WHEN identity_status='historical_preserved' THEN 1 ELSE 0 END) AS historical_preserved
          FROM company_source_assets""").fetchone()
    c.close()
    return {key: int(totals[key] or 0) for key in totals.keys()}


def list_company_source_assets(keyword="", status="", page=1, page_size=100):
    """Return a searchable page of the complete superadmin-only asset pool."""
    page = max(1, int(page or 1))
    page_size = max(20, min(int(page_size or 100), 200))
    where, params = [], []
    keyword = str(keyword or "").strip()
    if keyword:
        term = "%" + keyword + "%"
        where.append("""(company_name LIKE ? OR best_evidence_domain LIKE ?
                         OR best_evidence_url LIKE ? OR detected_ats_type LIKE ?)""")
        params.extend([term, term, term, term])
    allowed_statuses = {
        "verified", "paused", "ats_candidate", "link_candidate",
        "document_only", "historical_preserved",
    }
    if status in allowed_statuses:
        if status == "historical_preserved":
            where.append("identity_status='historical_preserved'")
        else:
            where.append("official_source_status=?")
            params.append(status)
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    c = conn()
    total = int(c.execute(
        "SELECT COUNT(*) FROM company_source_assets" + clause, params
    ).fetchone()[0] or 0)
    rows = c.execute("""SELECT * FROM company_source_assets""" + clause + """
        ORDER BY CASE official_source_status
                   WHEN 'verified' THEN 0 WHEN 'ats_candidate' THEN 1
                   WHEN 'link_candidate' THEN 2 WHEN 'document_only' THEN 3 ELSE 4 END,
                 active_recruitment_count DESC,company_name ASC
        LIMIT ? OFFSET ?""", params + [page_size, (page - 1) * page_size]).fetchall()
    summary = c.execute("""SELECT COUNT(*) AS total,
            SUM(CASE WHEN identity_status='source_backed' THEN 1 ELSE 0 END) AS current_assets,
            SUM(CASE WHEN official_source_status='verified' THEN 1 ELSE 0 END) AS verified,
            SUM(CASE WHEN official_source_status='ats_candidate' THEN 1 ELSE 0 END) AS ats_candidates,
            SUM(CASE WHEN official_source_status='link_candidate' THEN 1 ELSE 0 END) AS link_candidates,
            SUM(CASE WHEN official_source_status='document_only' THEN 1 ELSE 0 END) AS document_only,
            SUM(CASE WHEN identity_status='historical_preserved' THEN 1 ELSE 0 END) AS historical_preserved,
            SUM(CASE WHEN active_recruitment_count>0 THEN 1 ELSE 0 END) AS active_companies,
            SUM(CASE WHEN candidate_count>0 THEN 1 ELSE 0 END) AS with_link_evidence,
            (SELECT COUNT(*) FROM source_discovery_candidates
              WHERE status='pending') AS pending_candidate_evidence,
            (SELECT COUNT(DISTINCT company_id) FROM source_discovery_candidates
              WHERE status='pending') AS pending_candidate_companies
          FROM company_source_assets""").fetchone()
    items = []
    for row in rows:
        item = dict(row)
        try:
            item["evidence_sources"] = json.loads(item.get("evidence_sources") or "[]")
        except (TypeError, ValueError):
            item["evidence_sources"] = []
        items.append(item)
    c.close()
    return {
        "items": items,
        "page": page,
        "pageSize": page_size,
        "total": total,
        "totalPages": max(1, (total + page_size - 1) // page_size),
        "summary": {key: int(summary[key] or 0) for key in summary.keys()},
        "definition": "全部规范化公司实体均已收录到来源监控库；只有官网或 ATS 访问验证成功后才启用自动轮询，表格清空不会删除历史公司资产。",
    }


def review_source_discovery_candidate(candidate_id, actor_user_id, decision):
    if decision not in ("approved", "rejected", "duplicate"):
        return "invalid", None
    c = conn()
    row = c.execute("SELECT * FROM source_discovery_candidates WHERE candidate_id=?", (candidate_id,)).fetchone()
    if not row:
        c.close()
        return "not_found", None
    ts = now_iso()
    c.execute("""UPDATE source_discovery_candidates SET status=?,reviewed_by=?,reviewed_at=?
                 WHERE candidate_id=?""", (decision, actor_user_id, ts, candidate_id))
    c.commit(); c.close()
    if decision == "approved":
        status, source = upsert_company_source({
            "source_id": "company:" + row["candidate_id"],
            "company_id": row["company_id"],
            "company_name": row["company_name"],
            "company_domain": row["company_domain"],
            "careers_url": row["careers_url"] or row["evidence_url"],
            "ats_type": row["detected_ats_type"],
            "tenant_key": row["tenant_key"],
            "discovery_source": row["discovery_source"],
            "review_status": "verified",
        }, actor_user_id=actor_user_id, review_status="verified")
        return status, source
    return "ok", dict(row)

def get_source_statuses():
    c = conn()
    rows = c.execute("SELECT * FROM source_status ORDER BY source_id").fetchall()
    c.close()
    return [dict(r) for r in rows]

def get_source_ingestion_audit():
    """Return one auditable count set for all ten registered document sources.

    The source rows are deliberately kept separate from the public opportunity
    view.  This makes the numbers explainable: ``rawRecords`` is what has been
    normalized into ``job_source_records``; ``recruitmentRecords`` is the
    de-duplicated shared ``jobs`` entity; ``visibleRows`` follows the same
    direct/split/pending-split formula as the public job catalog.  A missing or
    failed source is reported with zero *new* rows but never removes its
    historical source records.
    """
    document_path = os.path.join(config.APP_DIR, "document_sources.json")
    try:
        documents = json.load(open(document_path, "r", encoding="utf-8")).get("sources", [])
    except (OSError, ValueError, TypeError):
        documents = []
    document_by_id = {row.get("id"): row for row in documents if row.get("id")}
    status_by_id = {row["source_id"]: row for row in get_source_statuses()}

    c = conn()
    rows = []
    for source in config.SOURCES:
        sid = source["id"]
        pattern = '%"' + sid + '"%'
        raw = c.execute("""SELECT COUNT(*) AS n,
                COUNT(DISTINCT company_key(company)) AS companies
              FROM (
                SELECT company FROM job_source_records WHERE source_id=?
                UNION ALL
                SELECT company FROM source_company_leads WHERE source_id=?
              )""", (sid, sid)).fetchone()
        lead_count = int(c.execute(
            "SELECT COUNT(*) FROM source_company_leads WHERE source_id=?",
            (sid,),
        ).fetchone()[0] or 0)
        kinds = c.execute(
            """SELECT j.record_kind,COUNT(DISTINCT r.job_id) AS n
               FROM job_source_records r JOIN jobs j ON j.job_id=r.job_id
               WHERE r.source_id=? GROUP BY j.record_kind""", (sid,)).fetchall()
        kind_counts = {row["record_kind"]: int(row["n"] or 0) for row in kinds}
        occurrence = c.execute(
            "SELECT COUNT(*) AS total,SUM(CASE WHEN active=1 THEN 1 ELSE 0 END) AS active "
            "FROM job_source_occurrences WHERE source_id=?", (sid,)).fetchone()
        source_filter = "j.sources LIKE ?"
        # Direct rows and explicit multi-position scope rows are mutually
        # exclusive with accepted child openings.
        direct_sql = f"""SELECT COUNT(*) FROM jobs j
            WHERE {source_filter}
              AND NOT EXISTS (
                SELECT 1 FROM job_openings child
                WHERE child.parent_job_id=j.job_id
                  AND child.review_status IN ('structured','verified')
                  AND TRIM(COALESCE(child.position,''))<>''
              )
              AND (COALESCE(j.position_is_single,is_single_position(j.position))=1
                   OR j.data_quality='verified_public_platform_single_job')"""
        pending_sql = f"""SELECT COUNT(*) FROM jobs j
            WHERE {source_filter}
              AND NOT EXISTS (
                SELECT 1 FROM job_openings child
                WHERE child.parent_job_id=j.job_id
                  AND child.review_status IN ('structured','verified')
                  AND TRIM(COALESCE(child.position,''))<>''
              )
              AND COALESCE(j.position_is_multi_scope,is_explicit_multi_position_scope(j.position))=1"""
        split_sql = f"""SELECT COUNT(*) FROM job_openings o
            JOIN jobs j ON j.job_id=o.parent_job_id
            WHERE {source_filter}
              AND o.review_status IN ('structured','verified')
              AND TRIM(COALESCE(o.position,''))<>''"""
        active_suffix = " AND COALESCE(j.deadline_status,'UNKNOWN') NOT IN ('EXPIRED','OFFICIAL_CLOSED')"
        active_direct_sql = direct_sql + active_suffix
        active_pending_sql = pending_sql + active_suffix
        active_split_sql = f"""SELECT COUNT(*) FROM job_openings o
            JOIN jobs j ON j.job_id=o.parent_job_id
            WHERE {source_filter}
              AND o.review_status IN ('structured','verified')
              AND TRIM(COALESCE(o.position,''))<>''
              AND COALESCE(NULLIF(o.deadline_status,''),j.deadline_status,'UNKNOWN')
                  NOT IN ('EXPIRED','OFFICIAL_CLOSED')"""
        direct = int(c.execute(direct_sql, (pattern,)).fetchone()[0] or 0)
        pending = int(c.execute(pending_sql, (pattern,)).fetchone()[0] or 0)
        split = int(c.execute(split_sql, (pattern,)).fetchone()[0] or 0)
        active_direct = int(c.execute(active_direct_sql, (pattern,)).fetchone()[0] or 0)
        active_pending = int(c.execute(active_pending_sql, (pattern,)).fetchone()[0] or 0)
        active_split = int(c.execute(active_split_sql, (pattern,)).fetchone()[0] or 0)
        status = status_by_id.get(sid, {})
        document = document_by_id.get(sid, {})
        rows.append({
            "sourceId": sid,
            "name": source["name"],
            "provider": document.get("provider") or source.get("kind") or "document",
            "sourceUrl": document.get("url") or "",
            "observedRecordCount": int(document.get("browserObservedRecords") or 0),
            "upstreamClaimedRecords": int(
                (document.get("upstreamClaimedCampusRecords") or 0)
                + (document.get("upstreamClaimedInternshipRecords") or 0)
            ),
            "accessibleScope": document.get("accessibleScope") or "",
            "registered": True,
            "state": status.get("state") or "not_run",
            "detail": status.get("detail") or "尚未运行",
            "rawRecords": int(raw["n"] or 0),
            "companies": int(raw["companies"] or 0),
            "companyLeadRecords": lead_count,
            "recruitmentRecords": int(raw["n"] or 0),
            "atomicRecords": kind_counts.get("atomic", 0),
            "collectionRecords": kind_counts.get("collection", 0),
            "unresolvedRecords": kind_counts.get("unresolved", 0),
            "totalOccurrences": int(occurrence["total"] or 0),
            "activeOccurrences": int(occurrence["active"] or 0),
            "splitOpenings": split,
            "visibleRows": direct + pending + split,
            "activeVisibleRows": active_direct + active_pending + active_split,
            "lastSuccessAt": status.get("last_success_at"),
            "lastAttemptAt": status.get("last_attempt_at"),
            "lastSnapshotAt": status.get("last_successful_snapshot_at"),
            "jobCount": int(status.get("job_count") or 0),
            "consecutiveFailures": int(status.get("consecutive_failures") or 0),
        })
    shared_company_count = int(c.execute(
        """SELECT COUNT(DISTINCT company_key(company)) FROM (
              SELECT company FROM jobs
              UNION ALL
              SELECT company FROM source_company_leads
            ) WHERE TRIM(COALESCE(company,''))<>''""").fetchone()[0] or 0)
    c.close()

    catalog = get_job_catalog_stats()
    return {
        "generatedAt": now_iso(),
        "registeredSources": len(rows),
        "sourcesWithRecords": sum(1 for row in rows if row["rawRecords"] > 0),
        "totals": {
            "rawRecords": sum(row["rawRecords"] for row in rows),
            "companies": shared_company_count,
            "recruitmentRecords": catalog["recruitmentRecords"],
            "directJobs": catalog["directJobs"],
            "splitJobs": catalog["splitJobs"],
            "pendingSplitRows": catalog["pendingSplitRows"],
            "unpublishedRows": catalog["unpublishedRows"],
            "visibleRows": catalog["visibleRows"],
            "activeVisibleRows": catalog.get("activeVisibleRows", catalog["visibleRows"]),
            "sourceRecords": catalog["sourceRecords"],
            "sourceOccurrences": catalog["sourceOccurrences"],
        },
        "sources": rows,
    }

def get_source_management_rows():
    """Superadmin-only source registry with health and reauthorization state."""
    document_path = os.path.join(config.APP_DIR, "document_sources.json")
    try:
        with open(document_path, "r", encoding="utf-8") as handle:
            document_sources = json.load(handle).get("sources", [])
    except (OSError, ValueError, TypeError):
        document_sources = []
    document_by_id = {item.get("id"): item for item in document_sources if item.get("id")}
    status_by_id = {item["source_id"]: item for item in get_source_statuses()}
    c = conn()
    overrides = {row["source_id"]: dict(row) for row in c.execute("SELECT * FROM source_overrides")}
    credentials = {row["provider"]: dict(row) for row in c.execute(
        "SELECT provider,state,granted_at,last_verified_at,expires_at,last_error,updated_at FROM source_credentials")}
    access_checks = {row["source_id"]: dict(row) for row in c.execute(
        "SELECT source_id,state,checked_at,error FROM source_access_checks")}
    source_counts = {
        row["source_id"]: {
            "records": int(row["records"] or 0),
            "companies": int(row["companies"] or 0),
        }
        for row in c.execute(
            """SELECT source_id,
                      COUNT(*) AS records,
                      COUNT(DISTINCT NULLIF(TRIM(company),'')) AS companies
                 FROM job_source_records
                GROUP BY source_id"""
        )
    }
    lead_counts = {
        row["source_id"]: int(row["records"] or 0)
        for row in c.execute(
            """SELECT source_id,COUNT(*) AS records
                 FROM source_company_leads GROUP BY source_id"""
        )
    }
    company_counts = {
        row["source_id"]: int(row["companies"] or 0)
        for row in c.execute(
            """SELECT source_id,COUNT(DISTINCT company_key(company)) AS companies
                 FROM (
                   SELECT source_id,company FROM job_source_records
                   UNION ALL
                   SELECT source_id,company FROM source_company_leads
                 )
                GROUP BY source_id"""
        )
    }
    latest_sessions = {}
    for row in c.execute("""SELECT * FROM source_authorization_sessions
                            ORDER BY created_at DESC"""):
        item = dict(row)
        latest_sessions.setdefault(item["provider"], item)
    c.close()
    registry = []
    for source in config.SOURCES:
        document = document_by_id.get(source["id"], {})
        registry.append({
            "sourceId": source["id"], "name": source["name"],
            "provider": document.get("provider") or source.get("kind") or "document",
            "sourceUrl": document.get("url") or "", "capability": "client_sync",
            "requiresLogin": bool(document.get(
                "requiresLogin", source.get("requires_login", True))),
            "publicBrowserCapture": bool(document.get("publicBrowserCapture", False)),
            "observedRecordCount": int(document.get("browserObservedRecords") or 0),
            "upstreamClaimedRecords": int(
                (document.get("upstreamClaimedCampusRecords") or 0)
                + (document.get("upstreamClaimedInternshipRecords") or 0)
            ),
            "accessibleScope": document.get("accessibleScope") or "",
        })
    for source in config.PUBLIC_SOURCE_CATALOG:
        if source.get("status") != "active":
            continue
        registry.append({
            "sourceId": source["id"], "name": source["name"],
            "provider": source.get("authority") or "public",
            "sourceUrl": source.get("url") or "", "capability": "direct",
            "requiresLogin": False,
        })
    result = []
    seen = set()
    for source in registry:
        if source["sourceId"] in seen:
            continue
        seen.add(source["sourceId"])
        status = status_by_id.get(source["sourceId"], {})
        override = overrides.get(source["sourceId"], {})
        state = status.get("state") or "not_run"
        default_auth = ("healthy" if state == "live_ok" else
                        "reauth_required" if source["requiresLogin"] and state in ("unavailable", "error")
                        else "unknown")
        credential = credentials.get(source["provider"], {})
        latest_session = latest_sessions.get(source["provider"], {})
        active_session = None
        if latest_session.get("status") in ("starting", "awaiting_scan"):
            active_session = {
                "sessionId": latest_session["session_id"],
                "status": latest_session["status"],
                "expiresAt": latest_session["expires_at"],
                "interactionMode": latest_session.get("interaction_mode") or "qr",
            }
        access_check = access_checks.get(source["sourceId"], {})
        source_count = source_counts.get(source["sourceId"], {})
        lead_count = lead_counts.get(source["sourceId"], 0)
        result.append({
            **source,
            "sourceUrl": override.get("source_url") or source["sourceUrl"],
            "enabled": bool(override.get("enabled", 1)),
            "authState": override.get("auth_state") or default_auth,
            "operatorNote": override.get("operator_note") or "",
            "state": state,
            "detail": status.get("detail") or "尚未运行",
            "jobCount": int(status.get("job_count") or 0),
            "recordCount": int(source_count.get("records") or 0) + lead_count,
            "companyCount": company_counts.get(source["sourceId"], 0),
            "companyLeadCount": lead_count,
            "lastSuccessAt": status.get("last_success_at"),
            "lastAttemptAt": status.get("last_attempt_at"),
            "lastSnapshotAt": status.get("last_successful_snapshot_at"),
            "consecutiveFailures": int(status.get("consecutive_failures") or 0),
            "updatedAt": override.get("updated_at") or status.get("updated_at"),
            "providerCredentialState": credential.get("state") or "not_configured",
            "providerGrantedAt": credential.get("granted_at"),
            "providerLastVerifiedAt": credential.get("last_verified_at"),
            "providerCredentialExpiresAt": credential.get("expires_at"),
            "providerCredentialError": credential.get("last_error") or "",
            "accessState": access_check.get("state") or "not_checked",
            "accessCheckedAt": access_check.get("checked_at"),
            "accessError": access_check.get("error") or "",
            "authorizationScopeCount": sum(
                1 for candidate in registry if candidate["provider"] == source["provider"]
            ),
            "activeAuthorization": active_session,
            "canAuthorize": bool(source["requiresLogin"]),
        })
    return sorted(result, key=lambda item: (item["capability"] != "client_sync", item["name"]))

def create_source_authorization_session(source_id, actor_user_id, ttl_minutes=10):
    """Create one short-lived cloud-browser authorization session.

    The database stores lifecycle metadata only.  Browser cookies/storage are
    encrypted by source_authorization.py before a credential record is written.
    """
    source = next((row for row in get_source_management_rows()
                   if row["sourceId"] == source_id), None)
    if not source:
        return "not_found", None
    if not source.get("requiresLogin"):
        return "not_required", None
    now = datetime.datetime.now(TZ)
    expires = now + datetime.timedelta(minutes=max(3, min(int(ttl_minutes), 20)))
    session_id = "sa_" + secrets.token_urlsafe(24)
    c = conn()
    c.execute("""UPDATE source_authorization_sessions
                 SET status='cancelled',last_error='superseded',updated_at=?
                 WHERE provider=? AND status IN ('starting','awaiting_scan')""",
              (now_iso(), source["provider"]))
    c.execute("""INSERT INTO source_authorization_sessions(
        session_id,source_id,provider,status,authorization_url,started_by,
        created_at,expires_at,updated_at)
        VALUES(?,?,?,?,?,?,?,?,?)""", (
            session_id, source_id, source["provider"], "starting",
            source["sourceUrl"], actor_user_id, now_iso(),
            expires.strftime("%Y-%m-%dT%H:%M:%S+08:00"), now_iso(),
        ))
    c.commit(); c.close()
    return "ok", get_source_authorization_session(session_id)

def get_source_authorization_session(session_id):
    c = conn()
    row = c.execute("SELECT * FROM source_authorization_sessions WHERE session_id=?",
                    (session_id,)).fetchone()
    c.close()
    if not row:
        return None
    item = dict(row)
    # Never expose worker process metadata in the API response.
    item.pop("worker_pid", None)
    return {
        "sessionId": item["session_id"],
        "sourceId": item["source_id"],
        "provider": item["provider"],
        "status": item["status"],
        "authorizationUrl": item["authorization_url"],
        "createdAt": item["created_at"],
        "expiresAt": item["expires_at"],
        "completedAt": item.get("completed_at"),
        "lastError": item.get("last_error") or "",
        "interactionMode": item.get("interaction_mode") or "qr",
        "screenshotAvailable": source_authorization_screenshot_exists(session_id),
    }

def source_authorization_screenshot_exists(session_id):
    safe_id = re.sub(r"[^A-Za-z0-9_-]", "", str(session_id or ""))
    return bool(safe_id and os.path.isfile(os.path.join(
        config.DATA_DIR, "source-auth", "sessions", safe_id + ".png")))

def set_source_authorization_worker(session_id, worker_pid):
    c = conn()
    c.execute("""UPDATE source_authorization_sessions SET worker_pid=?,updated_at=?
                 WHERE session_id=?""", (int(worker_pid or 0), now_iso(), session_id))
    c.commit(); c.close()

def set_source_authorization_interaction(session_id, interaction_mode):
    if interaction_mode not in ("qr", "feishu_sms"):
        raise ValueError("invalid interaction mode")
    c = conn()
    c.execute("""UPDATE source_authorization_sessions
                 SET interaction_mode=?,updated_at=? WHERE session_id=?""",
              (interaction_mode, now_iso(), session_id))
    c.commit(); c.close()
    return get_source_authorization_session(session_id)

def set_source_access_check(source_id, success, error=""):
    state = "accessible" if success else (
        "login_required" if str(error or "").startswith("login_required") else "error")
    c = conn()
    c.execute("""INSERT INTO source_access_checks(source_id,state,checked_at,error)
                 VALUES(?,?,?,?)
                 ON CONFLICT(source_id) DO UPDATE SET
                   state=excluded.state,checked_at=excluded.checked_at,error=excluded.error""",
              (source_id, state, now_iso(), str(error or "")[:500]))
    c.commit(); c.close()

def update_source_authorization_session(session_id, status, last_error="", completed=False):
    if status not in ("starting", "awaiting_scan", "authorized", "failed", "expired", "cancelled"):
        raise ValueError("invalid authorization status")
    c = conn()
    c.execute("""UPDATE source_authorization_sessions
                 SET status=?,last_error=?,completed_at=CASE WHEN ? THEN ? ELSE completed_at END,
                     updated_at=? WHERE session_id=?""",
              (status, str(last_error or "")[:500], bool(completed),
               now_iso(), now_iso(), session_id))
    c.commit(); c.close()
    return get_source_authorization_session(session_id)

def save_source_provider_credential(provider, encrypted_state_path, key_fingerprint,
                                    actor_user_id, expires_at=None):
    """Register encrypted browser state without returning its path or contents."""
    ts = now_iso()
    c = conn()
    c.execute("""INSERT INTO source_credentials(
        provider,encrypted_state_path,key_fingerprint,state,granted_by,granted_at,
        last_verified_at,expires_at,last_error,updated_at)
        VALUES(?,?,?,'healthy',?,?,?,?,'',?)
        ON CONFLICT(provider) DO UPDATE SET
          encrypted_state_path=excluded.encrypted_state_path,
          key_fingerprint=excluded.key_fingerprint,
          state='healthy',granted_by=excluded.granted_by,granted_at=excluded.granted_at,
          last_verified_at=excluded.last_verified_at,expires_at=excluded.expires_at,
          last_error='',updated_at=excluded.updated_at""", (
            provider, encrypted_state_path, key_fingerprint, actor_user_id,
            ts, ts, expires_at, ts,
        ))
    c.execute("""UPDATE source_overrides SET auth_state='healthy',updated_by=?,updated_at=?
                 WHERE source_id IN (
                   SELECT source_id FROM source_authorization_sessions WHERE provider=?
                 )""", (actor_user_id, ts, provider))
    c.commit(); c.close()

def get_source_provider_credential(provider, include_secret_path=False):
    c = conn()
    row = c.execute("SELECT * FROM source_credentials WHERE provider=?", (provider,)).fetchone()
    c.close()
    if not row:
        return None
    item = dict(row)
    if not include_secret_path:
        item.pop("encrypted_state_path", None)
        item.pop("key_fingerprint", None)
        item.pop("granted_by", None)
    return item

def verify_source_provider_credential(provider, success, error=""):
    ts = now_iso()
    c = conn()
    c.execute("""UPDATE source_credentials SET state=?,last_verified_at=?,
                 last_error=?,updated_at=? WHERE provider=?""",
              ("healthy" if success else "reauth_required", ts,
               str(error or "")[:500], ts, provider))
    c.commit(); c.close()

def revoke_source_provider_credential(provider, actor_user_id):
    c = conn()
    row = c.execute("SELECT encrypted_state_path FROM source_credentials WHERE provider=?",
                    (provider,)).fetchone()
    c.execute("""UPDATE source_credentials SET state='revoked',last_error='revoked_by_superadmin',
                 updated_at=? WHERE provider=?""", (now_iso(), provider))
    c.commit(); c.close()
    store_path = row["encrypted_state_path"] if row else ""
    if store_path and os.path.isfile(store_path):
        try:
            os.unlink(store_path)
        except OSError:
            pass
    audit(actor_user_id, "superadmin", "source_provider_authorization_revoked",
          detail=f"provider={provider}")
    return bool(row)

def canonical_source_url(value):
    """Normalize source identity without merging distinct Feishu tables/views."""
    try:
        parsed = urllib.parse.urlsplit(str(value or "").strip())
    except ValueError:
        return ""
    host = (parsed.hostname or "").lower()
    path = re.sub(r"/+", "/", parsed.path or "/").rstrip("/") or "/"
    query = urllib.parse.parse_qs(parsed.query, keep_blank_values=False)
    identity_query = {}
    if host.endswith("feishu.cn"):
        for key in ("table", "view"):
            if query.get(key):
                identity_query[key] = query[key][0]
    return urllib.parse.urlunsplit((
        "https" if parsed.scheme else "", host, path,
        urllib.parse.urlencode(identity_query), "",
    ))


def update_source_override(source_id, actor_user_id, source_url=None, enabled=None,
                           auth_state=None, operator_note=None):
    management_rows = get_source_management_rows()
    known = {row["sourceId"] for row in management_rows}
    if source_id not in known:
        return "not_found", None
    if auth_state is not None and auth_state not in ("healthy", "reauth_required", "invalid", "unknown"):
        return "invalid_auth_state", None
    source_url = str(source_url or "").strip() if source_url is not None else None
    if source_url and not re.match(r"^https://", source_url, re.I):
        return "invalid_url", None
    normalized = canonical_source_url(source_url)
    if normalized:
        duplicate = next((
            row for row in management_rows
            if row["sourceId"] != source_id
            and canonical_source_url(row.get("sourceUrl")) == normalized
        ), None)
        if duplicate:
            return "duplicate_url", None
    c = conn()
    current = c.execute("SELECT * FROM source_overrides WHERE source_id=?", (source_id,)).fetchone()
    values = {
        "source_url": source_url if source_url is not None else (current["source_url"] if current else None),
        "enabled": (1 if enabled else 0) if enabled is not None else (current["enabled"] if current else 1),
        "auth_state": auth_state if auth_state is not None else (current["auth_state"] if current else "unknown"),
        "operator_note": str(operator_note or "")[:500] if operator_note is not None else
                         (current["operator_note"] if current else ""),
    }
    ts = now_iso()
    c.execute("""INSERT INTO source_overrides(source_id,source_url,enabled,auth_state,operator_note,updated_by,updated_at)
        VALUES(?,?,?,?,?,?,?) ON CONFLICT(source_id) DO UPDATE SET source_url=excluded.source_url,
        enabled=excluded.enabled,auth_state=excluded.auth_state,operator_note=excluded.operator_note,
        updated_by=excluded.updated_by,updated_at=excluded.updated_at""",
        (source_id, values["source_url"], values["enabled"], values["auth_state"],
         values["operator_note"], actor_user_id, ts))
    c.commit(); c.close()
    item = next(row for row in get_source_management_rows() if row["sourceId"] == source_id)
    return "ok", item

def set_source_baseline(source_id, job_count, capability="client_sync",
                        connection=None):
    """标记来源为静态基线已载入状态: state=baseline_loaded, 不填充 last_success_at,
    不显示「今日采集成功」(验收 #一.2)。"""
    own = connection is None
    c = connection or conn()
    ts = now_iso()
    try:
        cur = c.execute("SELECT * FROM source_status WHERE source_id=?", (source_id,)).fetchone()
        if cur is None:
            c.execute("""INSERT INTO source_status(source_id,state,capability,detail,last_success_at,last_attempt_at,
                         last_successful_snapshot_at,consecutive_failures,job_count,snapshot_tag,updated_at)
                         VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                      (source_id, "baseline_loaded", capability, f"静态基线导入 {job_count} 条", None, ts, None, 0,
                       job_count, "baseline", ts))
        else:
            c.execute("""UPDATE source_status SET state=?,capability=?,detail=?,last_success_at=NULL,last_attempt_at=?,
                         consecutive_failures=0,job_count=?,snapshot_tag=?,updated_at=? WHERE source_id=?""",
                      ("baseline_loaded", capability, f"静态基线导入 {job_count} 条", ts, job_count, "baseline", ts, source_id))
        if own:
            c.commit()
    except Exception:
        if own:
            c.rollback()
        raise
    finally:
        if own:
            c.close()

# ============ 来源级出现轨迹(单来源消失不关岗, 多来源联合才可关闭) ============
def upsert_source_occurrence(source_id, source_job_key, job_id,
                             snapshot_at=None, connection=None):
    """记录/更新某来源内某岗位的出现。active=1 表示本轮快照仍可见。"""
    own = connection is None
    c = connection or conn()
    ts = snapshot_at or now_iso()
    cur = c.execute("SELECT * FROM job_source_occurrences WHERE source_id=? AND source_job_key=?",
                    (source_id, source_job_key)).fetchone()
    if cur is None:
        c.execute("""INSERT INTO job_source_occurrences(source_id,source_job_key,job_id,first_seen_at,last_seen_at,last_successful_snapshot_at,active)
                     VALUES(?,?,?,?,?,?,1)""", (source_id, source_job_key, job_id, ts, ts, ts))
    else:
        c.execute("""UPDATE job_source_occurrences SET job_id=?, last_seen_at=?, last_successful_snapshot_at=?, active=1
                     WHERE source_id=? AND source_job_key=?""",
                  (job_id, ts, ts, source_id, source_job_key))
    # A reappearing source row starts a fresh absence window. Keep this reset
    # in the same transaction as the active upsert so a retry cannot leave a
    # stale streak attached to an active occurrence.
    c.execute("""UPDATE source_job_absence_streaks
                    SET consecutive_complete_absences=0,
                        last_complete_snapshot_id=NULL,
                        updated_at=?
                  WHERE source_id=? AND source_job_key=?""",
              (ts, source_id, source_job_key))
    if own:
        c.commit()
        c.close()


def stable_occurrence_key(source_id, canonical_job_id, source_job=None):
    """Use the legacy key unless the source explicitly identifies a reopening."""
    base = f"{source_id}:{canonical_job_id}"
    source_job = source_job or {}
    reopening = _identity_text(
        source_job.get("source_occurrence_id")
        or source_job.get("reopening_id")
        or source_job.get("reopened_at"), remove_whitespace=True)
    if not reopening:
        return base
    suffix = hashlib.sha256(reopening.encode("utf-8")).hexdigest()[:16]
    return f"{base}:occ:{suffix}"

def deactivate_source_occurrences(source_id, still_active_keys):
    """将本轮快照中未出现的来源岗位标记为 active=0(消失)。绝不关岗, 仅记录轨迹。"""
    c = conn()
    rows = c.execute("SELECT source_job_key FROM job_source_occurrences WHERE source_id=?", (source_id,)).fetchall()
    gone = [r["source_job_key"] for r in rows if r["source_job_key"] not in still_active_keys]
    for k in gone:
        c.execute("UPDATE job_source_occurrences SET active=0 WHERE source_id=? AND source_job_key=?", (source_id, k))
    c.commit(); c.close()
    return gone


def reconcile_source_occurrence_absences(source_id, still_active_keys,
                                          snapshot_id="", threshold=None,
                                          connection=None):
    """Advance auditable absence streaks without closing canonical jobs.

    The caller must already have proved that the snapshot is complete, healthy
    and allowed to use absence-as-inactive semantics.  This function only owns
    the consecutive-miss lifecycle and remains safe to retry for a snapshot ID.
    """
    threshold = max(2, int(threshold or config.SOURCE_CLOSE_MISSING_SUCCESSES))
    keys = set(still_active_keys or [])
    own = connection is None
    c = connection or conn(); ts = now_iso()
    try:
        rows = c.execute(
            """SELECT source_job_key,job_id FROM job_source_occurrences
                WHERE source_id=? AND active=1""", (source_id,)).fetchall()
        for active_key in keys:
            c.execute(
                """INSERT INTO source_job_absence_streaks(
                     source_id,source_job_key,consecutive_complete_absences,
                     last_complete_snapshot_id,updated_at)
                   VALUES(?,?,0,?,?)
                   ON CONFLICT(source_id,source_job_key) DO UPDATE SET
                     consecutive_complete_absences=0,
                     last_complete_snapshot_id=excluded.last_complete_snapshot_id,
                     updated_at=excluded.updated_at""",
                (source_id, active_key, snapshot_id or None, ts))
        deactivated, pending = [], 0
        for row in rows:
            source_job_key = row["source_job_key"]
            if source_job_key in keys:
                continue
            current = c.execute(
                """SELECT consecutive_complete_absences,last_complete_snapshot_id
                    FROM source_job_absence_streaks
                    WHERE source_id=? AND source_job_key=?""",
                (source_id, source_job_key)).fetchone()
            if (snapshot_id and current
                    and current["last_complete_snapshot_id"] == snapshot_id):
                streak = int(current["consecutive_complete_absences"] or 0)
            else:
                streak = int(current["consecutive_complete_absences"] if current else 0) + 1
                c.execute(
                    """INSERT INTO source_job_absence_streaks(
                         source_id,source_job_key,canonical_job_id,
                         consecutive_complete_absences,last_complete_snapshot_id,updated_at)
                       VALUES(?,?,?,?,?,?)
                       ON CONFLICT(source_id,source_job_key) DO UPDATE SET
                         canonical_job_id=excluded.canonical_job_id,
                         consecutive_complete_absences=excluded.consecutive_complete_absences,
                         last_complete_snapshot_id=excluded.last_complete_snapshot_id,
                         updated_at=excluded.updated_at""",
                    (source_id, source_job_key, row["job_id"], streak,
                     snapshot_id or None, ts))
            if streak < threshold:
                pending += 1
                continue
            c.execute(
                """UPDATE job_source_occurrences SET active=0
                    WHERE source_id=? AND source_job_key=?""",
                (source_id, source_job_key))
            deactivated.append(source_job_key)
        if own:
            c.commit()
        return {"deactivated": deactivated, "pending": pending,
                "threshold": threshold}
    except Exception:
        if own:
            c.rollback()
        raise
    finally:
        if own:
            c.close()


def reconcile_company_source_occurrences(source_id, still_active_keys,
                                         sync_outcome=None, snapshot_id="",
                                         company_id=None):
    """Reconcile a verified public snapshot with quarantine protection.

    Empty, partial or sharply reduced snapshots never close jobs. Only a
    COMPLETE_SUCCESS for an OFFICIAL_PRIMARY company can advance an absence
    streak, and a configurable number of consecutive complete absences is
    required before closure.
    """
    c = conn()
    try:
        previous = c.execute(
            "SELECT COUNT(*) FROM job_source_occurrences WHERE source_id=? AND active=1",
            (source_id,),
        ).fetchone()[0] or 0
        keys = set(still_active_keys or [])
        if sync_outcome != "COMPLETE_SUCCESS":
            return {"state": "failure_protected", "gone": 0, "closed": 0}
        if previous and (
                not keys
                or (previous >= 3
                    and len(keys) < previous * (1.0 - config.SOURCE_DROP_REVIEW_RATIO))):
            return {"state": "quarantined", "gone": 0, "closed": 0}
        registry = c.execute(
            "SELECT company_id FROM company_source_registry WHERE source_id=?",
            (source_id,),
        ).fetchone()
        company_id = company_id or (registry["company_id"] if registry else "")
        migration = c.execute(
            "SELECT migration_state FROM company_source_migrations WHERE company_id=?",
            (company_id,),
        ).fetchone()
        if not migration or migration["migration_state"] != "OFFICIAL_PRIMARY":
            return {"state": "shadow_protected", "gone": 0, "closed": 0}
        rows = c.execute(
            "SELECT source_job_key,job_id FROM job_source_occurrences WHERE source_id=? AND active=1",
            (source_id,),
        ).fetchall()
        gone = [row for row in rows if row["source_job_key"] not in keys]
        for active_key in keys:
            c.execute(
                """INSERT INTO source_job_absence_streaks(
                     source_id,source_job_key,consecutive_complete_absences,
                     last_complete_snapshot_id,updated_at)
                   VALUES(?,?,0,?,?)
                   ON CONFLICT(source_id,source_job_key) DO UPDATE SET
                     consecutive_complete_absences=0,
                     last_complete_snapshot_id=excluded.last_complete_snapshot_id,
                     updated_at=excluded.updated_at""",
                (source_id, active_key, snapshot_id or None, now_iso()),
            )
        closed = reopened = 0
        ts = now_iso()
        for row in gone:
            current_streak = c.execute(
                """SELECT consecutive_complete_absences
                     FROM source_job_absence_streaks
                    WHERE source_id=? AND source_job_key=?""",
                (source_id, row["source_job_key"]),
            ).fetchone()
            streak = int(current_streak["consecutive_complete_absences"]
                         if current_streak else 0) + 1
            c.execute(
                """INSERT INTO source_job_absence_streaks(
                     source_id,source_job_key,canonical_job_id,
                     consecutive_complete_absences,last_complete_snapshot_id,updated_at)
                   VALUES(?,?,?,?,?,?)
                   ON CONFLICT(source_id,source_job_key) DO UPDATE SET
                     canonical_job_id=excluded.canonical_job_id,
                     consecutive_complete_absences=excluded.consecutive_complete_absences,
                     last_complete_snapshot_id=excluded.last_complete_snapshot_id,
                     updated_at=excluded.updated_at""",
                (source_id, row["source_job_key"], row["job_id"], streak,
                 snapshot_id or None, ts),
            )
            if streak < config.SOURCE_CLOSE_MISSING_SUCCESSES:
                continue
            c.execute(
                """UPDATE job_source_occurrences SET active=0
                   WHERE source_id=? AND source_job_key=?""",
                (source_id, row["source_job_key"]))
            cursor = c.execute(
                """UPDATE jobs SET deadline_status='OFFICIAL_CLOSED',days_left=0,
                   recruit_status='已下线',last_change_at=?,job_version=job_version+1
                   WHERE job_id=? AND deadline_status NOT IN ('OFFICIAL_CLOSED','CLOSED')""",
                (ts, row["job_id"]))
            if cursor.rowcount:
                closed += 1
        c.commit()
        return {
            "state": "healthy", "gone": len(gone), "closed": closed,
            "reopened": reopened,
        }
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()

def count_source_occurrences(source_id, active=None, connection=None):
    """统计某来源出现轨迹条数。active=None 全部; True 仅 active=1; False 仅 active=0。"""
    own = connection is None
    c = connection or conn()
    if active is None:
        n = c.execute("SELECT COUNT(*) FROM job_source_occurrences WHERE source_id=?", (source_id,)).fetchone()[0]
    else:
        n = c.execute("SELECT COUNT(*) FROM job_source_occurrences WHERE source_id=? AND active=?",
                      (source_id, 1 if active else 0)).fetchone()[0]
    if own:
        c.close()
    return n

def get_source_occurrences(source_id=None, job_id=None):
    c = conn()
    if source_id:
        rows = c.execute("SELECT * FROM job_source_occurrences WHERE source_id=? ORDER BY last_seen_at DESC", (source_id,)).fetchall()
    elif job_id:
        rows = c.execute("SELECT * FROM job_source_occurrences WHERE job_id=?", (job_id,)).fetchall()
    else:
        rows = c.execute("SELECT * FROM job_source_occurrences ORDER BY source_id, last_seen_at DESC").fetchall()
    c.close()
    return [dict(r) for r in rows]

def record_daily_run(new_n, changed_n, scored_users, mode, detail=None):
    """覆盖式写入今日运行记录(保留历史可查)。"""
    c = conn(); today = today_str(); ts = now_iso()
    c.execute("""INSERT INTO daily_runs(run_date,collected_at,new_jobs,changed_jobs,scored_users,mode,detail)
                 VALUES(?,?,?,?,?,?,?) ON CONFLICT(run_date) DO UPDATE SET
                   collected_at=excluded.collected_at,new_jobs=excluded.new_jobs,
                   changed_jobs=excluded.changed_jobs,scored_users=excluded.scored_users,
                   mode=excluded.mode,detail=excluded.detail""",
              (today, ts, new_n, changed_n, scored_users, mode, json.dumps(detail or {}, ensure_ascii=False)))
    c.commit(); c.close()

# ============ 健康(读写探针) ============
def health_check_rw():
    """验证 SQLite 可读写: 写入/读取 system_meta 探针。返回 (ok, detail)。"""
    try:
        c = conn(); ts = now_iso()
        c.execute("""INSERT INTO system_meta(key,value) VALUES('health_ping',?)
                     ON CONFLICT(key) DO UPDATE SET value=excluded.value""", (ts,))
        row = c.execute("SELECT value FROM system_meta WHERE key='health_ping'").fetchone()
        c.commit(); c.close()
        return (row is not None and row["value"] == ts), {"ping": row["value"] if row else None}
    except Exception as e:
        return False, {"error": str(e)}
