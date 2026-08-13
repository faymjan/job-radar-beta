"""Generation-bound public quality ordering keeps PostgreSQL paging bounded."""

from __future__ import annotations

import os
import sys
import unittest
from unittest import mock


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
if APP not in sys.path:
    sys.path.insert(0, APP)

import store  # noqa: E402


class _Result:
    def __init__(self, rows=()):
        self.rows = list(rows)

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return list(self.rows)


class _PreloadConnection:
    def __init__(self):
        self.statements = []
        self.closed = False

    def execute(self, statement, params=()):
        text = str(statement)
        self.statements.append(text)
        if "catalog_data_generation" in text:
            return _Result(({"value": "37"},))
        if "preload_rank_inputs AS MATERIALIZED" in text:
            return _Result((
                {"job_id": "job-b", "recruiting_organization_id": "org-1",
                 "information_completeness": 90, "company_quality_rank": 1,
                 "canonical_enterprise_nature": "民营企业",
                 "enterprise_nature_status": "SAFE_NORMALIZED"},
                {"job_id": "job-a", "recruiting_organization_id": "org-1",
                 "information_completeness": 80, "company_quality_rank": 2,
                 "canonical_enterprise_nature": None,
                 "enterprise_nature_status": "PENDING_REVIEW"},
            ))
        if "SELECT e.employer_id AS internal_value" in text:
            return _Result(({"internal_value": "company-1"},))
        return _Result()

    def close(self):
        self.closed = True


class _SearchConnection:
    def __init__(self):
        self.calls = []
        self.closed = False

    def execute(self, statement, params=()):
        text = str(statement)
        self.calls.append((text, list(params)))
        if "catalog_search_ranked AS MATERIALIZED" in text:
            return _Result((
                {"job_id": "job-b", "information_completeness": 88,
                 "company_quality_rank": 1, "search_relevance": 0,
                 "__catalog_total": 2},
                {"job_id": "job-a", "information_completeness": 91,
                 "company_quality_rank": 1, "search_relevance": 6,
                 "__catalog_total": 2},
            ))
        if "jobs.job_id IN ('job-b','job-a')" in text:
            # Return the opposite database order to prove candidate order wins.
            return _Result((
                {"job_id": "job-a", "company": "甲公司", "position": "工程师"},
                {"job_id": "job-b", "company": "乙公司", "position": "上海工程师"},
            ))
        return _Result()

    def close(self):
        self.closed = True


