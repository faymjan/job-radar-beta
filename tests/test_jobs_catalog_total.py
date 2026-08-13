"""Jobs API catalog totals must come from the frozen generation, never a filter scan."""

from __future__ import annotations

import os
import sys
import unittest
from unittest import mock


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
if APP not in sys.path:
    sys.path.insert(0, APP)

import server  # noqa: E402


class JobsCatalogTotalTests(unittest.TestCase):
    def test_current_aggregate_wins(self):
        with mock.patch.object(
                server.store, "peek_cached_public_opportunity_total",
                return_value=48447) as cached:
            total = server._jobs_catalog_total(
                {"visibleRows": 48446}, {"stale": False}, hybrid=True,
                filtered=True, filtered_total=123)
        self.assertEqual(total, 48446)
        cached.assert_not_called()

    def test_filtered_request_uses_generation_cache(self):
        with mock.patch.object(
                server.store, "peek_cached_public_opportunity_total",
                return_value=48447) as cached:
            total = server._jobs_catalog_total(
                None, {"available": False}, hybrid=True,
                filtered=True, filtered_total=123)
        self.assertEqual(total, 48447)
        cached.assert_called_once_with(hybrid=True)

    def test_filtered_request_omits_unavailable_catalog_total(self):
        with mock.patch.object(
                server.store, "peek_cached_public_opportunity_total",
                return_value=None):
            total = server._jobs_catalog_total(
                {"visibleRows": 47000}, {"stale": True}, hybrid=True,
                filtered=True, filtered_total=123)
        self.assertIsNone(total)

    def test_unfiltered_total_is_safe_fallback(self):
        with mock.patch.object(
                server.store, "peek_cached_public_opportunity_total",
                return_value=None):
            total = server._jobs_catalog_total(
                None, {"available": False}, hybrid=True,
                filtered=False, filtered_total=48447)
        self.assertEqual(total, 48447)


if __name__ == "__main__":
    unittest.main()
