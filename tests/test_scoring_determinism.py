#!/usr/bin/env python3
"""Cross-process determinism regression for machine-generated match evidence."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]

CHILD = r"""
import json
import os
import sys

root, data_dir = sys.argv[1:]
os.environ.update({
    "DATABASE_BACKEND": "sqlite",
    "DATABASE_URL": "",
    "JOBRADAR_DATA_DIR": data_dir,
    "SQLITE_DATABASE_PATH": os.path.join(data_dir, "determinism.sqlite"),
    "SESSION_SECRET": "s" * 24,
    "SIGN_SECRET": "g" * 24,
    "CSRF_SECRET": "c" * 24,
    "SYNC_SECRET": "y" * 24,
    "DEEPSEEK_API_KEY": "",
})
sys.path.insert(0, os.path.join(root, "app"))
import scoring

profile = {
    "major_ug": "Space and Engineering",
    "degree": "master",
    "grad_year": 2027,
    "intent_positions": ["Product Engineer", "Space Engineer"],
    "experiences": [],
    "languages": {},
}
job = {
    "job_id": "deterministic-job",
    "company": "Deterministic Company",
    "position": "Space Product Engineer",
    "industry": "Engineering",
    "location": "Shanghai",
    "batch": "Campus",
    "jiebie_years": "2027",
    "requirements": "Space and Engineering product work",
    "apply_url": "https://example.test/apply",
    "deadline_status": "OPEN",
}
print(json.dumps(scoring.score_one(job, profile), ensure_ascii=False,
                 sort_keys=True, separators=(",", ":")))
"""


class ScoringDeterminismTests(unittest.TestCase):
    def _score(self, seed: str) -> dict:
        with tempfile.TemporaryDirectory(prefix="jrb-score-determinism-") as data_dir:
            env = os.environ.copy()
            env["PYTHONHASHSEED"] = seed
            result = subprocess.run(
                [sys.executable, "-c", CHILD, str(ROOT), data_dir],
                check=True,
                capture_output=True,
                text=True,
                env=env,
            )
        return json.loads(result.stdout)

    def test_match_evidence_is_stable_across_hash_seeds(self):
        results = [self._score(seed) for seed in ("1", "2", "123456")]
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0], results[2])
        self.assertIn(
            "背景可迁移:Engineering、Space、and",
            results[0]["capability_evidence"]["ai_inferred"],
        )


if __name__ == "__main__":
    unittest.main()
