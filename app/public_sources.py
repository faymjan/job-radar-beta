# -*- coding: utf-8 -*-
"""公开权威招聘平台监控。

当前首个适配器是教育部国家大学生就业服务平台。只读取其公开职位列表和公开
详情页；不登录、不投递、不绕过访问控制。正式入库必须同时具备单岗位 ID、公司、
岗位、行业和企业性质，缺字段的记录进入统计但不发布到求职者岗位库。
"""
import datetime
import html
import json
import re
import time
import urllib.parse

import job_enrichment
import store
from collectors import _to_v4_job

NCSS_SOURCE_ID = "ncss"
NCSS_LIST_URL = "https://xjbys.ncss.cn/student/jobs/jobslist/ajax/"
NCSS_DETAIL_URL = "https://xjbys.ncss.cn/student/jobs/{job_id}/detail.html"
TZ = datetime.timezone(datetime.timedelta(hours=8))


def _clean(value, limit=7000):
    return job_enrichment._clean_text(html.unescape(str(value or "")), limit)


def _match(content, pattern, limit=7000):
    found = re.search(pattern, content or "", re.I | re.S)
    return _clean(found.group(1), limit) if found else ""


def parse_ncss_detail(content):
    """解析公开详情页中列表接口没有提供的行业和职责。"""
    return {
        "company": _match(content, r'id=["\']realCorpName["\'][^>]*>(.*?)</span>', 300),
        "position": _match(content, r'id=["\']jobName["\'][^>]*>(.*?)</li>', 300),
        "industry": _match(content, r'id=["\']mainindustries["\'][^>]*>(.*?)</span>', 300),
        "company_nature": _match(
            content,
            r'公司性质\s*</span>\s*<span[^>]*class=["\'][^"\']*show[^"\']*fr[^"\']*["\'][^>]*>(.*?)</span>',
            200,
        ),
        "description": _match(content, r'<pre[^>]*class=["\'][^"\']*mainContent[^"\']*["\'][^>]*>(.*?)</pre>'),
        "location": _match(content, r'<div[^>]*class=["\'][^"\']*site-tag[^"\']*["\'][^>]*>(.*?)</div>', 300),
    }


def _posted_at(value):
    try:
        return datetime.datetime.fromtimestamp(float(value) / 1000, TZ).strftime("%Y-%m-%d")
    except Exception:
        return ""


def _salary(item):
    try:
        low, high = float(item.get("lowMonthPay") or 0), float(item.get("highMonthPay") or 0)
    except Exception:
        return ""
    if low <= 0 and high <= 0:
        return "面议"
    def label(number):
        return str(int(number)) if number.is_integer() else str(number).rstrip("0").rstrip(".")
    return f"{label(low)}K–{label(high)}K/月" if low and high else f"{label(low or high)}K/月"


def _position_title(value):
    """保留上游岗位含义，仅拆出被混在名称尾部的用工/福利标签。"""
    text = _clean(value, 300)
    text = re.sub(
        r"(?:\s+(?:全职|兼职|五险一金|提供住宿|包吃|包住|双休|周末双休|餐补|加班补助|带薪年假|弹性工作))+$",
        "", text,
    ).strip()
    if re.fullmatch(r"行政\s*[/／]\s*助理", text):
        return "行政助理"
    return text


def _batch(position, description):
    text = f"{position} {description}"
    if "实习" in text:
        return "实习"
    if any(marker in text for marker in ("校招", "校园招聘", "应届")):
        return "校招"
    return "社会招聘"


def _years(position, description):
    return sorted({int(year[-2:]) for year in re.findall(r"20\d{2}(?=\s*届)", f"{position} {description}")})


def _list_url(page):
    params = {
        "jobType": "", "areaCode": "", "jobName": "", "monthPay": "",
        "industrySectors": "", "property": "", "categoryCode": "",
        "memberLevel": "", "recruitType": "0", "offset": str(page), "limit": "20",
        "keyUnits": "", "degreeCode": "", "sourcesName": "", "sourcesType": "",
    }
    return NCSS_LIST_URL + "?" + urllib.parse.urlencode(params)


