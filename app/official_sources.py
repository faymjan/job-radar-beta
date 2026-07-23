# -*- coding: utf-8 -*-
"""配置驱动的公开官网 JobPosting 监控。

只读取管理员登记的公开职业页面，遵守 robots 规则，并仅导入页面明确提供的
schema.org JobPosting。它不会绕过登录、验证码或访问控制，也不会把第三方聚合页
伪装成雇主官网。
"""
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.robotparser

import job_enrichment
import store
from collectors import _to_v4_job

USER_AGENT = "JobRadar-Official-Job-Monitor/1.0"


class _OfficialPageParser(job_enrichment._PageParser):
    """保留结构化数据解析，同时记录招聘列表中的普通链接。"""

    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        if str(tag).lower() == "a":
            attributes = {str(key).lower(): value for key, value in attrs}
            href = str(attributes.get("href") or "").strip()
            if href:
                self.links.append(href)
        super().handle_starttag(tag, attrs)


def _location(value):
    values = value if isinstance(value, list) else [value]
    result = []
    for item in values:
        if isinstance(item, dict):
            address = item.get("address") or {}
            label = (address.get("addressLocality") or address.get("addressRegion")
                     or item.get("name") or "") if isinstance(address, dict) else item.get("name") or ""
        else:
            label = str(item or "")
        label = re.sub(r"\s+", " ", str(label)).strip()
        if label and label not in result:
            result.append(label)
    return "、".join(result[:8])


def parse_official_jobpostings(content, feed):
    parser = _OfficialPageParser()
    parser.feed(content)
    postings = []
    for raw in parser.jsonld:
        try:
            data = json.loads(raw)
        except Exception:
            continue
        postings.extend(item for item in job_enrichment._walk_json(data) if job_enrichment._is_job_posting(item))
    jobs = []
    source_id = "official:" + str(feed.get("id") or "").strip()
    for item in postings:
        position = job_enrichment._value(item.get("title"))
        organization = item.get("hiringOrganization") or {}
        company = (job_enrichment._value(organization) or str(feed.get("company") or "")).strip()
        if len(company) < 2 or len(position) < 2:
            continue
        description = job_enrichment._clean_text(
            item.get("description") or item.get("responsibilities") or item.get("qualifications"))
        apply_url = job_enrichment._value(item.get("url") or item.get("sameAs") or feed.get("url"))
        if not job_enrichment._safe_public_url(apply_url):
            apply_url = str(feed.get("url") or "")
        valid_through = job_enrichment._value(item.get("validThrough"))
        years = sorted({int(year) for year in re.findall(r"(20\d{2})\s*届", description)})
        batch = next((label for label in ("秋招", "春招", "提前批", "实习", "校招", "社招") if label in description), "")
        identifier = job_enrichment._value(item.get("identifier"))
        if not identifier:
            identifier = hashlib.sha256((company + "\0" + position + "\0" + apply_url).encode("utf-8")).hexdigest()[:24]
        job = _to_v4_job(
            company=company, position=position, location=_location(item.get("jobLocation")),
            industry=job_enrichment._value(item.get("industry") or feed.get("industry")),
            requirements=description, apply_url=apply_url, deadline_at=valid_through,
            jiebie_years=years, batch=batch, source_job_key=identifier,
            source_id=source_id, official_job_id=identifier,
        )
        jobs.append(job)
    return jobs


def discover_job_urls(content, feed):
    """从登记页发现同域详情链接；必须由管理员配置明确的路径规则。"""
    if not feed.get("discoverJobLinks"):
        return []
    pattern = str(feed.get("linkPattern") or "").strip()
    if not pattern or len(pattern) > 300:
        return []
    try:
        matcher = re.compile(pattern, re.I)
    except re.error:
        return []
    base_url = str(feed.get("url") or "")
    base = urllib.parse.urlparse(base_url)
    parser = _OfficialPageParser()
    parser.feed(content)
    result = []
    for raw in parser.links:
        url = urllib.parse.urljoin(base_url, raw)
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in ("http", "https") or parsed.hostname != base.hostname:
            continue
        if parsed.username or parsed.password:
            continue
        target = parsed.path + (("?" + parsed.query) if parsed.query else "")
        if not matcher.search(target):
            continue
        normalized = urllib.parse.urlunparse((parsed.scheme, parsed.netloc, parsed.path,
                                               parsed.params, parsed.query, ""))
        if normalized not in result:
            result.append(normalized)
    maximum = max(1, min(int(feed.get("maxPages") or 20), 50))
    return result[:maximum]


