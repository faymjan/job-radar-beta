#!/usr/bin/env python3
"""Level-1 automation readiness contracts; scheduler remains disabled."""

from pathlib import Path
import shutil
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import daily_data_automation as automation


class DailyDataAutomationTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="daily-automation-")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_readiness_freezes_manual_release_and_scheduler_off(self):
        report = automation.readiness_report({})
        self.assertFalse(report["scheduler_enabled"])
        self.assertEqual(report["scheduler_timezone"], "Asia/Shanghai")
        self.assertEqual(report["scan_overlap_guard"], "PASS")
        self.assertEqual(report["retry_idempotency"], "PASS")
        self.assertEqual(report["cursor_advance_atomicity"], "PASS")
        self.assertEqual(report["release_mode"], "MANUAL_APPROVAL")
        self.assertFalse(report["automatic_apply"])

    def test_nonblocking_single_flight_rejects_overlap(self):
        path = Path(self.root, "daily.lock")
        with automation.SingleFlightLock(path):
            with self.assertRaisesRegex(automation.AutomationError,
                                        "SCAN_ALREADY_RUNNING"):
                with automation.SingleFlightLock(path):
                    pass


if __name__ == "__main__":
    unittest.main()