def monitor_ncss(pages=1, detail_limit=20, delay=0.6, dry_run=False, fetcher=None):
    fetcher = fetcher or job_enrichment.fetch_page
    pages = max(1, min(int(pages), 10))
    detail_limit = max(1, min(int(detail_limit), pages * 20, 200))
    report = {
        "source": NCSS_SOURCE_ID, "pagesRequested": pages, "pagesChecked": 0,
        "listed": 0, "detailsChecked": 0, "complete": 0, "incomplete": 0,
        "new": 0, "changed": 0, "unchanged": 0, "failed": 0,
        "dryRun": bool(dry_run),
    }
    listed, seen = [], set()
    for page in range(1, pages + 1):
        try:
            content, _status = fetcher(_list_url(page))
            payload = json.loads(content)
            items = ((payload.get("data") or {}).get("list") or []) if payload.get("flag") else []
            report["pagesChecked"] += 1
            for item in items:
                job_id = str(item.get("jobId") or "").strip()
                if not job_id or job_id in seen or str(item.get("recruitType") or "0") != "0":
                    continue
                seen.add(job_id)
                listed.append(item)
        except Exception:
            report["failed"] += 1
        if delay:
            time.sleep(max(0, min(float(delay), 3.0)))
    report["listed"] = len(listed)

    for item in listed[:detail_limit]:
        upstream_id = str(item.get("jobId") or "").strip()
        detail_url = NCSS_DETAIL_URL.format(job_id=urllib.parse.quote(upstream_id, safe=""))
        try:
            content, http_status = fetcher(detail_url)
            detail = parse_ncss_detail(content)
            report["detailsChecked"] += 1
        except Exception:
            report["failed"] += 1
            continue
        company = detail.get("company") or str(item.get("recName") or "").strip()
        position = _position_title(detail.get("position") or item.get("jobName"))
        industry = detail.get("industry") or ""
        company_nature = detail.get("company_nature") or str(item.get("recProperty") or "").strip()
        description = detail.get("description") or ""
        if not all((company, position, industry, company_nature)):
            report["incomplete"] += 1
            continue
        report["complete"] += 1
        job = _to_v4_job(
            company=company, position=position,
            location=detail.get("location") or str(item.get("areaCodeName") or "").strip(),
            industry=industry, company_nature=company_nature,
            requirements=description, apply_url=detail_url,
            jiebie_years=_years(position, description), batch=_batch(position, description),
            source_job_key=upstream_id, source_id=NCSS_SOURCE_ID,
            official_job_id="ncss:" + upstream_id,
        )
        job["company_nature_basis"] = "verified_public_platform"
        job["industry_basis"] = "verified_public_platform"
        job["recruit_status"] = "招聘中"
        if dry_run:
            continue
        outcome = store.upsert_job(job)
        report[outcome] = report.get(outcome, 0) + 1
        store.mark_verified_public_single_job(job["job_id"])
        store.upsert_source_occurrence(NCSS_SOURCE_ID, upstream_id, job["job_id"])
        job_enrichment._save(job, {
            "page_title": f"{position} · {company}", "description": description,
            "salary_text": _salary(item), "education_text": str(item.get("degreeName") or "").strip(),
            "experience_text": "", "employment_type": "实习" if "实习" in position else "全职",
            "skills": [], "date_posted": _posted_at(item.get("publishDate")), "valid_through": "",
            "status": "enriched",
            "evidence": {"method": "ncss_public_job_detail", "matched_fields": [
                "company", "position", "industry", "company_nature", "description",
                "salary_text", "education_text",
            ]},
        }, http_status=http_status)
        if delay:
            time.sleep(max(0, min(float(delay), 3.0)))
    if not dry_run:
        state = "live_ok" if report["complete"] else "error"
        store.set_source_status(
            NCSS_SOURCE_ID, state,
            f"公开单岗位 {report['complete']} 条；字段不完整 {report['incomplete']} 条",
            job_count=report["complete"], success=state == "live_ok", capability="direct",
        )
    return report
