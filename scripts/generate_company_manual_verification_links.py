#!/usr/bin/env python3
"""Build a read-only manual company-name verification link package.

The input remediation review is authoritative for the 23 public polluted
entities.  This script only enriches it with job titles and current HTTP
reachability; it never writes to the database or mutates source evidence.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import csv
import datetime as dt
import html
import json
import re
import socket
from collections import defaultdict
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen

import psycopg
from psycopg.rows import dict_row


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REVIEW = ROOT / ".runtime/reports/company-name-remediation-review-20260803.json"
DEFAULT_OUTPUT_DIR = ROOT / ".runtime/reports"
SENSITIVE_QUERY_RE = re.compile(
    r"(?:authorization|access[_-]?token|refresh[_-]?token|id[_-]?token|csrf|xsrf|"
    r"session(?:id)?|cookie|passwd|password|secret|signature|sig|jwt|bearer|nonce|"
    r"wechat[_-]?signature|share[_-]?time|share[_-]?id|ticket|code)$",
    re.I,
)
SENSITIVE_VALUE_RE = re.compile(
    r"(?:bearer\s+|eyJ[A-Za-z0-9_-]{20,}\.?|[A-F0-9]{32,})", re.I
)
TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
JSONLD_RE = re.compile(
    r"(?:\"|')hiringOrganization(?:\"|')\s*:\s*(\{.*?\}|\[.*?\])",
    re.I | re.S,
)
NAME_TEXT_RE = re.compile(
    r"(?:招聘单位|招聘企业|用人单位|公司名称|雇主|hiringOrganization|ATS|tenant)",
    re.I,
)
LOGIN_RE = re.compile(r"(?:登录后查看|请先登录|需要登录|sign\s*in|log\s*in)", re.I)
BLOCK_RE = re.compile(r"(?:access denied|forbidden|请求过于频繁|安全验证|验证码)", re.I)


def text(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()


def unique(values):
    out = []
    seen = set()
    for value in values:
        value = text(value)
        if value and value not in seen:
            seen.add(value)
            out.append(value)
    return out


def safe_url(raw):
    """Keep normal navigation parameters and remove obvious secret material."""
    raw = text(raw)
    if not raw or not re.match(r"^https?://", raw, re.I):
        return {"url": "", "redacted": False, "redacted_keys": []}
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return {"url": "", "redacted": False, "redacted_keys": []}
    kept = []
    redacted = []
    for key, value in parse_qsl(parsed.query, keep_blank_values=True):
        if SENSITIVE_QUERY_RE.search(key) or SENSITIVE_VALUE_RE.search(value):
            redacted.append(key)
            continue
        kept.append((key, value))
    return {
        "url": urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(kept), "")),
        "redacted": bool(redacted),
        "redacted_keys": unique(redacted),
    }


def link_type(url):
    host = (urlsplit(url).hostname or "").lower()
    if host in {"mp.weixin.qq.com", "mp.weixin.qq.com.cn"}:
        return "SOURCE_ARTICLE_WECHAT"
    if host.endswith("feishu.cn") or host.endswith("larksuite.com"):
        return "SOURCE_OR_ATS_FEISHU"
    if host.endswith("zhiye.com") or host.endswith("jobs.feishu.cn"):
        return "ATS_OR_CAREERS"
    if host in {"campus.nio.com", "talent.taotian.com"}:
        return "ATS_OR_CAREERS"
    if host in {"people.cn", "www.people.cn"}:
        return "SOURCE_ARTICLE_NEWS"
    return "OTHER_SOURCE_OR_CAREERS"


def _jsonld_names(body):
    names = []
    for match in JSONLD_RE.finditer(body):
        raw = match.group(1).strip()
        try:
            value = json.loads(raw)
        except (TypeError, ValueError):
            continue
        nodes = value if isinstance(value, list) else [value]
        for node in nodes:
            if isinstance(node, dict):
                names.append(node.get("name"))
            elif isinstance(node, str):
                names.append(node)
    return unique(names)


def check_link(url):
    checked_at = dt.datetime.now(dt.timezone.utc).isoformat()
    result = {
        "url": url,
        "checked_at": checked_at,
        "status": "UNVERIFIED",
        "http_status": None,
        "final_url": "",
        "page_title": "",
        "hiring_organization": [],
        "name_signal": [],
        "detail": "",
    }
    try:
        request = Request(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (compatible; JobRadarManualReview/1.0)",
                "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
            },
        )
        with urlopen(request, timeout=15) as response:
            result["http_status"] = int(response.status)
            result["final_url"] = safe_url(response.geturl())["url"]
            content_type = response.headers.get("content-type", "")
            body = response.read(512 * 1024).decode("utf-8", "replace")
        title_match = TITLE_RE.search(body)
        result["page_title"] = text(title_match.group(1)) if title_match else ""
        result["hiring_organization"] = _jsonld_names(body)
        final_host = (urlsplit(result["final_url"]).hostname or "").lower()
        if (
            "accounts.feishu.cn" in final_host
            or "/accounts/page/login" in result["final_url"]
        ):
            result["status"] = "LOGIN_REQUIRED"
            result["detail"] = "页面跳转到飞书登录页，未确认招聘内容是否公开"
        elif BLOCK_RE.search(body) or result["http_status"] in {401, 403, 429}:
            result["status"] = "BLOCKED_OR_LOGIN_REQUIRED"
            result["detail"] = "页面返回访问限制、安全验证或登录提示"
        elif LOGIN_RE.search(body) and len(body) < 20000:
            result["status"] = "LOGIN_REQUIRED"
            result["detail"] = "页面正文出现登录提示，未确认招聘内容是否公开"
        elif 200 <= result["http_status"] < 400:
            result["status"] = "OPEN"
            result["detail"] = "HTTP 页面可访问；是否为实际招聘页仍需人工确认"
        else:
            result["status"] = "HTTP_ERROR"
            result["detail"] = f"HTTP {result['http_status']}"
        if NAME_TEXT_RE.search(body):
            result["name_signal"] = [
                "招聘正文/页面标签可能包含企业名称，请人工定位",
            ]
    except (TimeoutError, socket.timeout):
        result["status"] = "TIMEOUT"
        result["detail"] = "连接超时"
    except Exception as exc:  # urllib has several platform-specific errors.
        result["status"] = "UNREACHABLE"
        result["detail"] = text(exc)[:240]
    return result


def query_rows(connection, sql, params):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        return list(cursor.fetchall())


def args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--review", default=str(DEFAULT_REVIEW))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument(
        "--database-url",
        default="postgresql://faymeg@127.0.0.1:55441/jobradar_local",
    )
    parser.add_argument("--skip-link-check", action="store_true")
    parser.add_argument("--workers", type=int, default=16)
    return parser.parse_args()


def main():
    options = args()
    review_path = Path(options.review)
    output_dir = Path(options.output_dir)
    review = json.loads(review_path.read_text(encoding="utf-8"))
    companies = review.get("companies") or []
    if len(companies) != 23:
        raise SystemExit(f"expected 23 companies, found {len(companies)}")
    job_ids = sorted({
        str(source["job_id"])
        for company in companies
        for source in company.get("source_records") or []
        if source.get("job_id")
    })

    connection = psycopg.connect(options.database_url, row_factory=dict_row)
    try:
        with connection.transaction():
            connection.execute("SET TRANSACTION READ ONLY")
            jobs = query_rows(
                connection,
                """SELECT job_id,position,company,apply_url,notice_url,company_domain
                   FROM jobs WHERE job_id = ANY(%s)""",
                (job_ids,),
            )
            source_rows = query_rows(
                connection,
                """SELECT job_id,source_id,source_record_key,source_filename,source_row_number,
                          apply_url,notice_url,import_batch_id
                   FROM job_source_records WHERE job_id = ANY(%s)
                   ORDER BY job_id,source_id,source_record_key""",
                (job_ids,),
            )
    finally:
        connection.close()

    job_by_id = {row["job_id"]: row for row in jobs}
    source_by_key = {
        (row["job_id"], text(row.get("source_record_key"))): row
        for row in source_rows
    }

    link_cache = {}
    all_links = set()
    company_rows = []
    for company in companies:
        dedup = {}
        for source in company.get("source_records") or []:
            job = job_by_id.get(source.get("job_id"), {})
            source_db = source_by_key.get((source.get("job_id"), text(source.get("source_record_key"))), {})
            candidates = [
                source_db.get("apply_url"), source_db.get("notice_url"),
                job.get("apply_url"), job.get("notice_url"),
                *(source.get("apply_urls") or []),
            ]
            safe_candidates = [safe_url(value) for value in candidates]
            for candidate in safe_candidates:
                if not candidate["url"]:
                    continue
                url = candidate["url"]
                all_links.add(url)
                entry = dedup.setdefault(url, {
                    "url": url,
                    "link_type": link_type(url),
                    "redacted_query_keys": [],
                    "query_redacted": False,
                    "associations": [],
                    "page": None,
                })
                entry["query_redacted"] = entry["query_redacted"] or candidate["redacted"]
                entry["redacted_query_keys"] = unique(
                    entry["redacted_query_keys"] + candidate["redacted_keys"])
                association = {
                    "job_id": source.get("job_id"),
                    "job_title": text(job.get("position")) or "未记录岗位标题",
                    "source_table": text(source.get("source_table") or source_db.get("source_id")),
                    "source_record_key": text(source.get("source_record_key")),
                    "raw_record_id": text(source.get("raw_record_id")),
                    "source_row_number": source.get("source_row_number"),
                    "raw_row_number": source.get("raw_row_number"),
                    "source_file": text(source.get("source_file") or source_db.get("source_filename")),
                    "sheet_name": text(source.get("sheet_name")),
                }
                if association not in entry["associations"]:
                    entry["associations"].append(association)
        links = sorted(dedup.values(), key=lambda item: item["url"])
        for link in links:
            link["associations"].sort(key=lambda item: (
                item["job_title"], item["source_table"], item["raw_row_number"] or 0,
            ))
            if not options.skip_link_check:
                # Cache is filled below in one bounded concurrent batch.
                link["page"] = None
        company_rows.append({
            "employer_entity_id": company["employer_entity_id"],
            "current_error_name": company.get("current_error_name", ""),
            "public_job_count": int(company.get("public_job_count") or 0),
            "canonical_job_count": int(company.get("canonical_job_count") or 0),
            "source_record_count": int(company.get("source_record_count") or 0),
            "current_candidate_names": unique([
                company.get("suggested_real_name"),
                *(company.get("trusted_name_evidence") or []),
            ]),
            "ats_org_or_tenant": unique(company.get("ats_org_or_tenant") or []),
            "official_domains": unique(company.get("official_domains") or []),
            "official_domain_note": (
                "仅为系统现有记录；微信、飞书、人民网等来源域名不视为企业官网，"
                "ATS/招聘域名仍需人工核实。"
            ),
            "evidence_domains": unique(company.get("evidence_domains") or []),
            "company_nature": company.get("company_nature") or {},
            "links": links,
            "user_confirmed_company_name": "",
            "confirmation_basis": "",
            "same_enterprise_decision": "UNABLE_TO_CONFIRM",
            "unable_to_confirm": False,
            "verification_focus": (
                "页面标题、招聘正文、公司 Logo 附近、hiringOrganization、ATS 租户名；"
                "不要假定该分类名下的岗位属于同一主体。"
            ),
        })

    if not options.skip_link_check:
        urls = sorted(all_links)
        workers = max(1, min(int(options.workers or 16), 32))
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            checked = dict(zip(urls, pool.map(check_link, urls)))
        for company in company_rows:
            for link in company["links"]:
                link["page"] = checked.get(link["url"], {
                    "url": link["url"], "status": "UNVERIFIED",
                    "detail": "未完成链接检查",
                })
    else:
        for company in company_rows:
            for link in company["links"]:
                link["page"] = {
                    "url": link["url"],
                    "status": "NOT_CHECKED",
                    "detail": "按参数跳过网络检查",
                }

    summary = {
        "companies": len(company_rows),
        "public_job_count": sum(company["public_job_count"] for company in company_rows),
        "unique_links_by_company": sum(len(company["links"]) for company in company_rows),
        "unique_links_global": len(all_links),
        "database_modified": False,
        "link_check": "skipped" if options.skip_link_check else "anonymous_http_get",
    }
    report = {
        "schemaVersion": "jobradar.company-name-manual-verification-links/v1",
        "generatedAt": dt.datetime.now(dt.timezone.utc).isoformat(),
        "readOnly": True,
        "sourceReview": str(review_path.relative_to(ROOT)),
        "summary": summary,
        "companies": company_rows,
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "company-name-manual-verification-links-20260803.json"
    csv_path = output_dir / "company-name-manual-verification-links-20260803.csv"
    html_path = output_dir / "company-name-manual-verification-links-20260803.html"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    csv_fields = [
        "employer_entity_id", "current_error_name", "public_job_count",
        "job_title", "job_id", "url", "link_type", "page_open_status",
        "page_detail", "page_title", "hiring_organization", "source_table",
        "source_record_key", "raw_record_id", "source_row_number", "raw_row_number",
        "query_redacted", "redacted_query_keys", "current_candidate_names",
    ]
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=csv_fields)
        writer.writeheader()
        for company in company_rows:
            for link in company["links"] or [{"url": "", "associations": [], "page": {"status": "NO_LINK"}}]:
                page = link.get("page") or {}
                associations = link.get("associations") or [{}]
                for association in associations:
                    writer.writerow({
                        "employer_entity_id": company["employer_entity_id"],
                        "current_error_name": company["current_error_name"],
                        "public_job_count": company["public_job_count"],
                        "job_title": association.get("job_title", ""),
                        "job_id": association.get("job_id", ""),
                        "url": link.get("url", ""),
                        "link_type": link.get("link_type", ""),
                        "page_open_status": page.get("status", "UNVERIFIED"),
                        "page_detail": page.get("detail", ""),
                        "page_title": page.get("page_title", ""),
                        "hiring_organization": " | ".join(page.get("hiring_organization") or []),
                        "source_table": association.get("source_table", ""),
                        "source_record_key": association.get("source_record_key", ""),
                        "raw_record_id": association.get("raw_record_id", ""),
                        "source_row_number": association.get("source_row_number", ""),
                        "raw_row_number": association.get("raw_row_number", ""),
                        "query_redacted": link.get("query_redacted", False),
                        "redacted_query_keys": " | ".join(link.get("redacted_query_keys") or []),
                        "current_candidate_names": " | ".join(company["current_candidate_names"]),
                    })

    sections = []
    for index, company in enumerate(company_rows, 1):
        link_rows = []
        for link in company["links"]:
            page = link.get("page") or {}
            assoc = "<br>".join(
                f"{html.escape(item.get('job_title') or '未记录岗位标题')} · "
                f"{html.escape(item.get('source_table') or '未知来源')} · "
                f"原始行 {html.escape(str(item.get('raw_row_number') or item.get('source_row_number') or '未记录'))}"
                for item in link.get("associations") or []
            )
            link_rows.append(
                "<tr>"
                f"<td><a href=\"{html.escape(link['url'], quote=True)}\" target=\"_blank\" rel=\"noopener noreferrer\">"
                f"{html.escape(link['url'])}</a>"
                f"<br><small>{html.escape(link.get('link_type', ''))}"
                f"{'；已去除：' + html.escape(', '.join(link.get('redacted_query_keys') or [])) if link.get('query_redacted') else ''}</small></td>"
                f"<td>{assoc}</td>"
                f"<td>{html.escape(page.get('status', 'UNVERIFIED'))}<br><small>{html.escape(page.get('detail', ''))}</small></td>"
                f"<td>{html.escape(page.get('page_title', '') or '未读取到页面标题')}<br>"
                f"<small>hiringOrganization: {html.escape(' | '.join(page.get('hiring_organization') or []) or '未读取到')}"
                f"<br>可能位置：标题 / 正文 / Logo 附近 / hiringOrganization / ATS 租户</small><br>"
                "<label>该链接是否属于同一家企业：<select name='same_enterprise_link'>"
                "<option value='UNABLE_TO_CONFIRM'>无法确认</option>"
                "<option value='SAME_ENTERPRISE'>是，同一家企业</option>"
                "<option value='DIFFERENT_ENTERPRISE'>否，不同企业</option></select></label></td>"
                "</tr>"
            )
        if not link_rows:
            link_rows.append("<tr><td colspan='4'><b>暂无可核实链接</b></td></tr>")
        sections.append(
            f"<section id=\"company-{index}\">"
            f"<h2>{index}. {html.escape(company['current_error_name'])} "
            f"<small>{html.escape(company['employer_entity_id'])}</small></h2>"
            f"<p>公开岗位：{company['public_job_count']}；canonical 岗位：{company['canonical_job_count']}；"
            f"source record：{company['source_record_count']}；当前候选名称："
            f"{html.escape(' / '.join(company['current_candidate_names']) or '无')}；"
            f"ATS/租户：{html.escape(' / '.join(company['ats_org_or_tenant']) or '无')}；"
            f"系统记录域名（不等同企业官网）：{html.escape(' / '.join(company['official_domains']) or '无')}；"
            f"{html.escape(company['official_domain_note'])}</p>"
            "<label>用户确认的真实公司名：<input type='text' name='confirmed_company_name'></label> "
            "<label>确认依据：<input type='text' name='confirmation_basis'></label> "
            "<label>该链接是否属于同一家企业：<select name='same_enterprise'>"
            "<option value='UNABLE_TO_CONFIRM'>无法确认</option>"
            "<option value='SAME_ENTERPRISE'>是，同一家企业</option>"
            "<option value='DIFFERENT_ENTERPRISE'>否，不同企业</option></select></label>"
            f"<p class='focus'>{html.escape(company['verification_focus'])}</p>"
            "<table><thead><tr><th>可点击链接</th><th>岗位与来源行</th><th>当前可访问性</th><th>页面名称线索与链接归属确认</th></tr></thead>"
            f"<tbody>{''.join(link_rows)}</tbody></table></section>"
        )
    html_body = (
        "<!doctype html><meta charset='utf-8'><title>公司名称人工核验链接</title>"
        "<style>body{font:14px system-ui;margin:24px;color:#202124}section{border-top:2px solid #ddd;margin:28px 0;padding-top:18px}"
        "table{border-collapse:collapse;width:100%;font-size:12px}th,td{border:1px solid #d9dce1;padding:7px;vertical-align:top;text-align:left}"
        "th{background:#f5f6f8}input{min-width:220px;margin-right:12px}.focus{background:#fff8e1;padding:8px}small{color:#5f6368}"
        "a{overflow-wrap:anywhere}</style>"
        f"<h1>公司名称人工核验链接清单</h1><p>只读生成；共 {summary['companies']} 家公司，"
        f"公司内去重链接 {summary['unique_links_by_company']} 条；数据库修改：否。</p>"
        + "".join(sections)
    )
    html_path.write_text(html_body + "\n", encoding="utf-8")
    print(json.dumps({"status": "PASS", "summary": summary}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
