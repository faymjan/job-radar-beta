# -*- coding: utf-8 -*-
"""从公开官网招聘页保守补全岗位字段。

优先读取 schema.org JobPosting；没有结构化数据时，仅在页面正文同时出现
目标岗位和职责/要求标题的情况下提取相关段落。任何结果都单独保存在
job_enrichments，不覆盖四来源原始记录。
"""
import datetime
import hashlib
import html
from html.parser import HTMLParser
import ipaddress
import json
import os
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

import store

MAX_BYTES = 2 * 1024 * 1024
MAX_DESCRIPTION = 7000
SECTION_MARKERS = re.compile(
    r"岗位职责|职位职责|工作职责|任职要求|岗位要求|职位要求|任职资格|"
    r"岗位描述|职位描述|Responsibilities|Qualifications|Requirements",
    re.I,
)


class _PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta = {}
        self.visible = []
        self.jsonld = []
        self._skip = 0
        self._ld = False
        self._ld_buffer = []
        self._title = False
        self.title = []

    def handle_starttag(self, tag, attrs):
        attrs = {str(k).lower(): v for k, v in attrs}
        tag = tag.lower()
        if tag == "meta":
            key = str(attrs.get("property") or attrs.get("name") or "").lower()
            if key and attrs.get("content"):
                self.meta[key] = attrs["content"]
        if tag == "script":
            if "ld+json" in str(attrs.get("type") or "").lower():
                self._ld = True
                self._ld_buffer = []
            else:
                self._skip += 1
            return
        if tag in ("style", "noscript", "svg"):
            self._skip += 1
            return
        if tag == "title":
            self._title = True
        if not self._skip and tag in ("p", "li", "br", "div", "section", "article", "h1", "h2", "h3", "h4"):
            self.visible.append("\n")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == "script":
            if self._ld:
                value = "".join(self._ld_buffer).strip()
                if value:
                    self.jsonld.append(value)
                self._ld = False
                self._ld_buffer = []
            elif self._skip:
                self._skip -= 1
            return
        if tag in ("style", "noscript", "svg") and self._skip:
            self._skip -= 1
            return
        if tag == "title":
            self._title = False
        if not self._skip and tag in ("p", "li", "div", "section", "article", "h1", "h2", "h3", "h4"):
            self.visible.append("\n")

    def handle_data(self, data):
        if self._ld:
            self._ld_buffer.append(data)
        elif not self._skip:
            self.visible.append(data)
            if self._title:
                self.title.append(data)


def _clean_text(value, limit=MAX_DESCRIPTION):
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        value = value.get("name", "") if isinstance(value, dict) else "、".join(_clean_text(x, 200) for x in value)
    source = html.unescape(str(value))
    parser = _PageParser()
    try:
        parser.feed(source)
        text = "".join(parser.visible)
    except Exception:
        text = re.sub(r"<[^>]+>", " ", str(value))
    text = html.unescape(text)
    # 部分 JobPosting 把 HTML 再实体编码一层，第一次解析后仍会留下标签。
    if re.search(r"</?[a-z][^>]*>", text, re.I):
        nested = _PageParser()
        try:
            nested.feed(text)
            text = "".join(nested.visible)
        except Exception:
            text = re.sub(r"<[^>]+>", " ", text)
    lines = [re.sub(r"[ \t\r\f\v]+", " ", line).strip() for line in text.split("\n")]
    text = "\n".join(line for line in lines if line)
    return text[:limit].strip()


def _walk_json(value):
    if isinstance(value, list):
        for item in value:
            yield from _walk_json(item)
    elif isinstance(value, dict):
        yield value
        for key in ("@graph", "mainEntity", "itemListElement"):
            if key in value:
                yield from _walk_json(value[key])


def _is_job_posting(value):
    kinds = value.get("@type", []) if isinstance(value, dict) else []
    if not isinstance(kinds, list):
        kinds = [kinds]
    return any(str(kind).lower() == "jobposting" for kind in kinds)


def _value(value):
    if isinstance(value, dict):
        return _value(value.get("name") or value.get("value") or value.get("text") or value.get("credentialCategory"))
    if isinstance(value, list):
        return "、".join(part for part in (_value(x) for x in value) if part)
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _salary(value):
    if not value:
        return ""
    if isinstance(value, str):
        return _value(value)
    currency = _value(value.get("currency")) if isinstance(value, dict) else ""
    amount = value.get("value", value) if isinstance(value, dict) else value
    if isinstance(amount, dict):
        low = _value(amount.get("minValue"))
        high = _value(amount.get("maxValue"))
        exact = _value(amount.get("value"))
        unit = _value(amount.get("unitText"))
        number = (f"{low}–{high}" if low and high else exact or low or high)
        return " ".join(x for x in (currency, number, unit) if x)
    return " ".join(x for x in (currency, _value(amount)) if x)


def _skills(value):
    if isinstance(value, list):
        parts = [_value(item) for item in value]
    else:
        parts = re.split(r"[、,，;；|/\n]+", _value(value))
    out = []
    for part in parts:
        part = part.strip()
        if 1 < len(part) <= 32 and part not in out:
            out.append(part)
    return out[:12]