def _robots_allowed(url, allow_when_unavailable=False):
    parsed = urllib.parse.urlparse(url)
    robots_url = urllib.parse.urlunparse((parsed.scheme, parsed.netloc, "/robots.txt", "", "", ""))
    robot = urllib.robotparser.RobotFileParser()
    robot.set_url(robots_url)
    try:
        content, _status = job_enrichment.fetch_page(robots_url, timeout=10)
        robot.parse(content.splitlines())
        return robot.can_fetch(USER_AGENT, url), "robots_checked"
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return True, "robots_not_found"
        return bool(allow_when_unavailable), f"robots_http_{exc.code}"
    except Exception as exc:
        return bool(allow_when_unavailable), "robots_unavailable:" + str(exc)[:80]


def load_registry(path):
    with open(path, "r", encoding="utf-8") as handle:
        payload = json.load(handle)
    feeds = payload.get("feeds") if isinstance(payload, dict) else payload
    if not isinstance(feeds, list):
        raise ValueError("registry_feeds_required")
    result = []
    seen = set()
    for feed in feeds:
        if not isinstance(feed, dict):
            continue
        feed_id = str(feed.get("id") or "").strip()
        url = str(feed.get("url") or "").strip()
        if not feed_id or feed_id in seen or not job_enrichment._safe_public_url(url):
            continue
        seen.add(feed_id)
        result.append({**feed, "id": feed_id, "url": url})
    return result


def monitor_registry(path, limit=20, delay=1.0, dry_run=False):
    feeds = load_registry(path)[:max(1, min(int(limit), 200))]
    report = {"registered": len(feeds), "checked": 0, "blocked": 0, "failed": 0,
              "pagesChecked": 0, "pagesBlocked": 0, "found": 0, "new": 0,
              "changed": 0, "unchanged": 0, "dryRun": bool(dry_run)}
    for feed in feeds:
        source_id = "official:" + feed["id"]
        allowed, robots_state = _robots_allowed(feed["url"], bool(feed.get("allowWhenRobotsUnavailable")))
        if not allowed:
            report["blocked"] += 1
            if not dry_run:
                store.set_source_status(source_id, "unavailable", robots_state, job_count=0,
                                        success=False, capability="direct")
            continue
        try:
            content, _status = job_enrichment.fetch_page(feed["url"])
            jobs = parse_official_jobpostings(content, feed)
            report["pagesChecked"] += 1
            for detail_url in discover_job_urls(content, feed):
                page_allowed, _page_robots = _robots_allowed(
                    detail_url, bool(feed.get("allowWhenRobotsUnavailable")))
                if not page_allowed:
                    report["pagesBlocked"] += 1
                    continue
                try:
                    detail_content, _detail_status = job_enrichment.fetch_page(detail_url)
                    jobs.extend(parse_official_jobpostings(detail_content, {**feed, "url": detail_url}))
                    report["pagesChecked"] += 1
                except Exception:
                    report["failed"] += 1
                if delay:
                    time.sleep(max(0, min(float(delay), 5.0)))
            unique_jobs = {}
            for job in jobs:
                unique_jobs[(job.get("source_job_key"), job.get("job_id"))] = job
            jobs = list(unique_jobs.values())
            report["checked"] += 1
            report["found"] += len(jobs)
            if not dry_run:
                for job in jobs:
                    outcome = store.upsert_job(job)
                    report[outcome] = report.get(outcome, 0) + 1
                    store.upsert_source_occurrence(source_id, job["source_job_key"], job["job_id"])
                store.set_source_status(source_id, "live_ok", f"{robots_state}; schema.org JobPosting",
                                        job_count=len(jobs), success=True, capability="direct")
            if delay:
                time.sleep(max(0, min(float(delay), 5.0)))
        except Exception as exc:
            report["failed"] += 1
            if not dry_run:
                store.set_source_status(source_id, "error", str(exc)[:160], job_count=0,
                                        success=False, capability="direct")
    return report
