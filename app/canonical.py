# -*- coding: utf-8 -*-
"""job-radar-beta v4.1.3 · 统一岗位去重键与字段标准化(验收要求 #一/#二/#四)。

唯一权威:
    canonical_job_key() 被「基线导入」(tasks.pool_job_to_v4) 与「四个实时采集器」
    (collectors._to_v4_job) 共同调用, 保证同一真实岗位在两条路径下得到完全相同的
    job_id, 从而满足「基线导入后同步同一真实快照 → new=0」与「基线与实时快照 job_id 一致」。

去重优先级(从高到低):
    1. 官方 job_id / ATS id —— 最权威, 跨来源稳定
    2. 稳定的 apply_url 岗位 id —— 仅当「具体岗位 ID」(ATS 参数 / 路径末段具体 ID /
       UUID / 长整型), 且【严禁】把 jobs/campus/list/index 等通用栏目名词路径段当作岗位 ID
    3. 归一化 company + position + location + (jiebie|batch)

硬性约束:
    - source_job_key 只能用于 job_source_occurrences 出现轨迹, 绝不参与 canonical job_id。
    - 同一 job_id 一旦映射出 >1 个不同标准化公司, 或明显不同岗位 → collision_audit 必须 FAIL。
    - 基线导入与实时快照使用【完全相同】的 source_job_key 规则(f"{source_id}:{job_id}"),
      避免首同步把全部基线轨迹标 gone 再插入另一套 key(验收 #四)。
"""
import re, hashlib
from urllib.parse import urlparse, parse_qs
from collections import defaultdict

_WS = re.compile(r"\s+")

def _stable_hash(s):
    """稳定 hash → 以 'j_' 前缀的 job_id。"""
    return "j_" + hashlib.sha1(s.encode("utf-8")).hexdigest()

def norm_company(s):
    if not s:
        return ""
    return _WS.sub("", str(s).strip())

def norm_position(s):
    if not s:
        return ""
    return _WS.sub("", str(s).strip())

def norm_location(s):
    if not s:
        return ""
    return _WS.sub("", str(s).strip())

def norm_batch(s):
    if not s:
        return ""
    return _WS.sub("", str(s).strip())

def norm_jiebie_years(v):
    """归一化届别串, 如 '26|27'; 无则 ''。接受 list[int] / str / None。

    2 位届别(如 27)统一归一为 4 位(2027), 以兼容「基线存储 2 位」与
    「采集器解析为 4 位」两种表达, 保证同一岗位两条路径得到相同去重键。
    """
    if v is None:
        return ""
    if isinstance(v, (list, tuple)):
        yrs = []
        for x in v:
            try:
                yi = int(x)
            except (TypeError, ValueError):
                continue
            if yi < 100:
                yi += 2000
            if 2020 <= yi <= 2032:
                yrs.append(yi)
        if yrs:
            return "|".join(str(y) for y in sorted(set(yrs)))
        return ""
    s = str(v).strip()
    if not s:
        return ""
    yrs = []
    for m in re.findall(r"(\d{2,4})", s):
        try:
            yi = int(m)
        except ValueError:
            continue
        if yi < 100:
            yi += 2000
        if 2020 <= yi <= 2032:
            yrs.append(yi)
    if yrs:
        return "|".join(str(y) for y in sorted(set(yrs)))
    return ""

# ============================================================
# 一、URL 岗位 ID 抽取(严禁通用栏目名词; 仅接受具体岗位 ID)
# ============================================================
# 通用 URL 尾段(页面/列表/栏目/名词), 绝不可当作岗位 ID。
# 这些段在不同公司/不同岗位间高度复用, 一旦当作 ID 会导致大规模误合并(验收 #一)。
_GENERIC_URL_TAILS = {
    "jobs", "job", "campus", "campusrecruit", "campus-recruit", "recruit", "recruitment",
    "list", "lists", "index", "home", "index.html", "home.html", "position", "positions",
    "detail", "details", "apply", "application", "applications", "company", "companies",
    "career", "careers", "search", "query", "category", "c", "p", "view", "show", "social",
    "university", "graduate", "intern", "internship", "talent", "zhaopin", "joblist",
    "job-list", "recruitlist", "default", "main", "page", "news", "about", "contact",
    "login", "register", "auth", "oauth", "sso", "recruitdetail", "jobdetail", "post",
    "postdetail", "article", "articles", "content", "info", "information", "html",
}