def _employment(value):
    raw = _value(value)
    mapping = {
        "FULL_TIME": "全职", "PART_TIME": "兼职", "CONTRACTOR": "合同制",
        "TEMPORARY": "临时", "INTERN": "实习", "VOLUNTEER": "志愿者",
        "PER_DIEM": "按日", "OTHER": "其他",
    }
    parts = [mapping.get(part.strip().upper(), part.strip()) for part in re.split(r"[、,;|/]+", raw) if part.strip()]
    return "、".join(parts)


def _visible_section(text, position, company):
    text = _clean_text(text, 30000)
    if not text or not SECTION_MARKERS.search(text):
        return ""
    role = re.sub(r"\s+", "", position or "")
    company = re.sub(r"\s+", "", company or "")
    for match in SECTION_MARKERS.finditer(text):
        left = max(0, match.start() - 1200)
        right = min(len(text), match.start() + 5600)
        context = re.sub(r"\s+", "", text[left:right])
        role_ok = len(role) >= 3 and role[:16] in context
        company_ok = len(company) >= 3 and company[:16] in context
        if not (role_ok or company_ok):
            continue
        start = match.start()
        if role_ok:
            role_at = text.rfind(position, left, match.start() + 1)
            if role_at >= 0:
                start = role_at
        candidate = text[start:right].strip()
        if len(candidate) >= 80:
            return candidate[:MAX_DESCRIPTION]
    return ""


def parse_job_page(content, expected_position="", expected_company=""):
    parser = _PageParser()
    parser.feed(content)
    page_title = _value(parser.meta.get("og:title") or "".join(parser.title))[:300]
    candidates = []
    for raw in parser.jsonld:
        try:
            value = json.loads(raw)
        except Exception:
            continue
        candidates.extend(item for item in _walk_json(value) if _is_job_posting(item))

    result = {"page_title": page_title, "description": "", "salary_text": "",
              "education_text": "", "experience_text": "", "employment_type": "",
              "skills": [], "date_posted": "", "valid_through": "", "status": "no_structured_data",
              "evidence": {"method": "none", "matched_fields": []}}
    if candidates:
        item = candidates[0]
        description = _clean_text(item.get("description") or item.get("responsibilities") or item.get("qualifications"))
        result.update({
            "page_title": _value(item.get("title")) or page_title,
            "description": description if len(description) >= 30 else "",
            "salary_text": _salary(item.get("baseSalary") or item.get("estimatedSalary")),
            "education_text": _value(item.get("educationRequirements")),
            "experience_text": _value(item.get("experienceRequirements")),
            "employment_type": _employment(item.get("employmentType")),
            "skills": _skills(item.get("skills") or item.get("qualifications")),
            "date_posted": _value(item.get("datePosted")),
            "valid_through": _value(item.get("validThrough")),
        })
        matched = [key for key in ("description", "salary_text", "education_text", "experience_text",
                                    "employment_type", "skills", "date_posted", "valid_through") if result.get(key)]
        if matched:
            result["status"] = "enriched"
            result["evidence"] = {"method": "schema_org_jobposting", "matched_fields": matched}
            return result

    visible = "".join(parser.visible)
    description = _visible_section(visible, expected_position, expected_company)
    if not description:
        meta_description = parser.meta.get("description") or parser.meta.get("og:description") or ""
        if SECTION_MARKERS.search(meta_description):
            description = _clean_text(meta_description)
    if len(description) >= 80:
        result["description"] = description
        result["status"] = "enriched"
        result["evidence"] = {"method": "visible_verified_section", "matched_fields": ["description"]}
    return result


