# -*- coding: utf-8 -*-
"""job-radar-beta v4 · SQLite 数据访问层(单文件库, 无外部依赖)。

所有跨用户查询强制绑定调用方 user_id, 不信任前端传入的 user 字段。
"""
import sqlite3, json, os, re, hashlib, secrets, datetime, base64, binascii, io, zipfile, urllib.parse
import xml.etree.ElementTree as ET

import config
import opening_ai
import opening_normalization

TZ = datetime.timezone(datetime.timedelta(hours=8))
DB_PATH = config.DB_PATH

def now_iso():
    return datetime.datetime.now(TZ).strftime("%Y-%m-%dT%H:%M:%S+08:00")

def today_str():
    return datetime.datetime.now(TZ).strftime("%Y-%m-%d")

def _norm_ws(s):
    """归一化文本用于「变化比对」: 去除全部空白(与 canonical.norm_* 口径一致)。
    仅用于 upsert_job 的 diff 比较, 不影响存储的原始可读文本, 避免同一岗位跨来源
    仅有空格差异(如 '电力电子 电气工程' vs '电力电子电气工程')被误判 changed(验收 #四)。"""
    return re.sub(r"\s+", "", str(s if s is not None else ""))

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
    c = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.create_function("is_single_position", 1,
                      lambda value: 1 if opening_normalization.is_single_position(value) else 0)
    c.create_function("is_explicit_multi_position_scope", 1,
                      lambda value: 1 if opening_normalization.is_explicit_multi_position_scope(value) else 0)
    c.create_function("company_key", 1, company_key)
    c.execute("PRAGMA foreign_keys=ON")
    # 注: 不使用 WAL 模式 —— 本环境(WAL 跨连接可见性异常)下改为默认 rollback journal,
    # 保证一个连接 commit 后, 其他连接(如上传端点线程 / sync-cron 子进程)立即可见(防重放 nonce 等)。
    c.execute("PRAGMA busy_timeout=15000")
    return c

def init_db():
    """建表(若不存在) + 版本标记 + 数据目录与子目录确保存在。"""
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    for d in (config.BACKUP_DIR, config.UPLOAD_DIR, config.REPORTS_DIR, config.LOGS_DIR):
        os.makedirs(d, exist_ok=True)
    c = conn()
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
    for col, ctype in (("deadline_raw", "TEXT"), ("deadline_evidence", "TEXT"),
                       ("recruit_status", "TEXT"), ("job_collection", "INTEGER DEFAULT 0"),
                       ("record_kind", "TEXT DEFAULT 'unresolved'"),
                       ("apply_instruction", "TEXT"), ("company_nature", "TEXT"),
                       ("company_nature_basis", "TEXT"), ("industry_basis", "TEXT")):
        try:
            c.execute(f"ALTER TABLE jobs ADD COLUMN {col} {ctype}")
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
    c.execute("INSERT OR REPLACE INTO system_meta(key,value) VALUES('schema_version','8')")
    c.execute("INSERT OR IGNORE INTO system_meta(key,value) VALUES('deploy_kind',?)", (config.DEPLOY_KIND,))
    c.execute("INSERT OR IGNORE INTO system_meta(key,value) VALUES('model_version',?)", (config.MODEL_VERSION,))
    c.commit(); c.close()

def set_meta(key, value):
    c = conn()
    c.execute("INSERT OR REPLACE INTO system_meta(key,value) VALUES(?,?)", (key, str(value)))
    c.commit(); c.close()

def get_meta(key, default=None):
    c = conn()
    r = c.execute("SELECT value FROM system_meta WHERE key=?", (key,)).fetchone()
    c.close()
    return r["value"] if r else default

# ============ 截止日期重算(每日 / 导入时) ============
# 滚动招聘证据关键字: 仅当来源原始文本命中其中之一, 才将「无明确日期」判为 ROLLING(验收 #三.2)。
# 覆盖要求明示的「长期有效/招满即止/滚动招聘」及其明确等价变体(招满为止/招满即停/招满既止 均意为「招满即止」)。
ROLLING_EVIDENCE = ["长期有效", "招满即止", "招满为止", "招满即停", "招满既止", "滚动招聘", "长期招聘", "常年招聘", "长期开放", "无固定截止"]

def detect_rolling_evidence(text):
    """从来源原始截止文本中探测滚动招聘证据; 命中返回关键字, 否则返回空串。"""
    if not text:
        return ""
    t = str(text)
    for kw in ROLLING_EVIDENCE:
        if kw in t:
            return kw
    return ""

def classify_deadline(deadline_at, deadline_raw=None, deadline_evidence=None, ref_date=None):
    """根据 deadline_at / 来源原始文本 重新计算状态与剩余天数。

    返回 (status, days_left)。状态语义(验收 #三):
      已截止(EXPIRED) / 今日截止(DUE_TODAY) / 3天内截止(CLOSING_SOON) /
      正常开放(OPEN) / 长期有效(ROLLING, 仅当来源文本有滚动证据) / 截止未知(UNKNOWN)
    关键修正(验收 #三.1/#三.2/#三.3):
      * deadline_at 空, 不再一律判 ROLLING;
      * 仅当 deadline_raw/deadline_evidence 命中「长期有效/招满即止/滚动招聘」等 → ROLLING;
      * 无日期且无滚动证据 → UNKNOWN(诚实未知, 不并入 ROLLING)。
    """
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
    rows = c.execute("SELECT job_id,deadline_at,deadline_raw,deadline_evidence FROM jobs").fetchall()
    n = 0
    for r in rows:
        st, dl = classify_deadline(r["deadline_at"], r["deadline_raw"], r["deadline_evidence"])
        c.execute("UPDATE jobs SET deadline_status=?, days_left=? WHERE job_id=?",
                  (st, dl, r["job_id"]))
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
    evidence = json.dumps(candidate["evidence"], ensure_ascii=False)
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
    except sqlite3.IntegrityError:
        c.close(); return "duplicate", None
    c.execute("""INSERT INTO opening_review_logs(opening_id,parent_job_id,actor_user_id,old_status,
        new_status,changed_fields,reviewed_at) VALUES(?,?,?,?,?,?,?)""",
        (opening_id, current["parent_job_id"], actor_user_id, current["review_status"], new_status,
         json.dumps(allowed, ensure_ascii=False), ts))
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


def get_job_opportunity_target(job_id):
    """返回直接单岗位或有明确岗位范围的待细分招聘信息。"""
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
    return target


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
    return target

# ============ 一次性邀请 ============
def create_invite(email):
    code = "JR-" + secrets.token_hex(8).upper()
    c = conn(); ts = now_iso()
    c.execute("INSERT OR REPLACE INTO invites(invite_code,email,created_at) VALUES(?,?,?)",
              (code, email.strip().lower(), ts))
    c.commit(); c.close()
    return code

def get_invite(code):
    c = conn(); r = c.execute("SELECT * FROM invites WHERE invite_code=?", (code,)).fetchone(); c.close()
    return dict(r) if r else None

# ============ 限流 / 冻结(基于 SQLite 计数, 无 Redis) ============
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
    """检查 bucket+key 是否未超限额且未冻结。返回 (allowed:bool, retry_after:int)。"""
    cfg = config.RATE_LIMITS.get(bucket)
    if not cfg:
        return True, 0
    # 冻结判定: 该 bucket+key 连续失败达到阈值(用 audit_logs 记的失败)
    if _is_frozen(bucket, key):
        return False, config.FREEZE_SECONDS
    n = rate_count(bucket, key, cfg["window"])
    if n >= cfg["max"]:
        return False, cfg["window"]
    return True, 0