# ATS 风格查询参数(可靠携带具体岗位 ID)。顺序即优先级。
_ATS_ID_PARAMS = (
    "jobadid", "jobid", "job_id", "positionid", "position_id", "postid", "post_id",
    "recruitid", "recruit_id", "reqid", "req_id", "refid", "ref_id", "openingid",
    "opening_id", "vacancyid", "vacancy_id", "offerid", "offer_id", "id",
)

_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")

def _extract_host(apply_url):
    try:
        h = urlparse(str(apply_url)).netloc.lower()
        return h.split(":")[0]
    except Exception:
        return ""

def _looks_like_job_id(seg):
    """末段路径/参数值是否像【具体岗位 ID】(而非栏目名词/页码)。"""
    if not seg:
        return False
    # 必须是足够长的字母/数字/下划线/连字符组合
    if not re.fullmatch(r"[A-Za-z0-9_\-]{6,}", seg):
        return False
    # 纯数字需足够长(≥8 位), 避免把页码/序号当作 ID
    if seg.isdigit() and len(seg) < 8:
        return False
    # 纯字母短词(3~24)极可能是栏目名词, 已在 _GENERIC_URL_TAILS 拦截, 这里兜底
    if re.fullmatch(r"[a-zA-Z]{3,24}", seg):
        return False
    return True

def extract_url_job_id(apply_url):
    """从投递链接抽取稳定的岗位 id。

    优先级:
      1) ATS query 参数(jobAdId / positionId / jobId / UUID / reqId 等)携带的具体 ID;
      2) 路径末段「具体岗位 ID」(长整型 / UUID / 长随机 token)。

    严禁将 jobs / campus / list / index / home / job / position / detail / recruit /
    company / apply 等通用栏目名词路径段当作岗位 ID。

    无任何具体 ID → 返回 ''（交由「company+position+location+jiebie/batch」字段组合兜底）。
    """
    if not apply_url:
        return ""
    u = str(apply_url).strip()
    # 1) ATS query 参数
    try:
        q = parse_qs(urlparse(u).query)
        for p in _ATS_ID_PARAMS:
            if p in q and q[p]:
                v = q[p][0].strip()
                if _looks_like_job_id(v):
                    return "p:" + p + "=" + v
    except Exception:
        pass
    # 2) 路径末段
    path = u.split("?")[0].split("#")[0].rstrip("/")
    if "/" not in path:
        return ""
    seg = path.rsplit("/", 1)[-1]
    if seg.lower() in _GENERIC_URL_TAILS:
        return ""
    # 去掉常见后缀再看(如 detail.html / job.php)
    seg_core = re.sub(r"\.(html?|php|aspx?|jsp|do|action)$", "", seg, flags=re.I)
    if (seg_core and seg_core.lower() not in _GENERIC_URL_TAILS
            and _looks_like_job_id(seg_core)):
        return seg_core
    return ""