class PublicJobQualityCacheTests(unittest.TestCase):
    def setUp(self):
        store._PUBLIC_OPPORTUNITY_QUALITY_ORDER_CACHE.clear()
        store._PUBLIC_OPPORTUNITY_TOTAL_CACHE.clear()

    def test_postgres_preload_builds_generation_bound_order(self):
        connection = _PreloadConnection()
        with mock.patch.object(store, "conn", return_value=connection), \
                mock.patch.object(store.db, "database_backend", return_value="postgresql"), \
                mock.patch.object(
                    store.public_references, "replace_preloaded_references",
                    return_value={"preload_count": 4}) as replace:
            metrics = store.preload_public_references(hybrid=True)

        self.assertEqual(metrics["preload_count"], 4)
        self.assertTrue(connection.closed)
        self.assertIn("SET LOCAL work_mem='128MB'", connection.statements)
        self.assertIn("SET LOCAL jit=off", connection.statements)
        self.assertTrue(any("preload_rank_inputs AS MATERIALIZED" in item
                            for item in connection.statements))
        replace.assert_called_once_with({
            "job": ["job-b", "job-a"],
            "organization": ["org-1"],
            "company": ["company-1"],
        })
        with mock.patch.object(store, "get_catalog_data_generation", return_value="37"):
            page = store._cached_public_quality_page(True, 1, 1)
        self.assertEqual(page["job_ids"], ("job-b",))
        self.assertEqual(page["metadata"]["job-b"]["information_completeness"], 90)
        self.assertEqual(page["total"], 2)
        with mock.patch.object(store, "get_catalog_data_generation", return_value="37"):
            nature_page = store._cached_public_quality_page(
                True, 1, 40, {"enterprise_nature": "民营企业"})
        self.assertEqual(nature_page["job_ids"], ("job-b",))
        self.assertEqual(nature_page["total"], 1)

    def test_generation_change_invalidates_cached_order(self):
        store._PUBLIC_OPPORTUNITY_QUALITY_ORDER_CACHE[("37", True)] = {
            "order": ("job-b",), "metadata": {"job-b": {
                "information_completeness": 90,
                "company_quality_rank": 1,
                "enterprise_nature": "民营企业",
                "enterprise_nature_status": "SAFE_NORMALIZED",
            }}}
        with mock.patch.object(store, "get_catalog_data_generation", return_value="38"):
            self.assertIsNone(store._cached_public_quality_page(True, 1, 40))

    def test_generation_bound_public_total_never_falls_back_to_scan(self):
        store._PUBLIC_OPPORTUNITY_TOTAL_CACHE[("37", True)] = 48447
        with mock.patch.object(store, "get_catalog_data_generation", return_value="37"):
            self.assertEqual(store.peek_cached_public_opportunity_total(True), 48447)
        with mock.patch.object(store, "get_catalog_data_generation", return_value="38"):
            self.assertIsNone(store.peek_cached_public_opportunity_total(True))

    def test_postgres_keyword_quality_uses_narrow_candidates_then_hydrates_page(self):
        connection = _SearchConnection()
        with mock.patch.object(store, "conn", return_value=connection), \
                mock.patch.object(store.db, "database_backend", return_value="postgresql"), \
                mock.patch.object(store, "peek_cached_job_catalog_stats",
                                  return_value=(None, {"stale": False})):
            rows, total, page, page_size = store.search_job_opportunities(
                {"keyword": "上海", "sort": "quality"}, 1, 12,
                hybrid=False, list_view=True)

        self.assertEqual([row["job_id"] for row in rows], ["job-b", "job-a"])
        self.assertEqual(total, 2)
        self.assertEqual((page, page_size), (1, 12))
        self.assertTrue(connection.closed)
        statements = [statement for statement, _ in connection.calls]
        self.assertIn("SET LOCAL work_mem='128MB'", statements)
        self.assertIn("SET LOCAL jit=off", statements)
        candidate_calls = [call for call in connection.calls
                           if "catalog_search_ranked AS MATERIALIZED" in call[0]]
        self.assertEqual(len(candidate_calls), 1)
        candidate_sql, candidate_params = candidate_calls[0]
        self.assertIn("COUNT(*) OVER() AS __catalog_total", candidate_sql)
        self.assertIn("ORDER BY search_relevance,", candidate_sql)
        self.assertIn("ROW_NUMBER() OVER", candidate_sql)
        self.assertIn("LIMIT ? OFFSET ?", candidate_sql)
        self.assertEqual(candidate_params[:5], ["上海"] * 5)
        self.assertEqual(candidate_params[13:27], ["%上海%"] * 14)
        self.assertEqual(candidate_params[-2:], [12, 0])
        for search_surface in (
                "opp.job_display_subject LIKE ?",
                "opp.canonical_employer_name LIKE ?",
                "opp.source_display_subject LIKE ?",
                "opp.recruiting_organization_name LIKE ?",
                "search_alias.alias_name LIKE ?",
                "opp.position LIKE ?", "opp.position_scope LIKE ?",
                "opp.location LIKE ?", "opp.requirements LIKE ?",
                "e.description LIKE ?", "t.company_zh LIKE ?",
                "t.position_zh LIKE ?", "t.location_zh LIKE ?",
                "t.requirements_zh LIKE ?"):
            self.assertIn(search_surface, candidate_sql)
        hydrate_calls = [call for call in connection.calls
                         if "jobs.job_id IN ('job-b','job-a')" in call[0]]
        self.assertEqual(len(hydrate_calls), 1)
        self.assertNotIn("COUNT(*) OVER()", hydrate_calls[0][0])
        self.assertEqual(hydrate_calls[0][1], ["%上海%"] * 14)
        self.assertFalse(any(
            statement.lstrip().startswith("WITH") and "SELECT COUNT(*)" in statement
            and "catalog_search_ranked" not in statement
            for statement in statements))

    def test_preselected_hybrid_projection_is_bounded_and_fail_closed(self):
        with mock.patch.object(store.db, "database_backend", return_value="postgresql"):
            sql = store._opportunity_cte(
                hybrid=True, slim=True,
                selected_job_ids=("job-a", "op_quote'bounded"),
                preselected_hybrid=True,
            )
        self.assertIn("jobs.job_id IN ('job-a','op_quote''bounded')", sql)
        self.assertIn("o.opening_id IN ('job-a','op_quote''bounded')", sql)
        self.assertIn("subject_fallback_candidates", sql)
        self.assertNotIn("confirmed_job_members_raw", sql)
        with mock.patch.object(store.db, "database_backend", return_value="postgresql"):
            with self.assertRaisesRegex(ValueError, "require selected job IDs"):
                store._opportunity_cte(
                    hybrid=True, slim=True, preselected_hybrid=True)


if __name__ == "__main__":
    unittest.main()