def _is_frozen(bucket, key):
    c = conn()
    r = c.execute("""SELECT COUNT(*) FROM audit_logs
                     WHERE action=? AND detail LIKE ? AND created_at >= ?
                     ORDER BY created_at DESC LIMIT ?""",
                  (f"rate_fail_{bucket}", f"%{key}%",
                   (datetime.datetime.now(TZ) - datetime.timedelta(seconds=config.FREEZE_SECONDS)).strftime("%Y-%m-%dT%H:%M:%S+08:00"),
                   config.FREEZE_THRESHOLD)).fetchone()[0]
    c.close()
    return r >= config.FREEZE_THRESHOLD

def rate_note_failure(bucket, key, ip=""):
    """记录一次超限/失败, 供冻结判定。"""
    audit(None, None, f"rate_fail_{bucket}", detail=f"key={key}", ip=ip)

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

def get_user_by_email(email):
    c = conn(); r = c.execute("SELECT * FROM users WHERE email=?", (email.strip().lower(),)).fetchone(); c.close()
    return dict(r) if r else None

def get_user_by_id(uid):
    c = conn(); r = c.execute("SELECT * FROM users WHERE user_id=?", (uid,)).fetchone(); c.close()
    return dict(r) if r else None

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

# ============ 画像(按 user_id 隔离) ============
REQUIRED_PROFILE_FIELDS = [
    "grad_year","degree","school_ug","major_ug","school_grad","major_grad",
    "experiences","languages","intent_positions","intent_industries","intent_cities",
    "salary_floor","tech_tolerance","accept_sales","accept_travel","accept_onsite",
    "accept_shift","excluded_positions","career_direction","self_intro",
]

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
    if cur is None:
        pv = 1
        cols = {"user_id": uid, "profile_version": pv, "preference_version": 1, "updated_at": ts}
        for k in REQUIRED_PROFILE_FIELDS:
            cols[k] = fields.get(k)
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
    for jk in ("experiences","languages","intent_positions","intent_industries","intent_cities","excluded_positions"):
        d[jk] = json.loads(d[jk] or "[]")
    d["pref_weights"] = json.loads(d["pref_weights"] or "{}")
    return d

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
    c.execute("""INSERT OR REPLACE INTO resume_job_analyses(analysis_id,user_id,resume_id,job_id,job_signature,result_json,created_at)
                 VALUES(?,?,?,?,?,?,?)""",
              (analysis_id, uid, resume_id, job_id, signature, json.dumps(result, ensure_ascii=False), ts))
    c.commit(); c.close()
    result["analysisId"] = analysis_id
    result["createdAt"] = ts
    return "ok", result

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
        "grad_year": p["grad_year"], "degree": p["degree"],
        "school_ug": p["school_ug"], "major_ug": p["major_ug"],
        "school_grad": p["school_grad"], "major_grad": p["major_grad"],
        "experiences": p["experiences"], "languages": p["languages"],
        "intent_positions": p["intent_positions"], "intent_industries": p["intent_industries"],
        "intent_cities": p["intent_cities"], "salary_floor": p["salary_floor"],
        "tech_tolerance": p["tech_tolerance"],
        "accept_sales": p["accept_sales"], "accept_travel": p["accept_travel"],
        "accept_onsite": p["accept_onsite"], "accept_shift": p["accept_shift"],
        "excluded_positions": p["excluded_positions"], "career_direction": p["career_direction"],
        "self_intro": p["self_intro"],
        "weights": p["pref_weights"] or {},
    }