def canonical_job_key(company="", position="", location="", jiebie_years=None, batch="",
                       apply_url="", official_job_id="", ats_id=""):
    """返回唯一且稳定的 job_id。基线导入与四个实时采集器共用此函数, 保证一致。

    优先级: 官方 job_id / ATS id → 稳定 apply_url 岗位 id(含 host, 防跨域碰撞)
            → 归一化字段组合。
    """
    oj = (official_job_id or "").strip()
    if oj:
        return _stable_hash("official:" + oj)
    aid = (ats_id or "").strip()
    if aid:
        return _stable_hash("ats:" + aid)
    ujid = extract_url_job_id(apply_url)
    if ujid:
        # 关键: 把 host + 公司 + 岗位 + 城市 一起纳入, 杜绝「不同公司 / 明显不同岗位
        # 共享同一个具体 URL(如同一篇微信公众号文章 token、同一 ATS 职位链接)」导致的
        # 跨公司 / 跨岗位误合并(验收 #一)。url 具体 ID 仅作为在「上述字段完全一致」
        # 时的额外区分熵, 绝不单独作为合并依据。
        host = _extract_host(apply_url)
        return _stable_hash("url:" + host + "#" + ujid + "#" + norm_company(company)
                            + "#" + norm_position(position) + "#" + norm_location(location))
    parts = [
        norm_company(company),
        norm_position(position),
        norm_location(location),
        (norm_jiebie_years(jiebie_years) + "|" + norm_batch(batch)),
    ]
    return _stable_hash("::".join(parts))

def canonical_key_repr(company="", position="", location="", jiebie_years=None, batch="",
                       apply_url="", official_job_id="", ats_id=""):
    """用于 job_key 列的、可读的去重依据(便于排查/审计, 不参与 hash)。"""
    if official_job_id:
        return "official:" + official_job_id
    if ats_id:
        return "ats:" + ats_id
    ujid = extract_url_job_id(apply_url)
    if apply_url and ujid:
        host = _extract_host(apply_url)
        return "url:" + host + "#" + ujid + "#" + norm_company(company) \
               + "#" + norm_position(position) + "#" + norm_location(location)
    return "::".join([
        norm_company(company), norm_position(position), norm_location(location),
        (norm_jiebie_years(jiebie_years) + "|" + norm_batch(batch)),
    ])

def source_job_key(source_id, job_id):
    """来源级出现轨迹的稳定 key(验收 #四): 基线导入与实时快照使用【同一规则】,
    即 f"{source_id}:{job_id}"。绝不因来源表述不同(row/record id vs 池 key)而产生
    两套互不相交的 key 空间, 从而避免首同步把全部基线轨迹标 gone。"""
    return f"{source_id}:{job_id}"

# ============================================================
# 一、碰撞审计(同一 job_id → 不同公司 / 明显不同岗位 必须 FAIL)
# ============================================================
def collision_audit(jobs):
    """对一组岗位做去重碰撞审计。

    返回 dict: {total, unique, groups, problems, fail}
      - fail=True 表示存在致命误合并:
          * 同一 job_id 对应 >1 个不同标准化公司(cross_company)
          * 同一 job_id 对应 >1 个「明显不同」岗位(diff_position)
    审计规则与 canonical_job_key 优先级一致: 任何能通过去重逻辑却仍碰撞的, 都视为缺陷。
    """
    g = defaultdict(list)
    for j in jobs:
        g[j["job_id"]].append(j)
    problems = []
    for jid, rows in g.items():
        if len(rows) <= 1:
            continue
        comps = set(norm_company(r.get("company", "")) for r in rows)
        if len(comps) > 1:
            problems.append({
                "type": "cross_company", "job_id": jid,
                "companies": sorted(comps), "count": len(rows),
            })
            continue
        # 同公司 → 检查岗位是否「明显不同」(归一化后不等, 且互不为包含)
        distinct = set(norm_position(r.get("position", "")) for r in rows)
        if len(distinct) > 1:
            clearly_diff = False
            ds = [d for d in distinct if d]
            for i in range(len(ds)):
                for k in range(len(ds)):
                    if i != k and ds[i] not in ds[k] and ds[k] not in ds[i]:
                        clearly_diff = True
                        break
                if clearly_diff:
                    break
            if clearly_diff:
                problems.append({
                    "type": "diff_position", "job_id": jid,
                    "positions": sorted(distinct), "count": len(rows),
                })
    return {
        "total": len(jobs),
        "unique": len(g),
        "groups": sum(1 for v in g.values() if len(v) > 1),
        "problems": problems,
        "fail": len(problems) > 0,
    }
