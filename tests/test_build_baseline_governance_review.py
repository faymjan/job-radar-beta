#!/usr/bin/env python3
"""Privacy and root-deduplication checks for the daytime review pack."""

import gzip
import hashlib
import importlib.util
import json
import stat
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
SPEC = importlib.util.spec_from_file_location(
    "baseline_governance_review", ROOT / "scripts" / "build_baseline_governance_review.py")
review = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(review)


class DaytimeReviewTests(unittest.TestCase):
    def test_internal_ids_and_root_keys_do_not_leak_into_review_rows(self):
        payload = {
            "public_projection": {"opportunities": [{
                "root_job_id": "j_secret_root", "company": "opt_private",
                "position": "Data Analyst", "location": "Shanghai",
            }]},
            "tables": {"job_source_occurrences": [], "job_source_records": []},
        }
        result = {
            "source_identity": {"occurrences": [{
                "canonical_job_id": "j_secret_root", "decision": "NEEDS_REVIEW",
                "evidence": ["no_stable_identity"],
            }]},
            "employer": {"resolutions": []},
            "internal_names": {"resolutions": [{
                "root_job_id": "j_secret_root", "decision": "NEEDS_REVIEW"}]},
            "baseline": {"quarantine": [{
                "root_job_id": "j_secret_root", "reason_codes": ["IDENTITY_NEEDS_REVIEW"]}]},
        }

        rows = list(review._review_rows(payload, result))

        self.assertEqual(len(rows), 1)
        rendered = "\n".join(rows[0].values())
        self.assertNotIn("opt_private", rendered)
        self.assertNotIn("j_secret_root", rendered)
        self.assertIn("[withheld internal placeholder]", rendered)

    def test_user_review_masks_private_evidence_references_and_non_http_urls(self):
        payload = {
            "public_projection": {"opportunities": [{
                "root_job_id": "root-1", "job_id": "opening-1",
                "company": "Atlas Systems", "position": "Engineer",
            }]},
            "tables": {
                "job_source_occurrences": [{
                    "source_id": "review:source-secret", "job_id": "root-1",
                    "active": 1,
                }],
                "job_source_records": [{
                    "source_id": "review:source-secret", "job_id": "root-1",
                    "company": "Atlas Systems", "apply_url": "file:///private/audit",
                }],
            },
        }
        result = {
            "source_identity": {"occurrences": [{
                "canonical_job_id": "root-1", "decision": "NEEDS_REVIEW",
                "evidence": ["review:review-123"],
            }]},
            "employer": {"resolutions": []},
            "internal_names": {"resolutions": []},
            "baseline": {"quarantine": []},
        }
        row = list(review._review_rows(payload, result))[0]
        rendered = "\n".join(row.values())
        self.assertNotIn("review-123", rendered)
        self.assertNotIn("file:///private/audit", rendered)
        self.assertIn("withheld", rendered)

    def test_user_review_removes_query_and_fragment_from_source_url(self):
        self.assertEqual(
            review._safe_source_url(
                "https://jobs.example.test/opening/42?token=private&source=mail#details"),
            "https://jobs.example.test/opening/42")
        self.assertEqual(
            review._safe_source_url("https://user:private@jobs.example.test/opening/42"),
            "")

    def test_build_writes_a_private_manifest_and_checksum_chain(self):
        payload = {
            "schema_version": "0027",
            "provenance": {
                "read_only": True,
                "exported_at": "2026-08-18T00:00:00Z",
            },
            "summary": {"active_occurrence_count": 1},
            "public_projection": {
                "opportunities": [{
                    "job_id": "opening-1", "root_job_id": "root-1",
                    "company": "Atlas Systems", "canonical_employer_id": "emp-1",
                    "canonical_employer_name": "Atlas Systems",
                    "position": "Data Engineer", "location": "Shanghai",
                    "user_display_status": "OPEN",
                }],
                "companies": [{
                    "employer_id": "emp-1", "canonical_name": "Atlas Systems",
                    "employer_status": "ACTIVE", "mapping_status": "MAPPED",
                }],
            },
            "tables": {
                "job_source_occurrences": [{
                    "source_id": "ats:atlas", "job_id": "root-1",
                    "source_job_key": "native-1", "active": 1,
                }],
                "job_source_records": [{
                    "source_id": "ats:atlas", "job_id": "root-1",
                    "source_job_id": "native-1", "company": "Atlas Systems",
                    "position": "Data Engineer", "location": "Shanghai",
                    "apply_url": "https://jobs.example.test/1",
                }],
                "source_record_current_identities": [],
                "canonical_job_source_links": [],
                "job_subject_assignments": [],
                "employer_entities": [{
                    "employer_id": "emp-1", "canonical_name": "Atlas Systems",
                    "employer_status": "ACTIVE", "mapping_status": "MAPPED",
                }],
                "employer_aliases": [],
                "company_source_registry": [],
                "employer_source_mappings": [],
                "recruiting_organizations": [],
            },
        }
        with tempfile.TemporaryDirectory(dir="/tmp") as temporary:
            root = Path(temporary)
            input_path = root / "evidence.json.gz"
            with gzip.open(input_path, "wt", encoding="utf-8") as handle:
                json.dump(payload, handle)
            output_path = root / "review"

            result = review.build(input_path, output_path)

            manifest = json.loads((output_path / "manifest.json").read_text(
                encoding="utf-8"))
            checksum_lines = (output_path / "checksums.sha256").read_text(
                encoding="ascii").strip().splitlines()
            checksums = {
                name: digest for digest, name in
                (line.split("  ", 1) for line in checksum_lines)
            }
            files = {path.name for path in output_path.iterdir() if path.is_file()}
            manifest_digest = (output_path / "manifest.sha256").read_text(
                encoding="ascii").split()[0]
            self.assertEqual(result["output_dir"], str(output_path.resolve()))
            self.assertEqual(manifest["artifact_type"], "LOCAL_BASELINE_GOVERNANCE_REVIEW")
            self.assertEqual(set(manifest["files"]), files - {"manifest.json", "manifest.sha256"})
            self.assertEqual(set(checksums), files - {
                "checksums.sha256", "manifest.json", "manifest.sha256"})
            for name, expected in checksums.items():
                self.assertEqual(hashlib.sha256((output_path / name).read_bytes()).hexdigest(),
                                 expected)
            self.assertEqual(stat.S_IMODE(output_path.stat().st_mode), 0o700)
            self.assertEqual(manifest_digest, hashlib.sha256(
                (output_path / "manifest.json").read_bytes()).hexdigest())
            self.assertTrue(all(stat.S_IMODE(path.stat().st_mode) == 0o600
                                for path in output_path.iterdir()))


if __name__ == "__main__":
    unittest.main()