# ============ 岗位池(共享) ============
def _upsert_source_record(c, job_id, sources, j, ts):
    """upsert job_source_records(验收 #一.3): 保留每个来源对该岗位的原始字段快照。
    来源证据不被「最后写入者覆盖」; 失败来源不删已有来源记录。"""
    for sid in (sources or []):
        raw = {k: (j.get(k) if k != "jiebie_years" else (j.get("jiebie_years") or []))
               for k in ("company","position","location","industry","company_nature","batch","jiebie_years",
                         "requirements","apply_url","apply_instruction","notice_url","deadline_at","deadline_raw","recruit_status")}
        exist = c.execute("SELECT 1 FROM job_source_records WHERE source_id=? AND job_id=?", (sid, job_id)).fetchone()
        vals = (sid, job_id, (raw["company"] or ""), (raw["position"] or ""), (raw["location"] or ""),
                (raw["industry"] or ""), (raw["company_nature"] or ""), (raw["batch"] or ""), json.dumps(raw["jiebie_years"], ensure_ascii=False),
                (raw["requirements"] or ""), (raw["apply_url"] or ""), (raw["apply_instruction"] or ""), (raw["notice_url"] or ""),
                (raw["deadline_at"] or ""), (raw["deadline_raw"] or ""), (raw["recruit_status"] or ""),
                ts, ts, json.dumps(raw, ensure_ascii=False))
        if exist:
            c.execute("""UPDATE job_source_records SET company=?,position=?,location=?,industry=?,company_nature=?,batch=?,
                         jiebie_years=?,requirements=?,apply_url=?,apply_instruction=?,notice_url=?,deadline_at=?,deadline_raw=?,
                         recruit_status=?,last_seen_at=?,raw_json=? WHERE source_id=? AND job_id=?""", 
                      (vals[2],vals[3],vals[4],vals[5],vals[6],vals[7],vals[8],vals[9],vals[10],vals[11],vals[12],
                       vals[13],vals[14],vals[15],ts,vals[18],sid,job_id))
        else:
            c.execute("""INSERT INTO job_source_records(source_id,job_id,company,position,location,industry,company_nature,batch,
                         jiebie_years,requirements,apply_url,apply_instruction,notice_url,deadline_at,deadline_raw,recruit_status,
                         first_seen_at,last_seen_at,raw_json) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", vals)

def upsert_job(j, changed_fields=None, record_diff=True):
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
    st, dl = classify_deadline(j.get("deadline_at", ""), dl_raw, dl_ev)
    j = dict(j); j["deadline_status"] = st; j["days_left"] = dl
    c = conn(); ts = now_iso()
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
    cur = c.execute("""SELECT job_version,company,position,location,industry,industry_basis,
                        company_nature,company_nature_basis,batch,jiebie_years,requirements,
                        apply_url,apply_instruction,notice_url,deadline_status,days_left,deadline_at,deadline_raw,deadline_evidence,
                        sources,recruit_status,job_collection,record_kind FROM jobs WHERE job_id=?""",  (j["job_id"],)).fetchone()
    if cur is None:
        jv = 1
        merged_sources = sorted(set(incoming_sources))
        c.execute("""INSERT INTO jobs(job_id,job_key,company,position,location,industry,industry_basis,
                     company_nature,company_nature_basis,batch,jiebie_years,
                     requirements,apply_url,apply_instruction,notice_url,deadline_status,days_left,deadline_at,deadline_raw,deadline_evidence,
                     job_version,first_seen_at,last_change_at,sources,recruit_status,job_collection,record_kind)
                     VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                  (j["job_id"], j.get("job_key", j["job_id"]), f_company, f_position, f_location,
                   f_industry, f_industry_basis, f_company_nature, f_company_nature_basis,
                   f_batch, f_jiebie, f_requirements, f_apply, f_instruction, f_notice, st, dl,
                   f_dl_at, dl_raw, dl_ev, jv, ts, ts, json.dumps(merged_sources, ensure_ascii=False),
                   f_recruit, 1 if f_record_kind == "collection" else 0, f_record_kind))
        _upsert_source_record(c, j["job_id"], incoming_sources, j, ts)
        if record_diff:
            c.execute("INSERT INTO job_diff_log(job_id,change_type,changed_fields,at) VALUES(?,?,?,?)",
                      (j["job_id"], "new", json.dumps(changed_fields or {}, ensure_ascii=False), ts))
        c.commit(); c.close()
        return "new"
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
    # sources 集合合并(不被最后来源覆盖)
    try:
        exist_sources = json.loads(cur["sources"]) if cur["sources"] else []
    except Exception:
        exist_sources = []
    merged_sources = sorted(set(exist_sources) | set(incoming_sources))
    sources_changed = set(exist_sources) != set(merged_sources)
    # 全字段变化检测(文本字段去空白归一化; 记录 old+new)
    _txt = ("company", "position", "location", "requirements", "industry", "industry_basis",
            "company_nature", "company_nature_basis", "batch")
    incoming = {"company": f_company, "position": f_position, "location": f_location,
                "industry": f_industry, "industry_basis": f_industry_basis,
                "company_nature": f_company_nature, "company_nature_basis": f_company_nature_basis,
                "batch": f_batch, "jiebie_years": f_jiebie,
                "requirements": f_requirements, "apply_url": f_apply, "apply_instruction": f_instruction, "notice_url": f_notice,
                "deadline_at": f_dl_at, "deadline_raw": dl_raw, "deadline_evidence": dl_ev,
                "deadline_status": st, "days_left": dl, "recruit_status": f_recruit}
    cur_map = {"company": cur["company"] or "", "position": cur["position"] or "", "location": cur["location"] or "",
               "industry": cur["industry"] or "", "industry_basis": cur["industry_basis"] or "",
               "company_nature": cur["company_nature"] or "", "company_nature_basis": cur["company_nature_basis"] or "",
               "batch": cur["batch"] or "", "jiebie_years": cur["jiebie_years"] or "[]",
               "requirements": cur["requirements"] or "", "apply_url": cur["apply_url"] or "", "apply_instruction": cur["apply_instruction"] or "", "notice_url": cur["notice_url"] or "",
               "deadline_at": cur["deadline_at"] or "", "deadline_raw": cur["deadline_raw"] or "", "deadline_evidence": cur["deadline_evidence"] or "",
               "deadline_status": cur["deadline_status"] or "", "days_left": cur["days_left"], "recruit_status": cur["recruit_status"] or ""}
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
    if diffs:
        jv = cur["job_version"] + 1
        c.execute("""UPDATE jobs SET company=?,position=?,location=?,industry=?,industry_basis=?,
                     company_nature=?,company_nature_basis=?,batch=?,jiebie_years=?,
                     requirements=?,apply_url=?,apply_instruction=?,notice_url=?,deadline_status=?,days_left=?,deadline_at=?,
                     deadline_raw=?,deadline_evidence=?,recruit_status=?,job_version=?,last_change_at=?,sources=?,
                     record_kind=?,job_collection=? WHERE job_id=?""",
                  (f_company, f_position, f_location, f_industry, f_industry_basis,
                   f_company_nature, f_company_nature_basis, f_batch, f_jiebie,
                   f_requirements, f_apply, f_instruction, f_notice, st, dl, f_dl_at, dl_raw, dl_ev, f_recruit,
                   jv, ts, json.dumps(merged_sources, ensure_ascii=False), f_record_kind,
                   1 if f_record_kind == "collection" else 0, j["job_id"]))
        if record_diff:
            c.execute("INSERT INTO job_diff_log(job_id,change_type,changed_fields,at) VALUES(?,?,?,?)",
                      (j["job_id"], "changed", json.dumps(diffs, ensure_ascii=False), ts))
    _upsert_source_record(c, j["job_id"], incoming_sources, j, ts)
    c.commit(); c.close()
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
    c.commit(); c.close()

def import_baseline_jobs(jobs):
    """首次导入真实基线池: 写入岗位但不写今日新增日志(符合「首次导入只建基线」)。
    返回 (new, unchanged) 计数。
    """
    new_n = unchanged_n = 0
    for j in jobs:
        r = upsert_job(j, record_diff=False)
        if r == "new": new_n += 1
        else: unchanged_n += 1
    return new_n, unchanged_n

