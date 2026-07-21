# -*- coding: utf-8 -*-
"""job-radar-beta v4 · SQLite 数据访问层(单文件库, 无外部依赖)。

所有跨用户查询强制绑定调用方 user_id, 不信任前端传入的 user 字段。
"""
import sqlite3, json, os, re, hashlib, secrets, datetime

import config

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

def conn():
    c = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
    c.row_factory = sqlite3.Row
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
    for col, ctype in (("deadline_raw", "TEXT"), ("deadline_evidence", "TEXT"),
                       ("recruit_status", "TEXT"), ("job_collection", "INTEGER DEFAULT 0"),
                       ("apply_instruction", "TEXT")): 
        try:
            c.execute(f"ALTER TABLE jobs ADD COLUMN {col} {ctype}")
        except Exception:
            pass
    # job_source_records 表(验收 #一.3: 来源级原始字段)由 schema.sql CREATE IF NOT EXISTS 建立;
    # 此处确保旧库也有(若 schema.sql 未含则补建)。
    try:
        c.execute("""CREATE TABLE IF NOT EXISTS job_source_records (
  source_id     TEXT NOT NULL, job_id TEXT NOT NULL,
  company TEXT, position TEXT, location TEXT, industry TEXT, batch TEXT,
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
    c.execute("INSERT OR IGNORE INTO system_meta(key,value) VALUES('schema_version','5')")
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
    - 宽泛职位(岗位合集/招聘项目) → 「岗位合集｜非具体岗位」;
    - requirements 为空 → 信息充分度低(能力匹配不得输出确定性结论, 由 scoring 层降低置信)。
    返回标记条数。多个标记以分号合并。
    """
    c = conn()
    rows = c.execute("SELECT job_id,company,position,apply_url,requirements,job_collection FROM jobs").fetchall()
    n = 0
    for r in rows:
        tags = []
        if not (r["company"] or "").strip(): tags.append("公司")
        if not (r["position"] or "").strip(): tags.append("岗位")
        if not (r["apply_url"] or "").lower().startswith("http"): tags.append("网页线索｜待核验")
        if r["job_collection"]:
            tags.append("岗位合集｜非具体岗位")
        if not (r["requirements"] or "").strip():
            tags.append("信息充分度低")
        if tags:
            label = "网页线索｜待核验" if "网页线索｜待核验" in tags else ("；".join(tags))
            c.execute("UPDATE jobs SET data_quality=? WHERE job_id=?", (label, r["job_id"]))
            n += 1
        else:
            cur2 = c.execute("SELECT data_quality FROM jobs WHERE job_id=?", (r["job_id"],)).fetchone()
            if (cur2["data_quality"] or ""):
                c.execute("UPDATE jobs SET data_quality=NULL WHERE job_id=?", (r["job_id"],))
    c.commit(); c.close()
    return n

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

# ============ 一次性邀请: 原子赎回(单一事务) ============
def redeem_invite_atomic(code, email, display_name, pwd_hash, pwd_salt, role="user"):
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
        c.execute("""INSERT INTO users(user_id,email,display_name,role,account_status,pwd_hash,pwd_salt,created_at)
                     VALUES(?,?,?,?,?,?,?,?)""",
                  (uid, email, display_name or email, role, "active", pwd_hash, pwd_salt, ts))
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

def create_user(email, display_name, pwd_hash, pwd_salt, role="user"):
    uid = uid_of(email)
    c = conn(); ts = now_iso()
    c.execute("""INSERT INTO users(user_id,email,display_name,role,account_status,pwd_hash,pwd_salt,created_at)
                 VALUES(?,?,?,?,?,?,?,?)""",
              (uid, email.strip().lower(), display_name or email, role, "active", pwd_hash, pwd_salt, ts))
    c.commit(); c.close()
    return uid

def get_user_by_email(email):
    c = conn(); r = c.execute("SELECT * FROM users WHERE email=?", (email.strip().lower(),)).fetchone(); c.close()
    return dict(r) if r else None

def get_user_by_id(uid):
    c = conn(); r = c.execute("SELECT * FROM users WHERE user_id=?", (uid,)).fetchone(); c.close()
    return dict(r) if r else None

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
               for k in ("company","position","location","industry","batch","jiebie_years",
                         "requirements","apply_url","apply_instruction","notice_url","deadline_at","deadline_raw","recruit_status")}
        exist = c.execute("SELECT 1 FROM job_source_records WHERE source_id=? AND job_id=?", (sid, job_id)).fetchone()
        vals = (sid, job_id, (raw["company"] or ""), (raw["position"] or ""), (raw["location"] or ""),
                (raw["industry"] or ""), (raw["batch"] or ""), json.dumps(raw["jiebie_years"], ensure_ascii=False),
                (raw["requirements"] or ""), (raw["apply_url"] or ""), (raw["apply_instruction"] or ""), (raw["notice_url"] or ""),
                (raw["deadline_at"] or ""), (raw["deadline_raw"] or ""), (raw["recruit_status"] or ""),
                ts, ts, json.dumps(raw, ensure_ascii=False))
        if exist:
            c.execute("""UPDATE job_source_records SET company=?,position=?,location=?,industry=?,batch=?,
                         jiebie_years=?,requirements=?,apply_url=?,apply_instruction=?,notice_url=?,deadline_at=?,deadline_raw=?,
                         recruit_status=?,last_seen_at=?,raw_json=? WHERE source_id=? AND job_id=?""", 
                      (vals[2],vals[3],vals[4],vals[5],vals[6],vals[7],vals[8],vals[9],vals[10],vals[11],vals[12],
                       vals[13],vals[14],ts,vals[17],sid,job_id))
        else:
            c.execute("""INSERT INTO job_source_records(source_id,job_id,company,position,location,industry,batch,
                         jiebie_years,requirements,apply_url,apply_instruction,notice_url,deadline_at,deadline_raw,recruit_status,
                         first_seen_at,last_seen_at,raw_json) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", vals)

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
    incoming_sources = j.get("sources", []) or []
    cur = c.execute("""SELECT job_version,company,position,location,industry,batch,jiebie_years,requirements,
                        apply_url,apply_instruction,notice_url,deadline_status,days_left,deadline_at,deadline_raw,deadline_evidence,
                        sources,recruit_status,job_collection FROM jobs WHERE job_id=?""",  (j["job_id"],)).fetchone()
    if cur is None:
        jv = 1
        merged_sources = sorted(set(incoming_sources))
        c.execute("""INSERT INTO jobs(job_id,job_key,company,position,location,industry,batch,jiebie_years,
                     requirements,apply_url,apply_instruction,notice_url,deadline_status,days_left,deadline_at,deadline_raw,deadline_evidence,
                     job_version,first_seen_at,last_change_at,sources,recruit_status,job_collection)
                     VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", 
                  (j["job_id"], j.get("job_key", j["job_id"]), f_company, f_position, f_location,
                   f_industry, f_batch, f_jiebie, f_requirements, f_apply, f_instruction, f_notice, st, dl,
                   f_dl_at, dl_raw, dl_ev, jv, ts, ts, json.dumps(merged_sources, ensure_ascii=False),
                   f_recruit, int(bool(j.get("job_collection", 0)))))
        _upsert_source_record(c, j["job_id"], incoming_sources, j, ts)
        if record_diff:
            c.execute("INSERT INTO job_diff_log(job_id,change_type,changed_fields,at) VALUES(?,?,?,?)",
                      (j["job_id"], "new", json.dumps(changed_fields or {}, ensure_ascii=False), ts))
        c.commit(); c.close()
        return "new"
    # sources 集合合并(不被最后来源覆盖)
    try:
        exist_sources = json.loads(cur["sources"]) if cur["sources"] else []
    except Exception:
        exist_sources = []
    merged_sources = sorted(set(exist_sources) | set(incoming_sources))
    sources_changed = set(exist_sources) != set(merged_sources)
    # 全字段变化检测(文本字段去空白归一化; 记录 old+new)
    _txt = ("company", "position", "location", "requirements", "industry", "batch")
    incoming = {"company": f_company, "position": f_position, "location": f_location,
                "industry": f_industry, "batch": f_batch, "jiebie_years": f_jiebie,
                "requirements": f_requirements, "apply_url": f_apply, "apply_instruction": f_instruction, "notice_url": f_notice,
                "deadline_at": f_dl_at, "deadline_raw": dl_raw, "deadline_evidence": dl_ev,
                "deadline_status": st, "days_left": dl, "recruit_status": f_recruit}
    cur_map = {"company": cur["company"] or "", "position": cur["position"] or "", "location": cur["location"] or "",
               "industry": cur["industry"] or "", "batch": cur["batch"] or "", "jiebie_years": cur["jiebie_years"] or "[]",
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
        c.execute("""UPDATE jobs SET company=?,position=?,location=?,industry=?,batch=?,jiebie_years=?,
                     requirements=?,apply_url=?,apply_instruction=?,notice_url=?,deadline_status=?,days_left=?,deadline_at=?,
                     deadline_raw=?,deadline_evidence=?,recruit_status=?,job_version=?,last_change_at=?,sources=? WHERE job_id=?""", 
                  (f_company, f_position, f_location, f_industry, f_batch, f_jiebie,
                   f_requirements, f_apply, f_instruction, f_notice, st, dl, f_dl_at, dl_raw, dl_ev, f_recruit,
                   jv, ts, json.dumps(merged_sources, ensure_ascii=False), j["job_id"]))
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
        where.append("(company LIKE ? OR position LIKE ? OR industry LIKE ? OR requirements LIKE ?)")
        params += [keyword, keyword, keyword, keyword]
    if filters.get("company"):
        where.append("company LIKE ?"); params.append("%" + filters["company"] + "%")
    if filters.get("location"):
        where.append("location LIKE ?"); params.append("%" + filters["location"] + "%")
    if filters.get("position"):
        where.append("(position LIKE ? OR industry LIKE ?)"); params += ["%" + filters["position"] + "%"] * 2
    if filters.get("jiebie"):
        where.append("jiebie_years LIKE ?"); params.append("%" + filters["jiebie"] + "%")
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
    sql = "SELECT * FROM jobs"
    if where: sql += " WHERE " + " AND ".join(where)
    sort_sql = {"deadline":"CASE WHEN days_left IS NULL THEN 1 ELSE 0 END, days_left ASC",
                "updated":"last_change_at DESC", "complete":"CASE WHEN location='' OR location IS NULL THEN 1 ELSE 0 END, last_change_at DESC",
                "company":"company, position", "recommended":"CASE WHEN deadline_status IN ('EXPIRED','OFFICIAL_CLOSED') THEN 1 ELSE 0 END, last_change_at DESC"}
    sql += " ORDER BY " + sort_sql.get(filters.get("sort"), sort_sql["recommended"])
    total = c.execute(f"SELECT COUNT(*) FROM jobs" + (" WHERE " + " AND ".join(where) if where else ""), params).fetchone()[0]
    rows = c.execute(sql + " LIMIT ? OFFSET ?", params + [page_size, (page-1)*page_size]).fetchall()
    c.close()
    return [dict(r) for r in rows], total, page, page_size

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
    sql = """SELECT j.job_id,j.company,j.position,j.location,j.requirements,j.deadline_status,j.days_left,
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
    c = conn(); r = c.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone(); c.close()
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

def get_applications(uid):
    c = conn()
    rows = c.execute("""SELECT a.job_id,a.status,a.note,a.created_at,a.updated_at,j.company,j.position,j.location
                        FROM applications a JOIN jobs j ON j.job_id=a.job_id
                        WHERE a.user_id=? ORDER BY a.updated_at DESC, a.created_at DESC""", (uid,)).fetchall()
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
