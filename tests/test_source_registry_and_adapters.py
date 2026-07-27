# -*- coding: utf-8 -*-
"""Company source registry, discovery and first-batch adapter regression."""
import json
import os
import shutil
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix="jrb_registry_")
os.environ.update({
    "DATABASE_BACKEND": "sqlite",
    "DATABASE_URL": "",
    "SESSION_SECRET": "x" * 24,
    "SIGN_SECRET": "y" * 24,
    "CSRF_SECRET": "z" * 24,
    "SYNC_SECRET": "s" * 24,
    "JOBRADAR_DATA_DIR": TMP,
})
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))

import ats_sources
import source_registry
import store


def main():
    try:
        assert source_registry.detect_ats("https://boards.greenhouse.io/acme/jobs/1")["ats_type"] == "greenhouse"
        assert source_registry.detect_ats("https://jobs.lever.co/acme/1")["tenant_key"] == "acme"
        assert source_registry.detect_ats("https://acme.wd5.myworkdayjobs.com/en-US/acme")["ats_type"] == "workday"
        assert source_registry.detect_ats("https://jobs.smartrecruiters.com/acme/1")["ats_type"] == "smartrecruiters"
        assert len(source_registry.adapter_catalog()) >= 15

        workday = ats_sources.parse_workday({
            "jobPostings": [{
                "title": "Backend Engineer",
                "externalPath": "/job/123",
                "locationsText": "上海",
                "bulletFields": {"requisitionId": "REQ-123", "team": "Engineering"},
            }],
        }, {
            "id": "acme", "provider": "workday", "board": "acme",
            "company": "Acme", "careersUrl": "https://acme.wd5.myworkdayjobs.com/acme",
            "industry": "软件", "companyNature": "外资企业",
        })
        smart = ats_sources.parse_smartrecruiters({
            "content": [{
                "id": "sr-1", "refNumber": "REQ-9", "name": "Product Manager",
                "location": {"city": "北京", "country": "中国"},
                "ref": "https://jobs.smartrecruiters.com/acme/sr-1",
            }],
        }, {
            "id": "acme-sr", "provider": "smartrecruiters", "board": "acme",
            "company": "Acme", "industry": "软件", "companyNature": "外资企业",
        })
        assert len(workday) == 1 and workday[0]["requisition_id"] == "REQ-123"
        assert len(smart) == 1 and smart[0]["source_job_id"] == "sr-1"

        store.init_db()
        registry = os.path.join(TMP, "first-batch.json")
        with open(registry, "w", encoding="utf-8") as handle:
            json.dump({"feeds": [
                {"id": "wd", "provider": "workday", "board": "acme", "company": "Acme",
                 "careersUrl": "https://acme.wd5.myworkdayjobs.com/acme",
                 "apiUrl": "https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/acme/jobs",
                 "industry": "软件", "companyNature": "外资企业"},
                {"id": "sr", "provider": "smartrecruiters", "board": "acme", "company": "Acme",
                 "evidenceUrl": "https://jobs.smartrecruiters.com/acme",
                 "industry": "软件", "companyNature": "外资企业"},
            ]}, handle, ensure_ascii=False)

        def fetcher(url, feed=None):
            if feed and feed["provider"] == "workday":
                return {"jobPostings": [{
                    "title": "Backend Engineer", "externalPath": "/job/123",
                    "locationsText": "上海", "bulletFields": {"requisitionId": "REQ-123"},
                }]}
            return {"content": [{
                "id": "sr-1", "refNumber": "REQ-9", "name": "Product Manager",
                "location": {"city": "北京", "country": "中国"},
                "ref": "https://jobs.smartrecruiters.com/acme/sr-1",
            }]}

        report = ats_sources.monitor_registry(registry, delay=0, fetcher=fetcher)
        assert report["checked"] == 2 and report["found"] == 2
        sources = {row["source_id"]: row for row in store.get_company_source_registry_rows()}
        assert sources["ats:workday:wd"]["ats_type"] == "workday"
        assert sources["ats:workday:wd"]["recruitmentRecords"] == 1
        assert sources["ats:smartrecruiters:sr"]["independentJobCount"] == 1 or \
               sources["ats:smartrecruiters:sr"]["atomicRecords"] == 1
        assert store.list_company_source_sync_runs("ats:workday:wd")[0]["state"] == "healthy"

        discovery_job = {
            "job_id": "discover-1", "company": "Discovery Co",
            "position": "Engineer", "apply_url": "https://jobs.lever.co/discovery/1",
            "sources": ["manual"],
        }
        store.upsert_job(discovery_job, source_records={"manual": discovery_job})
        discovery = source_registry.discover_from_existing_jobs()
        assert discovery["newCandidates"] >= 1
        lead_rows = [{
            "lead_key": f"td27_delivery:{index}",
            "company": "Lead Company" if index == 1 else f"Lead Company {index}",
            "industry": "软件",
            "company_nature": "民营企业",
            "batch": "校招",
            "jiebie": "2027届",
            "apply_url": (
                "https://jobs.lever.co/lead-company" if index == 1 else ""
            ),
        } for index in range(1, 7)]
        lead_result = store.upsert_source_company_leads(
            "td27_delivery", lead_rows
        )
        assert lead_result["rows"] == 6 and lead_result["new"] == 6
        suppressed = store.upsert_source_company_leads(
            "td27_delivery", lead_rows[:1]
        )
        assert suppressed["deactivationSuppressed"] is True
        assert suppressed["rows"] == 6
        store.refresh_company_source_assets()
        candidates = store.list_source_discovery_candidates("pending")
        assert any(item["detected_ats_type"] == "lever" for item in candidates)
        candidate_summary = store.count_source_discovery_candidates("pending")
        assert candidate_summary["total"] >= 1
        assert candidate_summary["companies"] >= 1
        assets = store.list_company_source_assets(page_size=20)
        discovery_asset = next(
            item for item in assets["items"] if item["company_name"] == "Discovery Co"
        )
        lead_asset = next(
            item for item in assets["items"] if item["company_name"] == "Lead Company"
        )
        assert discovery_asset["official_source_status"] == "ats_candidate"
        assert lead_asset["official_source_status"] == "ats_candidate"
        assert lead_asset["current_open_job_count"] == 0
        assert assets["summary"]["pending_candidate_evidence"] == candidate_summary["total"]
        assert assets["summary"]["pending_candidate_companies"] == candidate_summary["companies"]
        ingestion = store.get_source_ingestion_audit()
        delivery = next(
            item for item in ingestion["sources"]
            if item["sourceId"] == "td27_delivery"
        )
        assert delivery["rawRecords"] == 6
        assert delivery["companies"] == 6
        assert delivery["companyLeadRecords"] == 6
        managed_delivery = next(
            item for item in store.get_source_management_rows()
            if item["sourceId"] == "td27_delivery"
        )
        assert managed_delivery["companyLeadCount"] == 6
        c = store.conn()
        c.execute("DELETE FROM job_source_records")
        c.commit()
        c.close()
        store.refresh_company_source_assets()
        preserved = store.list_company_source_assets(status="historical_preserved", page_size=20)
        remaining = store.list_company_source_assets(page_size=20)
        assert preserved["total"] + remaining["summary"]["current_assets"] == \
               assets["summary"]["total"]
        print("[OK] 五类首批 ATS 契约、企业来源注册表、发现审核池和健康审计通过")
        return 0
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