def get_jobs(limit=None):
    c = conn()
    q = "SELECT * FROM jobs ORDER BY company, position"
    if limit: q += f" LIMIT {int(limit)}"
    rows = c.execute(q).fetchall(); c.close()
    return [dict(r) for r in rows]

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
    c.execute("""INSERT OR REPLACE INTO company_verifications(
        company_key,company_name,industry,company_nature,evidence_url,evidence_title,verified_at,verified_by)
        VALUES(?,?,?,?,?,?,?,?)""", (key, company, industry, company_nature, evidence_url,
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

def search_job_opportunities(filters=None, page=1, page_size=None):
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
    opportunity_cte = """WITH opportunities AS (
        SELECT jobs.job_id,jobs.job_key,
               CASE WHEN TRIM(COALESCE(jobs.company,''))='' THEN '企业未公开' ELSE jobs.company END AS company,
               jobs.position AS position,
               jobs.location,jobs.industry,
               jobs.batch,jobs.jiebie_years,jobs.requirements,jobs.apply_url,jobs.apply_instruction,
               jobs.notice_url,jobs.deadline_status,jobs.days_left,jobs.deadline_at,jobs.deadline_raw,
               jobs.deadline_evidence,jobs.job_version,jobs.first_seen_at,jobs.last_change_at,jobs.sources,
               CASE WHEN is_explicit_multi_position_scope(jobs.position)=1
                    THEN '真实招聘信息已保留，岗位范围待继续细分'
                    ELSE jobs.data_quality END AS data_quality,
               jobs.recruit_status,
               CASE WHEN is_explicit_multi_position_scope(jobs.position)=1 THEN 1 ELSE 0 END AS job_collection,
               CASE WHEN is_explicit_multi_position_scope(jobs.position)=1 THEN 'collection' ELSE 'atomic' END AS record_kind,
               jobs.company_nature,
               jobs.industry_basis,jobs.company_nature_basis,
               NULL AS parent_job_id,
               CASE WHEN is_explicit_multi_position_scope(jobs.position)=1 THEN 'scope' ELSE 'atomic' END AS recommendation_target,
               CASE WHEN is_explicit_multi_position_scope(jobs.position)=1 THEN 'pending_split' ELSE 'verified_record' END AS opening_quality,
               CASE WHEN is_explicit_multi_position_scope(jobs.position)=1 THEN 0.0 ELSE 1.0 END AS opening_confidence,
               jobs.position AS position_scope,
               CASE WHEN is_explicit_multi_position_scope(jobs.position)=1
                    THEN 'position_scope_published' ELSE 'partially_public' END AS information_status,
               CASE WHEN is_explicit_multi_position_scope(jobs.position)=1
                    THEN '上游已公开多个岗位方向，正在按原文证据继续拆分'
                    ELSE '企业未公开的字段正在持续核验' END AS information_reason
        FROM jobs
        WHERE NOT EXISTS (
            SELECT 1 FROM job_openings child
            WHERE child.parent_job_id=jobs.job_id
              AND child.review_status IN ('structured','verified')
              AND TRIM(COALESCE(child.position,''))<>''
        )
          AND (is_single_position(jobs.position)=1
               OR jobs.data_quality='verified_public_platform_single_job'
               OR is_explicit_multi_position_scope(jobs.position)=1)
        UNION ALL
        SELECT o.opening_id AS job_id,p.job_key,
               COALESCE(NULLIF(o.company,''),NULLIF(p.company,''),'企业未公开') AS company,
               o.position AS position,
               COALESCE(NULLIF(o.location,''),p.location) AS location,
               COALESCE(NULLIF(o.industry,''),p.industry) AS industry,
               COALESCE(NULLIF(o.batch,''),p.batch) AS batch,
               COALESCE(NULLIF(o.jiebie_years,''),p.jiebie_years) AS jiebie_years,
               COALESCE(NULLIF(o.requirements,''),p.requirements) AS requirements,
               COALESCE(NULLIF(o.apply_url,''),p.apply_url) AS apply_url,
               p.apply_instruction,p.notice_url,
               COALESCE(NULLIF(o.deadline_status,''),p.deadline_status) AS deadline_status,
               p.days_left,
               COALESCE(NULLIF(o.deadline_at,''),p.deadline_at) AS deadline_at,
               p.deadline_raw,p.deadline_evidence,p.job_version,p.first_seen_at,p.last_change_at,
               p.sources,'已从招聘信息拆分为独立岗位' AS data_quality,p.recruit_status,
               0 AS job_collection,'atomic' AS record_kind,p.company_nature,p.industry_basis,p.company_nature_basis,
               o.parent_job_id,'opening' AS recommendation_target,
               CASE WHEN o.review_status='verified' THEN 'verified' ELSE 'structured' END AS opening_quality,
               o.confidence AS opening_confidence,
               p.position AS position_scope,
               'partially_public' AS information_status,
               '已按原招聘信息拆分为单岗位；未公开字段持续核验' AS information_reason
        FROM job_openings o
        JOIN jobs p ON p.job_id=o.parent_job_id
        WHERE o.review_status IN ('structured','verified')
          AND TRIM(COALESCE(o.position,''))<>''
    )"""
    cte_params = []
    where, params = [
        "opp.opening_quality<>'unpublished'",
        "TRIM(COALESCE(opp.position,''))<>''",
    ], []
    if filters.get("keyword"):
        keyword = "%" + filters["keyword"] + "%"
        where.append("(opp.company LIKE ? OR opp.position LIKE ? OR opp.position_scope LIKE ? OR opp.location LIKE ? OR opp.industry LIKE ? OR opp.company_nature LIKE ? OR opp.batch LIKE ? OR opp.requirements LIKE ? OR e.description LIKE ? OR t.company_zh LIKE ? OR t.position_zh LIKE ? OR t.location_zh LIKE ? OR t.requirements_zh LIKE ?)")
        params += [keyword] * 13
    if filters.get("company"):
        value = "%" + filters["company"] + "%"
        where.append("(opp.company LIKE ? OR t.company_zh LIKE ?)")
        params += [value, value]
    if filters.get("_company_exact"):
        where.append("company_key(opp.company)=?")
        params.append(str(filters["_company_exact"]))
    if filters.get("location"):
        where.append("(opp.location LIKE ? OR t.location_zh LIKE ?)")
        value = "%" + filters["location"] + "%"
        params += [value, value]
    if filters.get("position"):
        value = "%" + filters["position"] + "%"
        where.append("(opp.position LIKE ? OR opp.industry LIKE ? OR opp.requirements LIKE ? OR e.description LIKE ? OR t.position_zh LIKE ? OR t.requirements_zh LIKE ?)")
        params += [value] * 6
    if filters.get("industry"):
        where.append("opp.industry LIKE ?"); params.append("%" + filters["industry"] + "%")
    if filters.get("company_nature"):
        where.append("opp.company_nature LIKE ?"); params.append("%" + filters["company_nature"] + "%")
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
    enrichment_fields = """e.description AS enriched_requirements,e.salary_text,e.education_text,
        e.experience_text,e.employment_type,e.skills,e.date_posted,e.valid_through,
        CASE WHEN e.status='enriched' THEN e.fetched_at ELSE NULL END AS enriched_at,
        e.source_url AS enrichment_source_url,e.status AS enrichment_status,e.error_code AS enrichment_error"""
    translation_fields = """t.company_zh,t.position_zh,t.location_zh,t.requirements_zh,t.translation_mode"""
    from_sql = """ FROM opportunities opp
        LEFT JOIN job_enrichments e ON e.job_id=COALESCE(opp.parent_job_id,opp.job_id)
        LEFT JOIN job_translations t ON t.job_id=opp.job_id"""
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    completeness_order = ",".join([
        "CASE WHEN TRIM(COALESCE(opp.company,''))<>'' THEN 0 ELSE 1 END",
        "CASE WHEN TRIM(COALESCE(opp.position,''))<>'' THEN 0 ELSE 1 END",
        "CASE WHEN TRIM(COALESCE(opp.location,''))<>'' THEN 0 ELSE 1 END",
        "CASE WHEN TRIM(COALESCE(opp.industry,''))<>'' THEN 0 ELSE 1 END",
        "CASE WHEN TRIM(COALESCE(opp.company_nature,''))<>'' THEN 0 ELSE 1 END",
        "CASE WHEN TRIM(COALESCE(opp.apply_url,''))<>'' THEN 0 ELSE 1 END",
        "CASE WHEN TRIM(COALESCE(e.description,opp.requirements,''))<>'' THEN 0 ELSE 1 END",
        "CASE WHEN TRIM(COALESCE(e.salary_text,''))<>'' THEN 0 ELSE 1 END",
        "CASE WHEN TRIM(COALESCE(e.education_text,''))<>'' THEN 0 ELSE 1 END",
    ])
    sort_sql = {
        "deadline": "CASE WHEN opp.days_left IS NULL THEN 1 ELSE 0 END,opp.days_left ASC",
        "updated": "opp.last_change_at DESC",
        "complete": completeness_order + ",CASE WHEN opp.deadline_status IN ('OPEN','CLOSING_SOON','DUE_TODAY','ROLLING') THEN 0 ELSE 1 END,opp.opening_confidence DESC,opp.last_change_at DESC",
        "company": "opp.company,opp.position",
        # Within the same publication/quality tier, the stable job hash spreads
        # employers instead of filling the first page with one freshly-synced ATS
        # board.  This keeps pagination deterministic while still preserving the
        # explicit quality and deadline gates above it.
        "recommended": completeness_order + ",CASE WHEN opp.deadline_status IN ('OPEN','CLOSING_SOON','DUE_TODAY','ROLLING') THEN 0 ELSE 1 END,CASE WHEN opp.opening_quality IN ('verified','verified_record') THEN 0 ELSE 1 END,CASE WHEN opp.batch LIKE '%校招%' OR opp.batch LIKE '%实习%' OR opp.batch LIKE '%春招%' OR opp.batch LIKE '%秋招%' OR opp.batch LIKE '%管培%' OR COALESCE(opp.jiebie_years,'') NOT IN ('','[]','null') OR e.employment_type='实习' THEN 0 ELSE 1 END,CASE WHEN COALESCE(opp.location,'') GLOB '*[一-鿿]*' OR opp.location LIKE '%中国%' OR opp.location LIKE '%China%' THEN 0 ELSE 1 END,opp.opening_confidence DESC,opp.job_id,opp.last_change_at DESC",
    }
    total = c.execute(opportunity_cte + " SELECT COUNT(*)" + from_sql + where_sql,
                      cte_params + params).fetchone()[0]
    sql = opportunity_cte + " SELECT opp.*," + enrichment_fields + "," + translation_fields + from_sql + where_sql
    sql += " ORDER BY " + sort_sql.get(filters.get("sort"), sort_sql["recommended"])
    rows = c.execute(sql + " LIMIT ? OFFSET ?",
                     cte_params + params + [page_size, (page - 1) * page_size]).fetchall()
    c.close()
    return [dict(row) for row in rows], total, page, page_size


def get_job_catalog_stats():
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
          AND (is_single_position(jobs.position)=1 OR jobs.data_quality='verified_public_platform_single_job')
          THEN 1 ELSE 0 END) AS direct_jobs,
        SUM(CASE WHEN NOT {has_children}
          AND is_explicit_multi_position_scope(jobs.position)=1
          THEN 1 ELSE 0 END) AS pending_split_rows,
        SUM(CASE WHEN NOT {has_children}
          AND is_single_position(jobs.position)=0
          AND COALESCE(jobs.data_quality,'')<>'verified_public_platform_single_job'
          AND is_explicit_multi_position_scope(jobs.position)=0
          THEN 1 ELSE 0 END) AS unpublished_rows
        FROM jobs""").fetchone()
    split = c.execute("""SELECT
        COUNT(*) AS split_jobs,
        SUM(CASE WHEN o.review_status='verified' THEN 1 ELSE 0 END) AS verified_split_jobs,
        SUM(CASE WHEN o.review_status='structured' THEN 1 ELSE 0 END) AS structured_split_jobs
        FROM job_openings o JOIN jobs p ON p.job_id=o.parent_job_id
        WHERE o.review_status IN ('structured','verified')
          AND TRIM(COALESCE(o.position,''))<>''""").fetchone()
    source_records = c.execute("SELECT COUNT(*) FROM job_source_records").fetchone()[0]
    source_occurrences = c.execute("SELECT COUNT(*) FROM job_source_occurrences").fetchone()[0]
    c.close()
    direct = int(base["direct_jobs"] or 0)
    pending_split = int(base["pending_split_rows"] or 0)
    unpublished = int(base["unpublished_rows"] or 0)
    split_count = int(split["split_jobs"] or 0)
    return {
        "visibleRows": direct + split_count + pending_split,
        "recruitmentRecords": int(base["recruitment_records"] or 0),
        "directJobs": direct,
        "splitJobs": split_count,
        "pendingSplitRows": pending_split,
        "verifiedSplitJobs": int(split["verified_split_jobs"] or 0),
        "structuredSplitJobs": int(split["structured_split_jobs"] or 0),
        "unpublishedRows": unpublished,
        "sourceRecords": int(source_records or 0),
        "sourceOccurrences": int(source_occurrences or 0),
        "countDefinition": "全部可见招聘目标=直接单岗位+已拆分单岗位+有明确岗位范围的待细分招聘信息；真正上游未公开记录仅保留在治理层",
    }

def _company_catalog_cte():
    """Currently-active opportunities grouped by company, independent of main catalog visibility."""
    return """WITH company_jobs AS (
        SELECT jobs.job_id,jobs.company,jobs.location,jobs.industry,jobs.company_nature,
               jobs.deadline_status,jobs.last_change_at
        FROM jobs
        WHERE NOT EXISTS (
            SELECT 1 FROM job_openings child
            WHERE child.parent_job_id=jobs.job_id
              AND child.review_status IN ('structured','verified')
              AND TRIM(COALESCE(child.position,''))<>''
        )
          AND (is_single_position(jobs.position)=1
               OR jobs.data_quality='verified_public_platform_single_job'
               OR is_explicit_multi_position_scope(jobs.position)=1)
          AND TRIM(COALESCE(jobs.company,''))<>''
          AND COALESCE(jobs.deadline_status,'UNKNOWN') NOT IN ('EXPIRED','OFFICIAL_CLOSED')
        UNION ALL
        SELECT o.opening_id,COALESCE(NULLIF(o.company,''),p.company),
               COALESCE(NULLIF(o.location,''),p.location),
               COALESCE(NULLIF(o.industry,''),p.industry),p.company_nature,
               COALESCE(NULLIF(o.deadline_status,''),p.deadline_status),p.last_change_at
        FROM job_openings o JOIN jobs p ON p.job_id=o.parent_job_id
        WHERE o.review_status IN ('structured','verified')
          AND TRIM(COALESCE(o.position,''))<>''
          AND TRIM(COALESCE(o.company,p.company,''))<>''
          AND COALESCE(NULLIF(o.deadline_status,''),p.deadline_status,'UNKNOWN') NOT IN ('EXPIRED','OFFICIAL_CLOSED')
    )"""

def list_companies(uid, keyword="", industry="", company_nature="", watched_only=False,
                   page=1, page_size=24, sort="jobs"):
    """Group all professional, currently-open opportunities by normalized company."""
    page = max(1, int(page)); page_size = max(1, min(int(page_size), 50))
    where, params = [], []
    if keyword:
        where.append("(cj.company LIKE ? OR cj.industry LIKE ?)")
        term = "%" + str(keyword).strip() + "%"
        params += [term, term]
    if industry:
        where.append("cj.industry LIKE ?"); params.append("%" + str(industry).strip() + "%")
    if company_nature:
        where.append("cj.company_nature LIKE ?"); params.append("%" + str(company_nature).strip() + "%")
    if watched_only:
        where.append("w.user_id IS NOT NULL")
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    from_sql = """ FROM company_jobs cj
        LEFT JOIN company_watches w ON w.user_id=? AND w.company_key=company_key(cj.company)"""
    params_with_uid = [uid] + params
    c = conn()
    group_sql = """ GROUP BY company_key(cj.company),TRIM(cj.company)"""
    total = c.execute(_company_catalog_cte() + """ SELECT COUNT(*) FROM (
        SELECT company_key(cj.company)""" + from_sql + where_sql + group_sql + ") grouped",
        params_with_uid).fetchone()[0]
    order_sql = {
        "updated": "last_updated DESC,job_count DESC,company",
        "name": "company",
        "watched": "is_watched DESC,job_count DESC,last_updated DESC",
        "jobs": "job_count DESC,last_updated DESC,company",
    }.get(sort, "job_count DESC,last_updated DESC,company")
    rows = c.execute(_company_catalog_cte() + """ SELECT company_key(cj.company) AS company_key,
        TRIM(cj.company) AS company,MIN(cj.industry) AS industry,
        MIN(cj.company_nature) AS company_nature,COUNT(*) AS job_count,
        GROUP_CONCAT(DISTINCT cj.location) AS locations,
        SUM(CASE WHEN cj.deadline_status IN ('CLOSING_SOON','DUE_TODAY') THEN 1 ELSE 0 END) AS urgent_count,
        MAX(cj.last_change_at) AS last_updated,
        MAX(CASE WHEN w.user_id IS NOT NULL THEN 1 ELSE 0 END) AS is_watched
        """ + from_sql + where_sql + group_sql + " ORDER BY " + order_sql + " LIMIT ? OFFSET ?",
        params_with_uid + [page_size, (page - 1) * page_size]).fetchall()
    c.close()
    items = []
    for row in rows:
        item = dict(row)
        locations = []
        for chunk in str(item.pop("locations") or "").split(","):
            for value in re.split(r"[/、;；|｜]+", chunk):
                value = value.strip()
                if value and value not in locations:
                    locations.append(value)
        item["locations"] = locations[:8]
        item["is_watched"] = bool(item["is_watched"])
        items.append(item)
    return items, total, page, page_size

def get_company_catalog(uid, key, page=1, page_size=40):
    c = conn()
    row = c.execute(_company_catalog_cte() + """ SELECT TRIM(company) AS company,
        MIN(industry) AS industry,MIN(company_nature) AS company_nature,
        COUNT(*) AS job_count,GROUP_CONCAT(DISTINCT location) AS locations,
        MAX(last_change_at) AS last_updated
        FROM company_jobs WHERE company_key(company)=? GROUP BY company_key(company),TRIM(company)""",
        (key,)).fetchone()
    reputation = c.execute("""SELECT worklife_score,benefits_score,overtime_risk,summary,evidence_title,
        evidence_date FROM company_reputations WHERE company_key=? AND review_status='verified'""",
        (key,)).fetchone()
    watched = c.execute("SELECT 1 FROM company_watches WHERE user_id=? AND company_key=?",
                        (uid, key)).fetchone()
    c.close()
    if not row:
        return None
    company = dict(row)
    company["company_key"] = key
    company["locations"] = [value.strip() for value in str(company.pop("locations") or "").split(",")
                            if value.strip()][:12]
    company["is_watched"] = bool(watched)
    company["reputation"] = dict(reputation) if reputation else None
    jobs, total, page, page_size = search_job_opportunities(
        {"_company_exact": key, "sort": "complete",
         "deadline_status": "OPEN,CLOSING_SOON,DUE_TODAY,ROLLING,UNKNOWN"}, page, page_size)
    return {"company": company, "items": jobs, "page": page, "pageSize": page_size,
            "total": total, "totalPages": max(1, (total + page_size - 1) // page_size)}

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

def get_recommendation_preferences(uid):
    c = conn()
    row = c.execute("SELECT preference_text,structured_json,updated_at FROM user_recommendation_preferences WHERE user_id=?",
                    (uid,)).fetchone()
    c.close()
    if not row:
        return {"preferenceText": "", "structured": {}, "updatedAt": None}
    return {"preferenceText": row["preference_text"] or "",
            "structured": json.loads(row["structured_json"] or "{}"),
            "updatedAt": row["updated_at"]}

def save_recommendation_preferences(uid, preference_text, structured):
    ts = now_iso(); c = conn()
    c.execute("""INSERT INTO user_recommendation_preferences(user_id,preference_text,structured_json,updated_at)
        VALUES(?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET preference_text=excluded.preference_text,
        structured_json=excluded.structured_json,updated_at=excluded.updated_at""",
        (uid, str(preference_text or "")[:4000],
         json.dumps(structured or {}, ensure_ascii=False, separators=(",", ":")), ts))
    c.commit(); c.close()

def add_recommendation_message(uid, role, content, parsed=None):
    message_id = "rm_" + secrets.token_hex(12); c = conn()
    c.execute("""INSERT INTO recommendation_messages(message_id,user_id,role,content,parsed_json,created_at)
        VALUES(?,?,?,?,?,?)""", (message_id, uid, role, str(content or "")[:6000],
        json.dumps(parsed, ensure_ascii=False) if parsed is not None else None, now_iso()))
    c.commit(); c.close()
    return message_id

def list_recommendation_messages(uid, limit=20):
    c = conn()
    rows = c.execute("""SELECT message_id,role,content,parsed_json,created_at
        FROM recommendation_messages WHERE user_id=? ORDER BY created_at DESC,rowid DESC LIMIT ?""",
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
    row = c.execute("""SELECT email_enabled,frequency,min_score,updated_at
        FROM notification_preferences WHERE user_id=?""", (uid,)).fetchone()
    c.close()
    if not row:
        return {"emailEnabled": True, "frequency": "daily", "minScore": 75, "updatedAt": None}
    return {"emailEnabled": bool(row["email_enabled"]), "frequency": row["frequency"],
            "minScore": row["min_score"], "updatedAt": row["updated_at"]}

def save_notification_preferences(uid, email_enabled, frequency, min_score):
    if frequency not in ("instant", "daily", "weekly"):
        return "invalid_frequency"
    try: min_score = max(60, min(int(min_score), 95))
    except (TypeError, ValueError): return "invalid_score"
    c = conn(); ts = now_iso()
    c.execute("""INSERT INTO notification_preferences(user_id,email_enabled,frequency,min_score,updated_at)
        VALUES(?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET email_enabled=excluded.email_enabled,
        frequency=excluded.frequency,min_score=excluded.min_score,updated_at=excluded.updated_at""",
        (uid, 1 if email_enabled else 0, frequency, min_score, ts))
    c.commit(); c.close()
    return "ok"

def get_job_filter_facets():
    """只从岗位实体生成筛选选项；空字段继续补全但不制造虚假筛选值。"""
    c = conn()
    published = """WITH published AS (
        SELECT industry,company_nature,batch,jiebie_years
        FROM jobs
        WHERE NOT EXISTS (
            SELECT 1 FROM job_openings child
            WHERE child.parent_job_id=jobs.job_id
              AND child.review_status IN ('structured','verified')
              AND TRIM(COALESCE(child.position,''))<>''
        )
          AND (is_single_position(jobs.position)=1
               OR jobs.data_quality='verified_public_platform_single_job'
               OR is_explicit_multi_position_scope(jobs.position)=1)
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
    industry_counts = {}
    for row in c.execute(published + " SELECT industry,COUNT(*) AS n FROM published WHERE TRIM(COALESCE(industry,''))<>'' GROUP BY industry"):
        label = clean_industry_label(row["industry"] or "")
        if label:
            industry_counts[label] = industry_counts.get(label, 0) + row["n"]
    industries = [label for label, _count in sorted(industry_counts.items(), key=lambda item: (-item[1], item[0]))[:40]]
    company_natures = top_values("company_nature", 12)
    batches = top_values("batch", 30)
    years = set()
    for row in c.execute(published + " SELECT jiebie_years FROM published WHERE TRIM(COALESCE(jiebie_years,'')) NOT IN ('','[]')"):
        for raw in re.findall(r"\d{2,4}", row["jiebie_years"] or ""):
            year = int(raw)
            if year < 100:
                year += 2000
            if 2020 <= year <= 2035:
                years.add(year)
    c.close()
    return {"industries": industries, "companyNatures": company_natures,
            "batches": batches, "recruitmentTargets": sorted(years, reverse=True)}

def search_matches(uid, filters=None, page=1, page_size=30):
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
    OPEN = ("OPEN","CLOSING_SOON","DUE_TODAY","ROLLING","UNKNOWN")
    if filters.get("tab") == "closing_soon":
        where.append("m.eligible=1 AND j.deadline_status IN ('CLOSING_SOON','DUE_TODAY')")
    elif filters.get("tab") != "all":
        where.append("m.eligible=1 AND j.deadline_status IN ('OPEN','CLOSING_SOON','DUE_TODAY','ROLLING','UNKNOWN')")
    if filters.get("company"):
        where.append("j.company LIKE ?"); params.append("%" + filters["company"] + "%")
    if filters.get("keyword"):
        keyword = "%" + filters["keyword"] + "%"
        where.append("(j.company LIKE ? OR j.position LIKE ? OR j.industry LIKE ? OR j.requirements LIKE ?)")
        params += [keyword, keyword, keyword, keyword]
    if filters.get("location"):
        where.append("j.location LIKE ?"); params.append("%" + filters["location"] + "%")
    if filters.get("position"):
        where.append("(j.position LIKE ? OR j.industry LIKE ?)"); params += ["%" + filters["position"] + "%"] * 2
    if filters.get("rec_level"):
        vals = [v.strip() for v in filters["rec_level"].split(",") if v.strip()]
        if vals:
            ph = ",".join("?" * len(vals)); where.append(f"m.rec_level IN ({ph})"); params += vals
    if filters.get("deadline_status"):
        vals = [v.strip() for v in filters["deadline_status"].split(",") if v.strip()]
        if vals:
            ph = ",".join("?" * len(vals)); where.append(f"j.deadline_status IN ({ph})"); params += vals
    if filters.get("app_status"):
        # 投递状态: 有记录则匹配, 'none' 表示未投递
        if filters["app_status"] == "none":
            where.append("NOT EXISTS(SELECT 1 FROM applications a WHERE a.user_id=m.user_id AND a.job_id=m.job_id)")
        else:
            where.append("EXISTS(SELECT 1 FROM applications a WHERE a.user_id=m.user_id AND a.job_id=m.job_id AND a.status=?)")
            params.append(filters["app_status"])
    sql = """SELECT j.job_id,j.company,j.position,j.location,j.industry,j.batch,j.jiebie_years,
                    j.requirements,j.apply_url,j.deadline_status,j.days_left,j.deadline_at,j.recruit_status,j.record_kind,
                    m.eligible,m.eligibility,m.eligibility_basis,m.overall_score,m.career_score,m.bg_score,
                    m.pref_score,m.capability_fit,m.capability_evidence,m.preference_fit,m.preference_evidence,
                    m.action_suggestion,m.info_confidence,m.rec_level,m.reasons,m.gaps,m.daily_tier,
                    COALESCE(a.status,'') AS app_status
             FROM user_job_matches m JOIN jobs j ON j.job_id=m.job_id
             LEFT JOIN applications a ON a.user_id=m.user_id AND a.job_id=m.job_id
             WHERE """ + " AND ".join(where)
    if filters.get("tab") == "closing_soon":
        sql += " ORDER BY j.days_left ASC"
    else:
        sql += " ORDER BY m.overall_score DESC, m.job_id"
    total = c.execute(f"SELECT COUNT(*) FROM user_job_matches m JOIN jobs j ON j.job_id=m.job_id LEFT JOIN applications a ON a.user_id=m.user_id AND a.job_id=m.job_id WHERE " + " AND ".join(where), params).fetchone()[0]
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
    c.execute("""INSERT OR REPLACE INTO user_job_matches(user_id,job_id,eligible,eligibility,eligibility_basis,
                 overall_score,career_score,bg_score,pref_score,capability_fit,capability_evidence,
                 preference_fit,preference_evidence,action_suggestion,info_confidence,rec_level,daily_tier,
                 reasons,gaps,scored_at,job_version,profile_version,preference_version,model_version)
                 VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
              (uid, job_id, m["eligible"], m["eligibility"], m["eligibility_basis"],
               m["overall_score"], m["career_score"], m["bg_score"], m["pref_score"],
               m["capability_fit"], json.dumps(m["capability_evidence"], ensure_ascii=False),
               m["preference_fit"], json.dumps(m["preference_evidence"], ensure_ascii=False),
               m["action_suggestion"], m["info_confidence"], m["rec_level"], m.get("daily_tier"),
               json.dumps(m["reasons"], ensure_ascii=False), json.dumps(m["gaps"], ensure_ascii=False),
               m["scored_at"], jv, pv, ppv, config.MODEL_VERSION))
    c.commit(); c.close()

def get_user_matches(uid, tab="for_me", cursor=0, page_size=30):
    c = conn()
    q = """SELECT j.job_id,j.company,j.position,j.location,j.requirements,j.deadline_status,j.days_left,
                  m.eligible,m.eligibility,m.eligibility_basis,m.overall_score,m.career_score,m.bg_score,
                  m.pref_score,m.capability_fit,m.capability_evidence,m.preference_fit,m.preference_evidence,
                  m.action_suggestion,m.info_confidence,m.rec_level,m.reasons,m.gaps,m.daily_tier,
                  COALESCE(a.status,'') AS app_status
           FROM user_job_matches m JOIN jobs j ON j.job_id=m.job_id
           LEFT JOIN applications a ON a.user_id=m.user_id AND a.job_id=m.job_id
           WHERE m.user_id=? """
    OPEN = ("OPEN","CLOSING_SOON","DUE_TODAY","ROLLING","UNKNOWN")
    if tab == "for_me":
        q += "AND m.eligible=1 AND j.deadline_status IN ('OPEN','CLOSING_SOON','DUE_TODAY','ROLLING','UNKNOWN') ORDER BY m.overall_score DESC, m.job_id"
    elif tab == "closing_soon":
        q += "AND m.eligible=1 AND j.deadline_status IN ('CLOSING_SOON','DUE_TODAY') ORDER BY j.days_left ASC"
    elif tab == "all":
        q += "ORDER BY m.overall_score DESC, m.job_id"
    else:
        q += "ORDER BY m.overall_score DESC, m.job_id"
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

def upsert_matches_bulk(uid, rows):
    """批量写入匹配(单连接单事务); rows: [(job_id, m, jv, pv, ppv), ...]。"""
    if not rows:
        return
    c = conn()
    c.execute("BEGIN")
    for job_id, m, jv, pv, ppv in rows:
        c.execute("""INSERT OR REPLACE INTO user_job_matches(user_id,job_id,eligible,eligibility,eligibility_basis,
                     overall_score,career_score,bg_score,pref_score,capability_fit,capability_evidence,
                     preference_fit,preference_evidence,action_suggestion,info_confidence,rec_level,daily_tier,
                     reasons,gaps,scored_at,job_version,profile_version,preference_version,model_version)
                     VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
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
    c.execute("INSERT OR REPLACE INTO applications(user_id,job_id,status,note,created_at,updated_at) VALUES(?,?,?,?,?,?)",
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
    return dict(row) if row else None

def get_applications(uid):
    c = conn()
    rows = c.execute("""SELECT a.job_id,a.status,a.note,a.created_at,a.updated_at,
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
                        WHERE a.user_id=? AND (j.job_id IS NOT NULL OR o.opening_id IS NOT NULL)
                        ORDER BY a.updated_at DESC, a.created_at DESC""", (uid,)).fetchall()
    c.close()
    return [dict(r) for r in rows]

def get_application_status_map(uid):
    """返回 {job_id: status} 供岗位卡片显示投递状态。"""
    c = conn()
    rows = c.execute("SELECT job_id,status FROM applications WHERE user_id=?", (uid,)).fetchall()
    c.close()
    return {r["job_id"]: r["status"] for r in rows}

# ============ 今日更新 / 每日运行 ============
def get_today_diffs():
    today = today_str()
    c = conn()
    rows = c.execute("""SELECT d.job_id,d.change_type,d.changed_fields,d.at,j.company,j.position,j.location,j.deadline_status
                        FROM job_diff_log d JOIN jobs j ON j.job_id=d.job_id
                        WHERE d.at >= ? ORDER BY d.at DESC LIMIT 100""", (today+"T00:00:00",)).fetchall()
    c.close()
    return [dict(r) for r in rows]

def get_latest_daily_run():
    c = conn(); r = c.execute("SELECT * FROM daily_runs ORDER BY run_date DESC LIMIT 1").fetchone(); c.close()
    return dict(r) if r else None

# ============ 审计 ============
def audit(actor_user_id, actor_role, action, target_user_id=None, detail="", ip=""):
    c = conn()
    c.execute("""INSERT INTO audit_logs(actor_user_id,actor_role,action,target_user_id,detail,ip,created_at)
                 VALUES(?,?,?,?,?,?,?)""",
              (actor_user_id, actor_role, action, target_user_id, str(detail)[:200], ip, now_iso()))
    c.commit(); c.close()

# ============ 来源状态(每日采集对各来源的成功/失败记录) ============
def set_source_status(source_id, state, detail="", job_count=None, attempt_at=None, success=False,
                       capability=None, snapshot_tag=None, last_successful_snapshot_at=None):
    """写入/更新某来源状态; 维护连续失败计数与最近成功时间。
    state 诚实四态: baseline_loaded / live_ok / unavailable / error
    capability: direct / client_sync / unavailable
    """
    c = conn(); ts = now_iso()
    cur = c.execute("SELECT * FROM source_status WHERE source_id=?", (source_id,)).fetchone()
    cap = capability or (cur["capability"] if cur else "client_sync")
    if success:
        consec = 0
        last_ok = ts
        lssa = last_successful_snapshot_at or ts
    else:
        consec = (cur["consecutive_failures"] + 1) if cur else 1
        last_ok = cur["last_success_at"] if cur else None
        lssa = cur["last_successful_snapshot_at"] if cur else None
    if cur is None:
        c.execute("""INSERT INTO source_status(source_id,state,capability,detail,last_success_at,last_attempt_at,
                     last_successful_snapshot_at,consecutive_failures,job_count,snapshot_tag,updated_at)
                     VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                  (source_id, state, cap, detail, last_ok, ts, lssa, consec,
                   job_count if job_count is not None else 0, snapshot_tag, ts))
    else:
        c.execute("""UPDATE source_status SET state=?,capability=?,detail=?,last_success_at=?,last_attempt_at=?,
                     last_successful_snapshot_at=?,consecutive_failures=?,job_count=?,snapshot_tag=?,updated_at=? WHERE source_id=?""",
                  (state, cap, detail, last_ok, ts, lssa, consec,
                   job_count if job_count is not None else cur["job_count"], snapshot_tag, ts, source_id))
    c.commit(); c.close()

def get_source_statuses():
    c = conn()
    rows = c.execute("SELECT * FROM source_status ORDER BY source_id").fetchall()
    c.close()
    return [dict(r) for r in rows]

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
            "requiresLogin": True,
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
            }
        result.append({
            **source,
            "sourceUrl": override.get("source_url") or source["sourceUrl"],
            "enabled": bool(override.get("enabled", 1)),
            "authState": override.get("auth_state") or default_auth,
            "operatorNote": override.get("operator_note") or "",
            "state": state,
            "detail": status.get("detail") or "尚未运行",
            "jobCount": int(status.get("job_count") or 0),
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

def update_source_authorization_session(session_id, status, last_error="", completed=False):
    if status not in ("starting", "awaiting_scan", "authorized", "failed", "expired", "cancelled"):
        raise ValueError("invalid authorization status")
    c = conn()
    c.execute("""UPDATE source_authorization_sessions
                 SET status=?,last_error=?,completed_at=CASE WHEN ? THEN ? ELSE completed_at END,
                     updated_at=? WHERE session_id=?""",
              (status, str(last_error or "")[:500], 1 if completed else 0,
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

def set_source_baseline(source_id, job_count, capability="client_sync"):
    """标记来源为静态基线已载入状态: state=baseline_loaded, 不填充 last_success_at,
    不显示「今日采集成功」(验收 #一.2)。"""
    c = conn(); ts = now_iso()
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
    c.commit(); c.close()

# ============ 来源级出现轨迹(单来源消失不关岗, 多来源联合才可关闭) ============
def upsert_source_occurrence(source_id, source_job_key, job_id, snapshot_at=None):
    """记录/更新某来源内某岗位的出现。active=1 表示本轮快照仍可见。"""
    c = conn(); ts = snapshot_at or now_iso()
    cur = c.execute("SELECT * FROM job_source_occurrences WHERE source_id=? AND source_job_key=?",
                    (source_id, source_job_key)).fetchone()
    if cur is None:
        c.execute("""INSERT INTO job_source_occurrences(source_id,source_job_key,job_id,first_seen_at,last_seen_at,last_successful_snapshot_at,active)
                     VALUES(?,?,?,?,?,?,1)""", (source_id, source_job_key, job_id, ts, ts, ts))
    else:
        c.execute("""UPDATE job_source_occurrences SET job_id=?, last_seen_at=?, last_successful_snapshot_at=?, active=1
                     WHERE source_id=? AND source_job_key=?""",
                  (job_id, ts, ts, source_id, source_job_key))
    c.commit(); c.close()

def deactivate_source_occurrences(source_id, still_active_keys):
    """将本轮快照中未出现的来源岗位标记为 active=0(消失)。绝不关岗, 仅记录轨迹。"""
    c = conn()
    rows = c.execute("SELECT source_job_key FROM job_source_occurrences WHERE source_id=?", (source_id,)).fetchall()
    gone = [r["source_job_key"] for r in rows if r["source_job_key"] not in still_active_keys]
    for k in gone:
        c.execute("UPDATE job_source_occurrences SET active=0 WHERE source_id=? AND source_job_key=?", (source_id, k))
    c.commit(); c.close()
    return gone

def count_source_occurrences(source_id, active=None):
    """统计某来源出现轨迹条数。active=None 全部; True 仅 active=1; False 仅 active=0。"""
    c = conn()
    if active is None:
        n = c.execute("SELECT COUNT(*) FROM job_source_occurrences WHERE source_id=?", (source_id,)).fetchone()[0]
    else:
        n = c.execute("SELECT COUNT(*) FROM job_source_occurrences WHERE source_id=? AND active=?",
                      (source_id, 1 if active else 0)).fetchone()[0]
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
    c.execute("""INSERT OR REPLACE INTO daily_runs(run_date,collected_at,new_jobs,changed_jobs,scored_users,mode,detail)
                 VALUES(?,?,?,?,?,?,?)""",
              (today, ts, new_n, changed_n, scored_users, mode, json.dumps(detail or {}, ensure_ascii=False)))
    c.commit(); c.close()

# ============ 健康(读写探针) ============
def health_check_rw():
    """验证 SQLite 可读写: 写入/读取 system_meta 探针。返回 (ok, detail)。"""
    try:
        c = conn(); ts = now_iso()
        c.execute("INSERT OR REPLACE INTO system_meta(key,value) VALUES('health_ping',?)", (ts,))
        row = c.execute("SELECT value FROM system_meta WHERE key='health_ping'").fetchone()
        c.commit(); c.close()
        return (row is not None and row["value"] == ts), {"ping": row["value"] if row else None}
    except Exception as e:
        return False, {"error": str(e)}