def _safe_public_url(url):
    try:
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
            return False
        benchmark_proxy = ipaddress.ip_network("198.18.0.0/15")
        allow_runtime_proxy = os.environ.get("JOBRADAR_ALLOW_BENCHMARK_PROXY") == "1"
        for info in socket.getaddrinfo(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80)):
            ip = ipaddress.ip_address(info[4][0])
            if allow_runtime_proxy and ip in benchmark_proxy:
                continue
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                return False
        return True
    except Exception:
        return False


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _safe_public_url(newurl):
            raise urllib.error.URLError("unsafe_redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_page(url, timeout=15, max_bytes=MAX_BYTES):
    if not _safe_public_url(url):
        raise ValueError("invalid_or_private_url")
    request = urllib.request.Request(url, headers={
        "User-Agent": "JobRadar-Data-Enrichment/1.0",
        "Accept": "text/html,application/xhtml+xml,application/ld+json;q=0.9,*/*;q=0.5",
        "Accept-Encoding": "identity",
    })
    opener = urllib.request.build_opener(_SafeRedirect())
    with opener.open(request, timeout=timeout) as response:
        bounded_bytes = max(1024, min(int(max_bytes or MAX_BYTES), 16 * 1024 * 1024))
        raw = response.read(bounded_bytes + 1)
        if len(raw) > bounded_bytes:
            raise ValueError("response_too_large")
        content_type = response.headers.get("Content-Type", "")
        if not any(kind in content_type.lower() for kind in ("html", "json", "text")):
            raise ValueError("unsupported_content_type")
        charset = response.headers.get_content_charset() or "utf-8"
        try:
            text = raw.decode(charset, errors="replace")
        except LookupError:
            text = raw.decode("utf-8", errors="replace")
        return text, int(getattr(response, "status", 200))


def _save(job, result, http_status=None, error_code=""):
    fetched_at = store.now_iso()
    evidence = dict(result.get("evidence") or {})
    evidence["expected_company"] = job.get("company") or ""
    evidence["expected_position"] = job.get("position") or ""
    content_hash = hashlib.sha256((result.get("description") or "").encode("utf-8")).hexdigest() if result.get("description") else ""
    c = store.conn()
    c.execute("""INSERT INTO job_enrichments(job_id,source_url,page_title,description,
        salary_text,education_text,experience_text,employment_type,skills,date_posted,valid_through,
        status,http_status,evidence,content_hash,fetched_at,error_code)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(job_id) DO UPDATE SET
          source_url=excluded.source_url,page_title=excluded.page_title,
          description=excluded.description,salary_text=excluded.salary_text,
          education_text=excluded.education_text,experience_text=excluded.experience_text,
          employment_type=excluded.employment_type,skills=excluded.skills,
          date_posted=excluded.date_posted,valid_through=excluded.valid_through,
          status=excluded.status,http_status=excluded.http_status,evidence=excluded.evidence,
          content_hash=excluded.content_hash,fetched_at=excluded.fetched_at,
          error_code=excluded.error_code""", (
        job["job_id"], job.get("apply_url") or "", result.get("page_title") or "",
        result.get("description") or "", result.get("salary_text") or "", result.get("education_text") or "",
        result.get("experience_text") or "", result.get("employment_type") or "",
        json.dumps(result.get("skills") or [], ensure_ascii=False), result.get("date_posted") or "",
        result.get("valid_through") or "", result.get("status") or "failed", http_status,
        json.dumps(evidence, ensure_ascii=False), content_hash, fetched_at, error_code,
    ))
    c.commit()
    c.close()


def enrich_jobs(limit=20, parent_job_id=None, retry=False, delay=0.5, dry_run=False):
    limit = max(1, min(int(limit), 200))
    c = store.conn()
    # 微信文章、问卷和邮箱伪链接通常不是可稳定核验的岗位详情页；自动批次先处理
    # 公司招聘官网。管理员仍可用 --parent-job-id 对单条记录显式重试。
    where = ["TRIM(COALESCE(j.apply_url,''))<>''"]
    params = []
    if parent_job_id:
        where.append("j.job_id=?")
        params.append(parent_job_id)
    if not retry:
        where.append("e.job_id IS NULL")
    if not parent_job_id:
        where.append("j.apply_url NOT LIKE '%mp.weixin.qq.com%'")
        where.append("j.apply_url NOT LIKE '%wjx.%'")
    rows = c.execute("""SELECT j.job_id,j.company,j.position,j.apply_url,j.record_kind
        FROM jobs j LEFT JOIN job_enrichments e ON e.job_id=j.job_id
        WHERE """ + " AND ".join(where) + """
        ORDER BY CASE WHEN j.apply_url LIKE '%/detail/%' OR j.apply_url LIKE '%/job/%'
                           OR j.apply_url LIKE '%positionId=%' OR j.apply_url LIKE '%jobAdId=%' THEN 0 ELSE 1 END,
                 CASE j.record_kind WHEN 'atomic' THEN 0 WHEN 'unresolved' THEN 1 ELSE 2 END,
                 LENGTH(j.position),j.last_change_at DESC LIMIT ?""", params + [limit]).fetchall()
    c.close()
    jobs = [dict(row) for row in rows]
    counts = {"selected": len(jobs), "enriched": 0, "no_structured_data": 0, "failed": 0, "dry_run": bool(dry_run)}
    cache = {}
    for job in jobs:
        url = job.get("apply_url") or ""
        try:
            if url in cache:
                content, status = cache[url]
            else:
                content, status = fetch_page(url)
                cache[url] = (content, status)
                if delay:
                    time.sleep(max(0, min(float(delay), 3.0)))
            result = parse_job_page(content, job.get("position") or "", job.get("company") or "")
            counts[result["status"]] = counts.get(result["status"], 0) + 1
            if not dry_run:
                _save(job, result, status)
        except urllib.error.HTTPError as exc:
            counts["failed"] += 1
            if not dry_run:
                _save(job, {"status": "failed", "evidence": {"method": "http_error"}}, exc.code, "http_error")
        except Exception as exc:
            counts["failed"] += 1
            code = str(exc)[:120] or exc.__class__.__name__
            if not dry_run:
                _save(job, {"status": "failed", "evidence": {"method": "fetch_error"}}, None, code)
    return counts
