#!/usr/bin/env python3
"""Local contracts for persistent, reusable governance facts."""

import os
import sys
import tempfile
import unittest
import zipfile
from io import BytesIO
from unittest import mock


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
sys.path.insert(0, APP)


class PersistentGovernanceFactTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data_dir = tempfile.mkdtemp(prefix="jobradar-governance-facts-")
        os.environ.update({
            "DATABASE_BACKEND": "sqlite",
            "DATABASE_URL": "",
            "JOBRADAR_DATA_DIR": cls.data_dir,
            "SESSION_SECRET": "governance-facts-session-secret",
            "SIGN_SECRET": "governance-facts-sign-secret",
            "CSRF_SECRET": "governance-facts-csrf-secret",
            "SYNC_SECRET": "governance-facts-sync-secret",
            "SECURE_COOKIE": "0",
        })
        import governance_exports
        import governance_facts
        import company_public_quality
        import store
        cls.exports = governance_exports
        cls.facts = governance_facts
        cls.company_quality = company_public_quality
        cls.store = store
        store.init_db()
        cls._seed_filter_fixture()

    @classmethod
    def _seed_filter_fixture(cls):
        """Create two public opportunities with independent fact states."""
        store = cls.store
        for job_id, company, location, industry in (
            ("gov-filter-job", "治理筛选甲", "原始地点", "原始行业"),
            ("gov-filter-pending", "治理筛选乙", "北京", "行业乙"),
            ("gov-filter-pending-nature", "治理筛选丙", "杭州", "行业丙"),
            ("gov-filter-unsafe-location", "治理筛选丁", "optzjDOEkv", "行业丁"),
        ):
            assert store.upsert_job({
                "job_id": job_id,
                "company": company,
                "position": "治理测试工程师",
                "location": location,
                "industry": industry,
                "requirements": "公开岗位要求",
                "apply_url": "https://example.test/" + job_id,
                "deadline_at": "2099-12-31",
                "sources": ["official"],
            }) == "new"
        now = store.now_iso()
        connection = store.conn()
        for company in ("治理筛选甲", "治理筛选乙", "治理筛选丙", "治理筛选丁"):
            employer_id = store.company_key(company)
            connection.execute(
                """INSERT INTO employer_entities(
                    employer_id,canonical_name,industry,employer_status,mapping_status,
                    public_quality_status,public_quality_rule_version,public_tier,
                    public_tier_rule_version,recruitment_regions,created_at,updated_at)
                   VALUES(?,?,?,'ACTIVE','MAPPED','PUBLIC_READY',?,'B',?,? ,?,?)""",
                (
                    employer_id,
                    company,
                    {"治理筛选甲": "原始行业", "治理筛选乙": "行业乙"}.get(
                        company, "行业丙"),
                    cls.company_quality.RULE_VERSION,
                    cls.company_quality.TIER_RULE_VERSION,
                    '["北京"]',
                    now,
                    now,
                ),
            )
        connection.commit()
        connection.close()

        # The first company has all three confirmed facts. The second keeps
        # industry and HQ unresolved while its enterprise nature is confirmed;
        # this proves one pending field cannot invalidate another field.
        store.upsert_governance_fact(
            "company", store.company_key("治理筛选甲"), "industry", "人工智能",
            source_type="manual", source_ref="gov-fixture",
            evidence={"value": "人工智能"},
        )
        store.upsert_governance_fact(
            "company", store.company_key("治理筛选甲"), "enterprise_nature", "民企",
            source_type="manual", source_ref="gov-fixture",
            evidence={"value": "民营企业"},
        )
        store.upsert_governance_fact(
            "company", store.company_key("治理筛选甲"), "hq_location", "深圳",
            source_type="manual", source_ref="gov-fixture",
            evidence={"value": "深圳"},
        )
        store.upsert_governance_fact(
            "job", "gov-filter-job", "job_work_location", "广州",
            source_type="manual", source_ref="gov-fixture",
            evidence={"value": "广州"},
        )
        store.upsert_governance_fact(
            "job", "gov-filter-pending", "job_work_location", "",
            source_type="review", source_ref="gov-fixture",
            evidence={"pending": True}, review_required=True,
        )
        store.upsert_governance_fact(
            "company", store.company_key("治理筛选乙"), "industry", "",
            source_type="review", source_ref="gov-fixture",
            evidence={"pending": True}, review_required=True,
        )
        store.upsert_governance_fact(
            "company", store.company_key("治理筛选乙"), "enterprise_nature", "央企",
            source_type="manual", source_ref="gov-fixture",
            evidence={"value": "央企"},
        )
        store.upsert_governance_fact(
            "company", store.company_key("治理筛选丙"), "enterprise_nature", "",
            source_type="review", source_ref="gov-fixture",
            evidence={"pending": True}, review_required=True,
        )
        store.upsert_governance_fact(
            "company", store.company_key("治理筛选乙"), "hq_location", "",
            source_type="review", source_ref="gov-fixture",
            evidence={"pending": True}, review_required=True,
        )

    def test_normalization_is_deterministic(self):
        self.assertEqual(self.facts.normalize_industry("  软件 "), "互联网/软件")
        self.assertEqual(self.facts.normalize_location("上海 / 上海,杭州"), "上海、杭州")
        self.assertEqual(self.facts.normalize_enterprise_nature("民企"), "民营企业")
        self.assertEqual(
            self.facts.evidence_hash("manual", "source-1", {"b": 2, "a": 1}),
            self.facts.evidence_hash("manual", "source-1", {"a": 1, "b": 2}),
        )

    def test_same_evidence_reuses_version_and_material_change_increments(self):
        first = self.store.upsert_governance_fact(
            "company", "co-reuse", "industry", "软件",
            source_type="manual", source_ref="source-1", evidence={"value": "软件"},
        )
        same = self.store.upsert_governance_fact(
            "company", "co-reuse", "industry", "软件",
            source_type="manual", source_ref="source-1", evidence={"value": "软件"},
        )
        changed = self.store.upsert_governance_fact(
            "company", "co-reuse", "industry", "金融",
            source_type="manual", source_ref="source-2", evidence={"value": "金融"},
        )
        self.assertEqual(first["version"], same["version"])
        self.assertEqual(same["decision"], self.facts.REUSE_EXISTING_GOVERNANCE)
        self.assertEqual(changed["version"], first["version"] + 1)
        self.assertEqual(changed["decision"], self.facts.MATERIAL_EVIDENCE_CHANGED)

    def test_field_statuses_are_independent(self):
        self.store.upsert_governance_fact(
            "company", "co-independent", "industry", "软件",
            source_type="manual", source_ref="i", evidence={"ok": True},
        )
        self.store.upsert_governance_fact(
            "company", "co-independent", "hq_location", "",
            source_type="review", source_ref="i", evidence={"pending": True},
            review_required=True,
        )
        facts = self.store.get_governance_facts("company", "co-independent")
        self.assertEqual(facts["industry"]["status"], self.facts.STATUS_CONFIRMED)
        self.assertEqual(facts["hq_location"]["status"], self.facts.STATUS_PENDING)

    def test_confirmed_facts_drive_job_filters_and_effective_projection(self):
        rows, total, _, _ = self.store.search_job_opportunities(
            {"industry": "人工智能"}, page=1, page_size=20)
        self.assertEqual(total, 1)
        self.assertEqual(rows[0]["job_id"], "gov-filter-job")
        self.assertEqual(rows[0]["industry"], "人工智能")
        self.assertEqual(rows[0]["industry_status"], self.facts.STATUS_CONFIRMED)

        rows, total, _, _ = self.store.search_job_opportunities(
            {"enterprise_nature": "民营企业"}, page=1, page_size=20)
        self.assertEqual(total, 1)
        self.assertEqual(rows[0]["enterprise_nature"], "民营企业")
        self.assertEqual(rows[0]["enterprise_nature_status"], "MANUAL_CONFIRMED")

        rows, total, _, _ = self.store.search_job_opportunities(
            {"location": "广州"}, page=1, page_size=20)
        self.assertEqual(total, 1)
        self.assertEqual(rows[0]["job_id"], "gov-filter-job")
        self.assertEqual(rows[0]["location"], "广州")
        self.assertEqual(rows[0]["job_work_location_status"], self.facts.STATUS_CONFIRMED)
        # A confirmed work location replaces the raw location for filtering;
        # the old raw value must not create a false positive.
        _, raw_total, _, _ = self.store.search_job_opportunities(
            {"location": "原始地点"}, page=1, page_size=20)
        self.assertEqual(raw_total, 0)

    def test_hybrid_slim_projection_keeps_location_status(self):
        """The PostgreSQL fast list path needs this status after slim projection."""
        connection = self.store.conn()
        try:
            cte = self.store._opportunity_cte(
                hybrid=True,
                slim=True,
                governance_facts_available=True,
            )
            row = connection.execute(
                cte + " SELECT job_work_location_status,"
                "job_work_location_governance_fact_present FROM opportunities "
                "WHERE job_id=?",
                ("gov-filter-job",),
            ).fetchone()
        finally:
            connection.close()
        self.assertIsNotNone(row)
        self.assertEqual(row["job_work_location_status"], self.facts.STATUS_CONFIRMED)
        self.assertEqual(row["job_work_location_governance_fact_present"], 1)

    def test_company_catalog_location_aggregation_uses_native_postgres_sql(self):
        """Filtered catalog reads must not use the quadratic compat aggregate."""
        with mock.patch.object(self.store.db, "database_backend",
                               return_value="postgresql"):
            postgres_sql = self.store._company_job_locations_aggregate_sql()
            catalog_sql = self.store._employer_catalog_cte(hybrid=True)
        self.assertIn("STRING_AGG(DISTINCT company_jobs.location,',')", postgres_sql)
        self.assertIn("STRING_AGG(DISTINCT company_jobs.location,',')", catalog_sql)
        self.assertNotIn("GROUP_CONCAT(DISTINCT company_jobs.location)", postgres_sql)

        with mock.patch.object(self.store.db, "database_backend",
                               return_value="sqlite"):
            sqlite_sql = self.store._company_job_locations_aggregate_sql()
        self.assertIn("GROUP_CONCAT(DISTINCT company_jobs.location)", sqlite_sql)
        self.assertNotIn("STRING_AGG", sqlite_sql)

    def test_hybrid_list_path_projects_location_fact_marker(self):
        """The public list SQL must carry the marker into Hybrid overlay rows."""
        import hybrid_jobs
        import server
        assets = {
            "gov-filter-job": {
                "canonical_job_id": "canonical-list-governance-fixture",
                "canonical_location": "opt_internal_location_token",
                "source_count": 1,
                "quality_score": 90,
                "quality_level": "A",
            }
        }
        rows, total, _, _ = self.store.search_job_opportunities(
            {"_job_ids": ["gov-filter-job"]}, page=1, page_size=20,
            hybrid=True, list_view=True)
        self.assertEqual(total, 1)
        self.assertEqual(rows[0]["job_work_location_governance_fact_present"], 1)
        with mock.patch.object(hybrid_jobs, "_canonical_rows", return_value=assets):
            overlaid, _ = hybrid_jobs.overlay_rows(rows)
        self.assertEqual(overlaid[0]["location"], "广州")
        public = server._job_public(overlaid[0], list_view=True)
        self.assertEqual(public["location"], "广州")
        self.assertNotIn("job_work_location_governance_fact_present", public)

    def test_hybrid_overlay_preserves_confirmed_work_location(self):
        """Fusion's raw location must not replace a confirmed P1 fact."""
        import hybrid_jobs
        row = {
            "job_id": "gov-filter-job",
            "position": "治理测试工程师",
            "location": "广州",
            "job_work_location_status": self.facts.STATUS_CONFIRMED,
            "job_work_location_governance_fact_present": 1,
            "requirements": "公开岗位要求",
            "apply_url": "https://example.test/gov-filter-job",
        }
        asset = {
            "gov-filter-job": {
                "canonical_job_id": "canonical-governance-fixture",
                "canonical_title": "治理后的标题",
                "canonical_location": "opt_internal_location_token",
                "requirement": "治理后的要求",
                "application_url": "https://example.test/governed",
                "source_count": 1,
                "quality_score": 90,
                "quality_level": "A",
                "last_seen_at": "2099-01-01T00:00:00+00:00",
                "official_url": "",
            }
        }
        with mock.patch.object(hybrid_jobs, "_canonical_rows", return_value=asset):
            rows, metadata = hybrid_jobs.overlay_rows([row])
        self.assertEqual(metadata["overlayCount"], 1)
        self.assertEqual(rows[0]["location"], "广州")
        import server
        public = server._job_public(rows[0])
        self.assertEqual(public["location"], "广州")
        self.assertEqual(public["job_work_location_status"], self.facts.STATUS_CONFIRMED)
        self.assertEqual(rows[0]["position"], "治理后的标题")
        self.assertEqual(rows[0]["requirements"], "治理后的要求")

        asset["gov-filter-job"]["canonical_location"] = "北京"
        with mock.patch.object(hybrid_jobs, "_canonical_rows", return_value=asset):
            rows, _ = hybrid_jobs.overlay_rows([row])
        self.assertEqual(rows[0]["location"], "广州")

    def test_hybrid_overlay_preserves_pending_location_and_legacy_fallback(self):
        """Only a job with no location fact may use a safe canonical location."""
        import hybrid_jobs
        import server
        assets = {
            "pending-location": {
                "canonical_job_id": "canonical-pending",
                "canonical_location": "北京",
                "source_count": 1,
                "quality_score": 90,
                "quality_level": "A",
            },
            "legacy-location": {
                "canonical_job_id": "canonical-legacy",
                "canonical_location": "苏州",
                "source_count": 1,
                "quality_score": 90,
                "quality_level": "A",
            },
        }
        rows = [{
            "job_id": "pending-location",
            "company": "治理筛选乙",
            "position": "工程师",
            "location": self.facts.JOB_LOCATION_PENDING_LABEL,
            "job_work_location_status": self.facts.STATUS_PENDING,
            "job_work_location_governance_fact_present": 1,
        }, {
            "job_id": "legacy-location",
            "company": "旧版公司",
            "position": "工程师",
            "location": "原始地点",
            "job_work_location_status": self.facts.STATUS_CONFIRMED,
            "job_work_location_governance_fact_present": 0,
        }]
        with mock.patch.object(hybrid_jobs, "_canonical_rows", return_value=assets):
            overlaid, _ = hybrid_jobs.overlay_rows(rows)
        self.assertEqual(overlaid[0]["location"], self.facts.JOB_LOCATION_PENDING_LABEL)
        self.assertEqual(server._job_public(overlaid[0])["location"],
                         self.facts.JOB_LOCATION_PENDING_LABEL)
        self.assertEqual(overlaid[1]["location"], "苏州")
        public_legacy = server._job_public(overlaid[1])
        self.assertEqual(public_legacy["location"], "苏州")
        self.assertNotIn("job_work_location_governance_fact_present", public_legacy)

    def test_unsafe_legacy_location_fails_closed_and_cannot_match_city_filters(self):
        """An ungoverned option token is pending, never a concrete city."""
        import hybrid_jobs
        import server
        unsafe = {
            "job_id": "gov-filter-unsafe-location",
            "company": "治理筛选丁",
            "position": "工程师",
            "location": "optzjDOEkv",
            "job_work_location_status": self.facts.STATUS_CONFIRMED,
            "job_work_location_governance_fact_present": 0,
        }
        public = server._job_public(unsafe)
        self.assertEqual(public["location"], self.facts.JOB_LOCATION_PENDING_LABEL)
        self.assertEqual(public["job_work_location_status"], self.facts.STATUS_PENDING)

        # Unsafe canonical data must not replace an otherwise safe legacy
        # location, preserving the filter/display contract for that fallback.
        asset = {
            "gov-filter-unsafe-location": {
                "canonical_job_id": "canonical-unsafe-location",
                "canonical_location": "optzjDOEkv",
                "source_count": 1,
                "quality_score": 90,
                "quality_level": "A",
            }
        }
        safe_legacy = dict(unsafe, location="上海")
        with mock.patch.object(hybrid_jobs, "_canonical_rows", return_value=asset):
            overlaid, _ = hybrid_jobs.overlay_rows([safe_legacy])
        self.assertEqual(overlaid[0]["location"], "上海")

        for city in ("上海", "北京"):
            rows, total, _, _ = self.store.search_job_opportunities(
                {"_job_ids": ["gov-filter-unsafe-location"], "location": city},
                page=1, page_size=20, hybrid=True)
            self.assertEqual(rows, [])
            self.assertEqual(total, 0)

    def test_public_serialization_keeps_industry_and_nature_fact_precedence(self):
        """Hybrid does not project these facts; the public boundary owns them."""
        import server
        confirmed = server._job_public({
            "company": "治理筛选甲", "position": "工程师", "location": "上海",
            "canonical_employer_id": "confirmed-nature-entity",
            "canonical_employer_name": "治理筛选甲", "entity_type": "OTHER",
            "industry": "金融", "governance_industry": "人工智能",
            "governance_industry_status": self.facts.STATUS_CONFIRMED,
            "enterprise_nature": "民营企业",
            "enterprise_nature_status": "MANUAL_CONFIRMED",
        })
        self.assertEqual(confirmed["industry"], "人工智能")
        self.assertEqual(confirmed["enterprise_nature"], "民营企业")
        pending = server._job_public({
            "company": "治理筛选丙", "position": "工程师", "location": "上海",
            "canonical_employer_id": "pending-nature-entity",
            "canonical_employer_name": "治理筛选丙", "entity_type": "OTHER",
            "industry": "金融", "governance_industry": None,
            "governance_industry_status": self.facts.STATUS_PENDING,
            "enterprise_nature": "民营企业",
            "enterprise_nature_status": "PENDING_REVIEW",
        })
        self.assertEqual(pending["industry"], self.facts.INDUSTRY_PENDING_LABEL)
        self.assertIsNone(pending["enterprise_nature"])
        self.assertEqual(pending["enterprise_nature_display"], "企业性质待确认")
        self.assertEqual(pending["company_nature"], "企业性质待确认")

    def test_public_serialization_never_blanks_pending_core_fields(self):
        import server
        job = server._job_public({
            "job_id": "pending-core-job",
            "company": "待确认字段公司",
            "position": "工程师",
            "location": None,
            "job_work_location_status": "PENDING_REVIEW",
            "industry": "",
            "industry_status": "UNRESOLVED",
            "enterprise_nature": None,
            "enterprise_nature_status": "PENDING_REVIEW",
        }, list_view=True)
        self.assertEqual(job["location"], self.facts.JOB_LOCATION_PENDING_LABEL)
        self.assertEqual(job["industry"], self.facts.INDUSTRY_PENDING_LABEL)
        self.assertEqual(job["enterprise_nature_display"], "企业性质待确认")
        self.assertEqual(job["company_nature"], "企业性质待确认")

        company = server._company_public({
            "company_key": "pending-core-company",
            "company": "待确认字段公司",
            "industry": None,
            "industry_status": "PENDING_REVIEW",
            "enterprise_nature": None,
            "enterprise_nature_status": "PENDING_REVIEW",
            "public_job_count": 1,
        })
        self.assertEqual(company["industry"], self.facts.INDUSTRY_PENDING_LABEL)
        self.assertEqual(company["enterprise_nature_display"], "企业性质待确认")
        self.assertEqual(company["company_nature"], "企业性质待确认")
        self.assertEqual(company["ownership_type"], "企业性质待确认")

    def test_internal_identifiers_never_become_core_field_fallbacks(self):
        import server
        public = server._job_public({
            "job_id": "unsafe-core-job",
            "company": "安全公司",
            "position": "工程师",
            "location": "optLocation123",
            "job_work_location_status": "CONFIRMED",
            "industry": "org_internal_industry",
            "industry_status": "CONFIRMED",
            "enterprise_nature": "co_internal_nature",
            "enterprise_nature_status": "MANUAL_CONFIRMED",
        })
        self.assertEqual(public["location"], self.facts.JOB_LOCATION_PENDING_LABEL)
        self.assertEqual(public["industry"], self.facts.INDUSTRY_PENDING_LABEL)
        self.assertEqual(public["enterprise_nature_display"], "企业性质待确认")

    def test_legacy_projection_preserves_values_without_fact_aliases(self):
        # During additive migration, a 0029 query has no governance alias
        # columns.  It must continue serving legacy values until the new app
        # projection is active; otherwise migration-first would blank the UI.
        import server
        item = server._job_public({
            "company": "旧版公司",
            "position": "工程师",
            "location": "上海",
            "industry": "制造业",
            "company_nature": "民营企业",
            "industry_basis": "legacy",
            "company_nature_basis": "legacy",
        })
        self.assertEqual(item["industry"], "制造业")
        self.assertEqual(item["industry_status"], "CONFIRMED")
        self.assertEqual(item["location"], "上海")
        self.assertEqual(item["job_work_location_status"], "CONFIRMED")

    def test_legacy_projection_preserves_values_when_aliases_are_null(self):
        # The old CTE shape still names the new aliases, but emits NULL for
        # each one when governance_facts is unavailable.
        import server
        item = server._job_public({
            "company": "旧版 SQL 公司",
            "position": "分析师",
            "location": "北京",
            "industry": "金融/银行",
            "company_nature": "民营企业",
            "industry_basis": "legacy",
            "company_nature_basis": "legacy",
            "governance_industry": None,
            "governance_industry_status": None,
            "job_work_location_status": None,
        })
        self.assertEqual(item["industry"], "金融/银行")
        self.assertEqual(item["industry_status"], "CONFIRMED")
        self.assertEqual(item["location"], "北京")
        self.assertEqual(item["job_work_location_status"], "CONFIRMED")

    def test_company_filters_and_statuses_are_field_scoped(self):
        rows, total, _, _ = self.store.list_companies(
            "governance-filter-user", industry="人工智能", page=1, page_size=20)
        self.assertEqual(total, 1)
        self.assertEqual(rows[0]["industry"], "人工智能")
        self.assertEqual(rows[0]["industry_status"], self.facts.STATUS_CONFIRMED)
        detail = self.store.get_company_catalog(
            "governance-filter-user", self.store.company_key("治理筛选甲"))
        self.assertEqual(detail["company"]["industry"], "人工智能")
        self.assertEqual(
            detail["company"]["industry_status"], self.facts.STATUS_CONFIRMED)
        self.assertEqual(detail["company"]["enterprise_nature"], "民营企业")

        pending_detail = self.store.get_company_catalog(
            "governance-filter-user", self.store.company_key("治理筛选乙"))
        self.assertEqual(
            pending_detail["company"]["industry"],
            self.facts.INDUSTRY_PENDING_LABEL)
        self.assertEqual(
            pending_detail["company"]["industry_status"],
            self.facts.STATUS_PENDING)

        rows, total, _, _ = self.store.list_companies(
            "governance-filter-user", enterprise_nature="民营企业", page=1, page_size=20)
        self.assertEqual(total, 1)
        self.assertEqual(rows[0]["enterprise_nature"], "民营企业")
        self.assertEqual(rows[0]["enterprise_nature_status"], "MANUAL_CONFIRMED")
        self.assertEqual(rows[0]["governance_enterprise_nature_status"], self.facts.STATUS_CONFIRMED)

        rows, total, _, _ = self.store.list_companies(
            "governance-filter-user", company_location="深圳", page=1, page_size=20)
        self.assertEqual(total, 1)
        self.assertEqual(rows[0]["hq_location_status"], self.facts.STATUS_CONFIRMED)

        pending = self.store.get_governance_facts(
            "company", self.store.company_key("治理筛选乙"))
        self.assertEqual(pending["industry"]["status"], self.facts.STATUS_PENDING)
        self.assertEqual(pending["enterprise_nature"]["status"], self.facts.STATUS_CONFIRMED)
        rows, total, _, _ = self.store.list_companies(
            "governance-filter-user", enterprise_nature="央企", page=1, page_size=20)
        self.assertEqual(total, 1)
        self.assertEqual(rows[0]["industry_status"], self.facts.STATUS_PENDING)

        self.assertEqual(rows[0]["enterprise_nature"], "央企")

        facets = self.store.get_company_filter_facets(hybrid=False)
        self.assertIn("待确认", facets["companyNatures"])
        self.assertNotIn("原始企业性质", facets["companyNatures"])

    def test_company_governance_projection_is_set_based(self):
        """Company filters must not execute a fact lookup per company row."""
        projection = self.store._company_governance_projection_cte()
        self.assertIn("GROUP BY subject_id", projection)
        self.assertIn("confirmed_industry", projection)
        self.assertIn("confirmed_enterprise_nature", projection)
        self.assertIn("confirmed_hq_location", projection)
        self.assertNotIn("e.employer_id", projection)

    def test_xlsx_export_is_valid_and_contains_headers(self):
        body = self.exports.unresolved_review_xlsx([{
            "subject_type": "job", "subject_id": "j-1", "field_name": "job_work_location",
            "normalized_value": "上海", "status": "PENDING_REVIEW",
        }], "job_work_location")
        with zipfile.ZipFile(BytesIO(body)) as archive:
            sheet = archive.read("xl/worksheets/sheet1.xml").decode("utf-8")
            self.assertIn("job_work_location", sheet)
            self.assertIn("normalized_value", sheet)

    def test_migration_registry_includes_0030(self):
        from db.migrations.postgres import MIGRATIONS
        self.assertEqual(MIGRATIONS[-1], "v0030_persistent_governance_facts")


if __name__ == "__main__":
    unittest.main()
