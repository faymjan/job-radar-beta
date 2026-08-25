#!/usr/bin/env python3
"""Database-free contracts for local baseline governance recovery."""

import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import baseline_governance_recovery as recovery


def payload(*, opportunities=None, companies=None, tables=None):
    """Return the smallest production-governance export shape used in tests."""

    values = {
        "job_source_occurrences": [],
        "job_source_records": [],
        "source_record_current_identities": [],
        "canonical_job_source_links": [],
        "job_subject_assignments": [],
        "employer_entities": [],
        "employer_aliases": [],
        "company_source_registry": [],
        "employer_source_mappings": [],
        "recruiting_organizations": [],
    }
    values.update(tables or {})
    return {
        "public_projection": {
            "opportunities": opportunities or [],
            "companies": companies or [],
        },
        "tables": values,
    }


def public_opportunity(root, *, company="Atlas Systems", employer="emp-atlas"):
    return {
        "job_id": "opening-" + root,
        "root_job_id": root,
        "company": company,
        "canonical_employer_id": employer,
        "canonical_employer_name": company if employer else "",
        "position": "Engineer",
        "location": "Shanghai",
        "user_display_status": "OPEN",
    }


def governed_company(employer_id, name):
    return {"employer_id": employer_id, "canonical_name": name}


def governed_entity(employer_id, name):
    return {
        "employer_id": employer_id,
        "canonical_name": name,
        "mapping_status": "MAPPED",
    }


def occurrence(source, root, key):
    return {
        "source_id": source,
        "job_id": root,
        "source_job_key": key,
        "active": 1,
    }


def source_record(source, root, **fields):
    row = {"source_id": source, "job_id": root}
    row.update(fields)
    return row


class SourceIdentityRecoveryTests(unittest.TestCase):
    def test_url_canonicalization_only_removes_tracking_variation(self):
        self.assertEqual(
            recovery.canonicalize_source_url(
                "HTTPS://Example.TEST:443/jobs/42/?utm_source=mail&b=2&a=1&locale=zh#detail"),
            "https://example.test/jobs/42?a=1&b=2",
        )
        self.assertEqual(recovery.canonicalize_source_url("not-a-url"), "")

    def test_recovers_each_conservative_source_identity_tier(self):
        data = payload(tables={
            "job_source_occurrences": [
                occurrence("source-1", "root-1", "occ-1"),
                occurrence("source-2", "root-2", "occ-2"),
                occurrence("source-3", "root-3", "occ-3"),
                occurrence("source-4", "root-4", "occ-4"),
            ],
            "source_record_current_identities": [{
                "source_id": "source-1", "canonical_job_id": "root-1",
                "source_record_key": "native-1",
            }],
            "job_source_records": [
                source_record("source-2", "root-2", source_job_id="native-2"),
                source_record(
                    "source-3", "root-3",
                    canonical_url="https://jobs.example.test/3/?utm_source=mail&b=2&a=1"),
            ],
            "canonical_job_source_links": [{
                "canonical_job_id": "root-4", "active": 1,
            }],
        })

        result = recovery.recover_source_identities(data, reported_missing=4)

        self.assertEqual(result["source_identity_total_missing"], 4)
        self.assertEqual(result["source_identity_recovered_tier1"], 1)
        self.assertEqual(result["source_identity_recovered_tier2"], 1)
        self.assertEqual(result["source_identity_recovered_tier3"], 1)
        self.assertEqual(result["source_identity_recovered_tier4"], 1)
        self.assertEqual(result["source_identity_recovered_total"], 4)
        by_root = {row["canonical_job_id"]: row for row in result["occurrences"]}
        self.assertEqual(by_root["root-1"]["resolved_identity"], "source_record_key:native-1")
        self.assertEqual(by_root["root-2"]["resolved_identity"], "source_job_id:native-2")
        self.assertEqual(
            by_root["root-3"]["resolved_identity"],
            "canonical_url:https://jobs.example.test/3?a=1&b=2",
        )
        self.assertEqual(by_root["root-4"]["resolved_identity"], "source_job_key:occ-4")

    def test_duplicate_native_identity_is_a_conflict_not_a_new_identity(self):
        data = payload(tables={
            "job_source_occurrences": [
                occurrence("source", "root-a", "a"),
                occurrence("source", "root-b", "b"),
            ],
            "job_source_records": [
                source_record("source", "root-a", source_job_id="shared"),
                source_record("source", "root-b", source_job_id="shared"),
            ],
        })

        result = recovery.recover_source_identities(data)

        self.assertEqual(result["source_identity_recovered_total"], 0)
        self.assertEqual(result["source_identity_ambiguous"], 2)
        self.assertEqual(result["source_identity_unresolved"], 0)
        self.assertEqual(result["new_duplicate_identity_created"], 0)
        self.assertEqual(len(result["duplicate_identity_claims"]), 1)
        self.assertTrue(all(row["decision"] == "CONFLICT" for row in result["occurrences"]))

    def test_shared_listing_url_uses_only_uniquely_anchored_occurrence_keys(self):
        data = payload(tables={
            "job_source_occurrences": [
                occurrence("source", "root-a", "legacy-a"),
                occurrence("source", "root-b", "legacy-b"),
            ],
            "job_source_records": [
                source_record("source", "root-a", canonical_url="https://jobs.example.test/list"),
                source_record("source", "root-b", canonical_url="https://jobs.example.test/list"),
            ],
        })

        result = recovery.recover_source_identities(data)

        self.assertEqual(result["source_identity_recovered_tier4"], 2)
        self.assertEqual(result["source_identity_ambiguous"], 0)
        self.assertEqual(result["duplicate_identity_claims"], {})
        self.assertEqual({row["resolved_identity"] for row in result["occurrences"]}, {
            "source_job_key:legacy-a", "source_job_key:legacy-b"})

    def test_missing_evidence_stays_unresolved_without_title_or_company_guessing(self):
        data = payload(tables={
            "job_source_occurrences": [occurrence("source", "root", "")],
        })

        result = recovery.recover_source_identities(data)

        self.assertEqual(result["source_identity_recovered_total"], 0)
        self.assertEqual(result["source_identity_unresolved"], 1)
        self.assertEqual(result["occurrences"][0]["decision"], "NEEDS_REVIEW")

    def test_fingerprint_is_not_accepted_as_source_identity(self):
        data = payload(tables={
            "job_source_occurrences": [occurrence("source", "root", "fingerprint:abc")],
            "source_record_current_identities": [{
                "source_id": "source", "canonical_job_id": "root",
                "source_record_key": "fingerprint:abc",
            }],
        })
        result = recovery.recover_source_identities(data)
        self.assertEqual(result["source_identity_recovered_total"], 0)
        self.assertEqual(result["source_identity_unresolved"], 1)
        self.assertEqual(result["occurrences"][0]["decision"], "NEEDS_REVIEW")


class EmployerGovernanceRecoveryTests(unittest.TestCase):
    def _payload_with_governed_employers(self, opportunities, tables=None):
        values = {
            "employer_entities": [
                governed_entity("emp-atlas", "Atlas Systems"),
                governed_entity("emp-beacon", "Beacon Labs"),
            ],
        }
        values.update(tables or {})
        return payload(
            opportunities=opportunities,
            companies=[
                governed_company("emp-atlas", "Atlas Systems"),
                governed_company("emp-beacon", "Beacon Labs"),
            ],
            tables=values,
        )

    def test_reuses_confirmed_job_subject_assignment(self):
        data = self._payload_with_governed_employers(
            [public_opportunity("root-existing", company="", employer="")],
            {"job_subject_assignments": [{
                "root_job_id": "root-existing",
                "canonical_employer_id": "emp-atlas",
                "assignment_status": "CONFIRMED",
                "review_id": "review-1",
            }]},
        )

        result = recovery.resolve_employer_roots(data)

        self.assertEqual(result["employer_recovered_existing_governance"], 1)
        self.assertEqual(result["employer_needs_manual_review"], 0)
        row = result["resolutions"][0]
        self.assertEqual(row["decision"], "AUTO_RESOLVED")
        self.assertEqual(row["resolved_employer_id"], "emp-atlas")

    def test_opaque_existing_canonical_does_not_block_verified_repoint(self):
        root = "root-opaque-existing"
        data = payload(
            opportunities=[public_opportunity(
                root, company="optb3AlZax", employer="emp-opaque")],
            companies=[
                governed_company("emp-opaque", "optb3AlZax"),
                governed_company("emp-sf", "SF Logistics"),
            ],
            tables={
                "employer_entities": [
                    governed_entity("emp-opaque", "optb3AlZax"),
                    governed_entity("emp-sf", "SF Logistics"),
                ],
                "job_source_occurrences": [
                    occurrence("source-sf", root, "record-sf"),
                ],
                "job_source_records": [source_record(
                    "source-sf", root, company_name="SF Logistics")],
            },
        )

        result = recovery.resolve_employer_roots(data)

        self.assertEqual(result["employer_roots_total"], 1)
        self.assertEqual(result["employer_recovered_multi_evidence"], 1)
        row = result["resolutions"][0]
        self.assertEqual(row["previous_status"],
                         "PUBLIC_PROJECTION_EMPLOYER_GOVERNANCE_INVALID")
        self.assertEqual(row["decision"], "AUTO_RESOLVED")
        self.assertEqual(row["resolved_employer_id"], "emp-sf")

    def test_human_readable_existing_canonical_keeps_precedence(self):
        root = "root-human-existing"
        data = self._payload_with_governed_employers(
            [public_opportunity(root, company="Atlas Systems",
                                employer="emp-atlas")],
            {"job_source_occurrences": [occurrence(
                "source-atlas", root, "record-atlas")],
             "job_source_records": [source_record(
                 "source-atlas", root, company_name="Beacon Labs")]},
        )

        result = recovery.resolve_employer_roots(data)

        self.assertEqual(result["employer_roots_total"], 0)
        employers, _ = recovery._governed_employers(data)
        self.assertEqual(
            recovery._governed_employer_id("emp-atlas", employers),
            "emp-atlas")

    def test_reuses_verified_source_registry_mapping(self):
        root = "root-registry"
        data = self._payload_with_governed_employers(
            [public_opportunity(root, company="", employer="")],
            {
                "job_source_occurrences": [occurrence("source-registry", root, "record-1")],
                "job_source_records": [source_record("source-registry", root)],
                "company_source_registry": [{
                    "source_id": "source-registry", "company_id": "emp-atlas",
                    "review_status": "VERIFIED",
                }],
                "employer_source_mappings": [{
                    "source_id": "source-registry", "employer_id": "emp-atlas",
                }],
            },
        )

        result = recovery.resolve_employer_roots(data)

        self.assertEqual(result["employer_recovered_source_registry"], 1)
        self.assertEqual(result["resolutions"][0]["resolved_employer_id"], "emp-atlas")

    def test_verified_registry_owner_and_mapping_disagreement_fails_closed(self):
        root = "root-registry-disagreement"
        data = self._payload_with_governed_employers(
            [public_opportunity(root, company="", employer="")],
            {
                "job_source_occurrences": [occurrence("source-registry", root, "record-1")],
                "job_source_records": [source_record("source-registry", root)],
                "company_source_registry": [{
                    "source_id": "source-registry", "company_id": "emp-atlas",
                    "review_status": "VERIFIED",
                }],
                "employer_source_mappings": [{
                    "source_id": "source-registry", "employer_id": "emp-beacon",
                }],
            },
        )

        result = recovery.resolve_employer_roots(data)

        self.assertEqual(result["employer_conflict"], 1)
        self.assertEqual(result["employer_recovered_total"], 0)
        self.assertEqual(result["resolutions"][0]["decision"], "CONFLICT")

    def test_exact_verified_alias_is_safe_multi_evidence(self):
        root = "root-alias"
        data = self._payload_with_governed_employers(
            [public_opportunity(root, company="", employer="")],
            {
                "job_source_occurrences": [occurrence("source-alias", root, "record-1")],
                "job_source_records": [source_record(
                    "source-alias", root, company_name="Atlas Talent (China)"),
                ],
                "employer_aliases": [{
                    "employer_id": "emp-atlas", "alias_name": "Atlas Talent China",
                    "mapping_status": "VERIFIED",
                }],
            },
        )

        result = recovery.resolve_employer_roots(data)

        self.assertEqual(result["employer_recovered_multi_evidence"], 1)
        self.assertEqual(result["resolutions"][0]["resolved_employer_id"], "emp-atlas")

    def test_confirmed_recruiting_organization_recovers_its_governed_employer(self):
        root = "root-recruiting-org"
        data = self._payload_with_governed_employers(
            [public_opportunity(root, company="", employer="")],
            {
                "job_source_occurrences": [occurrence("source-org", root, "record-1")],
                "job_source_records": [source_record(
                    "source-org", root,
                    recruiting_organization="Atlas Research Institute"),
                ],
                "recruiting_organizations": [{
                    "recruiting_organization_id": "org-atlas-research",
                    "canonical_employer_id": "emp-atlas",
                    "full_name": "Atlas Research Institute",
                    "manual_confirmation_status": "CONFIRMED",
                }],
            },
        )

        result = recovery.resolve_employer_roots(data)

        self.assertEqual(result["employer_recovered_recruiting_org"], 1)
        row = result["resolutions"][0]
        self.assertEqual(row["decision"], "AUTO_RESOLVED")
        self.assertEqual(row["resolution_tier"], "recruiting_org")
        self.assertEqual(row["resolved_employer_id"], "emp-atlas")

    def test_recovery_rejects_nonpublic_or_inactive_employer_evidence(self):
        root = "root-ungoverned-source"
        data = self._payload_with_governed_employers(
            [public_opportunity(root, company="", employer="")],
            {
                "job_source_occurrences": [occurrence("source-hidden", root, "record-1")],
                "job_source_records": [source_record("source-hidden", root)],
                "company_source_registry": [{
                    "source_id": "source-hidden", "company_id": "emp-hidden",
                    "review_status": "VERIFIED",
                }],
                "employer_source_mappings": [{
                    "source_id": "source-hidden", "employer_id": "emp-hidden",
                }],
            },
        )

        result = recovery.resolve_employer_roots(data)

        self.assertEqual(result["employer_recovered_total"], 0)
        self.assertEqual(result["employer_conflict"], 1)
        self.assertEqual(result["resolutions"][0]["decision"], "CONFLICT")

    def test_recovery_rejects_employer_inactive_in_public_governance_view(self):
        root = "root-inactive-public-governance"
        data = payload(
            opportunities=[public_opportunity(root, company="", employer="")],
            companies=[{
                "employer_id": "emp-atlas",
                "canonical_name": "Atlas Systems",
                "employer_status": "INACTIVE",
                "mapping_status": "MAPPED",
            }],
            tables={
                "employer_entities": [governed_entity("emp-atlas", "Atlas Systems")],
                "job_source_occurrences": [occurrence("source-atlas", root, "record-1")],
                "job_source_records": [source_record("source-atlas", root)],
                "company_source_registry": [{
                    "source_id": "source-atlas", "company_id": "emp-atlas",
                    "review_status": "VERIFIED",
                }],
            },
        )

        result = recovery.resolve_employer_roots(data)

        self.assertEqual(result["employer_recovered_total"], 0)
        self.assertEqual(result["employer_conflict"], 1)
        self.assertEqual(result["resolutions"][0]["decision"], "CONFLICT")

    def test_confirmed_assignment_requires_matching_confirmed_organization(self):
        root = "root-assignment-org-conflict"
        data = self._payload_with_governed_employers(
            [public_opportunity(root, company="", employer="")],
            {
                "job_subject_assignments": [{
                    "root_job_id": root,
                    "canonical_employer_id": "emp-atlas",
                    "recruiting_organization_id": "org-beacon",
                    "assignment_status": "CONFIRMED",
                    "review_id": "review-1",
                }],
                "recruiting_organizations": [{
                    "recruiting_organization_id": "org-beacon",
                    "canonical_employer_id": "emp-beacon",
                    "full_name": "Beacon Research Institute",
                    "manual_confirmation_status": "CONFIRMED",
                }],
            },
        )

        result = recovery.resolve_employer_roots(data)

        self.assertEqual(result["employer_recovered_total"], 0)
        self.assertEqual(result["employer_conflict"], 1)
        self.assertEqual(result["resolutions"][0]["decision"], "CONFLICT")

    def test_ambiguous_confirmed_organization_name_fails_closed(self):
        root = "root-ambiguous-recruiting-org"
        data = self._payload_with_governed_employers(
            [public_opportunity(root, company="", employer="")],
            {
                "job_source_occurrences": [occurrence("source-org", root, "record-1")],
                "job_source_records": [source_record(
                    "source-org", root, recruiting_organization="Atlas Research Institute")],
                "recruiting_organizations": [
                    {
                        "recruiting_organization_id": "org-atlas-1",
                        "canonical_employer_id": "emp-atlas",
                        "full_name": "Atlas Research Institute",
                        "manual_confirmation_status": "CONFIRMED",
                    },
                    {
                        "recruiting_organization_id": "org-atlas-2",
                        "canonical_employer_id": "emp-atlas",
                        "full_name": "Atlas Research Institute",
                        "manual_confirmation_status": "CONFIRMED",
                    },
                ],
            },
        )

        result = recovery.resolve_employer_roots(data)

        self.assertEqual(result["employer_recovered_total"], 0)
        self.assertEqual(result["employer_conflict"], 1)
        self.assertEqual(result["resolutions"][0]["decision"], "CONFLICT")

    def test_conflicting_evidence_and_missing_evidence_stay_out_of_auto_resolution(self):
        conflict_root = "root-conflict"
        missing_root = "root-missing"
        data = self._payload_with_governed_employers(
            [
                public_opportunity(conflict_root, company="", employer=""),
                public_opportunity(missing_root, company="", employer=""),
            ],
            {
                "job_source_occurrences": [occurrence("source-conflict", conflict_root, "record-1")],
                "job_source_records": [source_record(
                    "source-conflict", conflict_root, company="Beacon Careers"),
                ],
                "company_source_registry": [{
                    "source_id": "source-conflict", "company_id": "emp-atlas",
                    "review_status": "VERIFIED",
                }],
                "employer_source_mappings": [{
                    "source_id": "source-conflict", "employer_id": "emp-atlas",
                }],
                "employer_aliases": [{
                    "employer_id": "emp-beacon", "alias_name": "Beacon Careers",
                    "mapping_status": "VERIFIED",
                }],
            },
        )

        result = recovery.resolve_employer_roots(data)

        rows = {row["root_job_id"]: row for row in result["resolutions"]}
        self.assertEqual(result["employer_conflict"], 1)
        self.assertEqual(result["employer_unresolved"], 1)
        self.assertEqual(result["employer_needs_manual_review"], 2)
        self.assertEqual(rows[conflict_root]["decision"], "CONFLICT")
        self.assertEqual(rows[missing_root]["decision"], "NEEDS_REVIEW")


class InternalNameAndBaselineTests(unittest.TestCase):
    def test_internal_public_names_are_resolved_locally_or_quarantined(self):
        data = payload(
            opportunities=[
                public_opportunity("root-known", company="opt:private", employer="emp-atlas"),
                public_opportunity("root-unknown", company="org_internal", employer=""),
            ],
            companies=[governed_company("emp-atlas", "Atlas Systems")],
            tables={"employer_entities": [governed_entity("emp-atlas", "Atlas Systems")]},
        )
        employer_resolution = {"resolutions": []}

        result = recovery.recover_internal_public_names(data, employer_resolution)

        rows = {row["root_job_id"]: row for row in result["resolutions"]}
        self.assertEqual(result["internal_name_auto_resolved"], 1)
        self.assertEqual(result["internal_name_needs_review"], 1)
        self.assertEqual(rows["root-known"]["resolved_display_name"], "Atlas Systems")
        self.assertEqual(rows["root-unknown"]["decision"], "NEEDS_REVIEW")
        self.assertEqual(rows["root-unknown"]["resolved_display_name"], "")
        self.assertEqual(data["public_projection"]["opportunities"][0]["company"], "opt:private")

    def test_multiple_employers_under_one_root_are_not_auto_named(self):
        data = payload(
            opportunities=[
                public_opportunity("root", company="org_internal", employer="emp-atlas"),
                {**public_opportunity("root", company="org_internal", employer="emp-beacon"),
                 "job_id": "opening-root-2"},
            ],
            companies=[
                governed_company("emp-atlas", "Atlas Systems"),
                governed_company("emp-beacon", "Beacon Labs"),
            ],
            tables={
                "employer_entities": [
                    governed_entity("emp-atlas", "Atlas Systems"),
                    governed_entity("emp-beacon", "Beacon Labs"),
                ],
            },
        )
        result = recovery.recover_internal_public_names(payload=data,
                                                         employer_resolution={"resolutions": []})
        row = result["resolutions"][0]
        self.assertEqual(row["decision"], "CONFLICT")
        self.assertEqual(result["internal_name_auto_resolved"], 0)
        self.assertEqual(result["internal_name_needs_review"], 2)

    def test_baseline_reconstruction_fails_closed_for_unresolved_identity(self):
        data = payload(
            opportunities=[public_opportunity("root")],
            companies=[governed_company("emp-atlas", "Atlas Systems")],
        )
        source_resolution = {"occurrences": [{"decision": "NEEDS_REVIEW"}],
                             "duplicate_identity_claims": {}}
        employer_resolution = {"resolutions": []}
        name_resolution = {
            "resolutions": [],
            "invalid_internal_public_name_root_count_after": 0,
            "invalid_internal_public_name_row_count_after": 0,
        }

        result = recovery.reconstruct_baseline(
            data, source_resolution, employer_resolution, name_resolution,
            expected_public_jobs=1, expected_public_companies=1)

        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual(result["audit"]["production_equivalent_baseline"], "FAIL_CLOSED")
        self.assertIn("SOURCE_IDENTITY_UNRESOLVED", result["audit"]["quality_gate_failures"])

    def test_residuals_are_preserved_as_non_destructive_quarantine(self):
        data = payload(
            opportunities=[public_opportunity("root", company="opt_private", employer="")],
            companies=[governed_company("emp-atlas", "Atlas Systems")],
            tables={"job_source_occurrences": [occurrence("source", "root", "")]} )
        source_resolution = {"occurrences": [{
            "source_id": "source", "source_job_key": "", "canonical_job_id": "root",
            "decision": "NEEDS_REVIEW"}], "duplicate_identity_claims": {}}
        employer_resolution = {"resolutions": [{
            "root_job_id": "root", "decision": "NEEDS_REVIEW"}]}
        name_resolution = {"resolutions": [{
            "root_job_id": "root", "decision": "NEEDS_REVIEW"}],
            "invalid_internal_public_name_root_count_after": 1,
            "invalid_internal_public_name_row_count_after": 1}

        result = recovery.reconstruct_baseline(
            data, source_resolution, employer_resolution, name_resolution,
            expected_public_jobs=1, expected_public_companies=1)

        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual(result["audit"]["quarantine_contract_status"], "PASS")
        self.assertEqual(result["audit"]["quarantined_root_count"], 1)
        self.assertEqual(result["quarantine"][0]["status"], "BASELINE_QUARANTINED")
        self.assertFalse(result["quarantine"][0]["destructive_action_eligible"])
        self.assertFalse(result["snapshot"][0]["destructive_action_eligible"])

    def test_baseline_reconstruction_passes_only_when_all_governance_is_resolved(self):
        data = payload(
            opportunities=[public_opportunity("root")],
            companies=[governed_company("emp-atlas", "Atlas Systems")],
            tables={"employer_entities": [
                governed_entity("emp-atlas", "Atlas Systems")]},
        )
        source_resolution = {"occurrences": [{"decision": "AUTO_RESOLVED"}],
                             "duplicate_identity_claims": {}}
        name_resolution = {
            "resolutions": [],
            "invalid_internal_public_name_root_count_after": 0,
            "invalid_internal_public_name_row_count_after": 0,
        }

        result = recovery.reconstruct_baseline(
            data, source_resolution, {"resolutions": []}, name_resolution,
            expected_public_jobs=1, expected_public_companies=1)

        self.assertEqual(result["status"], "APPROVED_BASELINE")
        self.assertEqual(result["audit"]["production_equivalent_baseline"], "PASS")
        self.assertEqual(len(result["snapshot"]), 1)

    def test_scanner_candidate_uses_existing_identity_and_blocks_quarantined_roots(self):
        data = payload(
            opportunities=[public_opportunity("root-known"), public_opportunity(
                "root-held", company="opt_private", employer="")],
            companies=[governed_company("emp-atlas", "Atlas Systems")],
            tables={
                "employer_entities": [governed_entity("emp-atlas", "Atlas Systems")],
                "job_source_occurrences": [
                    occurrence("source", "root-known", "native-known"),
                    occurrence("source", "root-held", "opaque-held"),
                ],
                "job_source_records": [source_record(
                    "source", "root-known", source_job_id="native-known",
                    company="Atlas Systems", position="Engineer",
                    apply_url="https://jobs.example.test/known")],
            })
        source = recovery.recover_source_identities(data)
        employer = {"resolutions": [{
            "root_job_id": "root-held", "decision": "NEEDS_REVIEW"}]}
        names = {"resolutions": [{
            "root_job_id": "root-held", "decision": "NEEDS_REVIEW"}],
            "invalid_internal_public_name_root_count_after": 1,
            "invalid_internal_public_name_row_count_after": 1}

        result = recovery.build_scanner_compatible_candidate(
            data, source, employer, names, created_at="2026-08-18T00:00:00Z")

        self.assertEqual(result["status"], "BLOCKED")
        self.assertIn("QUARANTINE_DELTA_LINEAGE_REQUIRED",
                      result["compatibility"]["failures"])
        self.assertEqual(result["metrics"]["eligible_public_jobs"], 1)
        self.assertEqual(result["quarantine"][0]["source_lineage"], [])
        records = result["source_results"][0]["records"]
        self.assertEqual(records[0]["source_record_key"], "source_job_id:native-known")
        self.assertTrue(records[0]["_governed_source_name_verified"])

    def test_scanner_candidate_does_not_upgrade_an_unverified_source_name(self):
        data = payload(
            opportunities=[public_opportunity("root", employer="emp-atlas")],
            companies=[governed_company("emp-atlas", "Atlas Systems")],
            tables={
                "employer_entities": [governed_entity("emp-atlas", "Atlas Systems")],
                "job_source_occurrences": [occurrence("source", "root", "native")],
                "job_source_records": [source_record(
                    "source", "root", source_job_id="native",
                    company="Unverified Source Claim", position="Engineer",
                    apply_url="https://jobs.example.test/known")],
            })
        source = recovery.recover_source_identities(data)
        names = {
            "resolutions": [],
            "invalid_internal_public_name_root_count_after": 0,
            "invalid_internal_public_name_row_count_after": 0,
        }
        result = recovery.build_scanner_compatible_candidate(
            data, source, {"resolutions": []}, names,
            created_at="2026-08-18T00:00:00Z")
        record = result["source_results"][0]["records"][0]
        self.assertTrue(record["_governed_employer_binding"])
        self.assertFalse(record["_governed_source_name_verified"])

    def test_invalid_existing_employer_linkage_is_quarantined_with_every_opening(self):
        root = "root-invalid-linkage"
        data = payload(
            opportunities=[
                public_opportunity(root, company="optOpaqueOne optOpaqueTwo",
                                   employer="co_internal"),
                {
                    **public_opportunity(root, company="optOpaqueOne optOpaqueTwo",
                                         employer="co_internal"),
                    "job_id": "opening-" + root + "-second",
                },
            ],
            companies=[governed_company("emp-atlas", "Atlas Systems")],
            tables={
                "employer_entities": [governed_entity("emp-atlas", "Atlas Systems")],
                "job_source_occurrences": [occurrence("source", root, "native")],
                "job_source_records": [source_record(
                    "source", root, source_job_id="native",
                    company="optOpaqueOne optOpaqueTwo", position="Engineer",
                    apply_url="https://jobs.example.test/invalid")],
            })

        source = recovery.recover_source_identities(data)
        employers = recovery.resolve_employer_roots(data)
        names = recovery.recover_internal_public_names(data, employers)
        rebuilt = recovery.reconstruct_baseline(
            data, source, employers, names,
            expected_public_jobs=2, expected_public_companies=1)
        candidate = recovery.build_scanner_compatible_candidate(
            data, source, employers, names, created_at="2026-08-18T00:00:00Z")

        self.assertEqual(employers["employer_roots_total"], 1)
        self.assertEqual(employers["resolutions"][0]["previous_status"],
                         "PUBLIC_PROJECTION_EMPLOYER_GOVERNANCE_INVALID")
        self.assertEqual(employers["employer_unresolved"], 1)
        self.assertEqual(names["invalid_internal_public_name_root_count_after"], 1)
        self.assertEqual(rebuilt["audit"]["quarantined_root_count"], 1)
        self.assertEqual(len(rebuilt["quarantine"][0]["observed_openings"]), 2)
        self.assertEqual(candidate["metrics"]["quarantined_public_jobs"], 2)
        self.assertEqual(
            candidate["metrics"]["quarantined_public_jobs"],
            sum(len(row["observed_openings"]) for row in rebuilt["quarantine"]))
        self.assertEqual(candidate["status"], "LOCAL_DELTA_READY")
        self.assertEqual(candidate["compatibility"]["status"], "PASS")
        self.assertEqual(
            len(candidate["scanner_snapshot"]["public_projection"]),
            candidate["metrics"]["eligible_public_jobs"])
        self.assertEqual(
            candidate["scanner_snapshot"]["baseline_quarantine"],
            rebuilt["quarantine"])


class ResidualRootOverlapAuditTests(unittest.TestCase):
    def test_counts_root_level_residual_intersections_without_exposing_ids(self):
        data = payload(opportunities=[
            public_opportunity("root-1"),
            public_opportunity("root-2"),
            public_opportunity("root-3"),
        ])
        source_resolution = {
            "occurrences": [
                {"canonical_job_id": "root-1", "decision": "NEEDS_REVIEW"},
                {"canonical_job_id": "root-1", "decision": "CONFLICT"},
                {"canonical_job_id": "root-2", "decision": "AUTO_RESOLVED"},
            ],
        }
        employer_resolution = {
            "resolutions": [
                {"root_job_id": "root-1", "decision": "CONFLICT"},
                {"root_job_id": "root-2", "decision": "NEEDS_REVIEW"},
            ],
        }
        name_resolution = {
            "resolutions": [
                {"root_job_id": "root-1", "decision": "NEEDS_REVIEW"},
                {"root_job_id": "root-3", "decision": "NEEDS_REVIEW"},
            ],
        }

        result = recovery.audit_residual_root_overlap(
            data, source_resolution, employer_resolution, name_resolution)

        self.assertEqual(result["source_identity_unresolved_root_count"], 1)
        self.assertEqual(result["source_identity_conflict_root_count"], 1)
        self.assertEqual(result["employer_unresolved_root_count"], 1)
        self.assertEqual(result["employer_conflict_root_count"], 1)
        self.assertEqual(result["internal_name_unresolved_root_count"], 2)
        self.assertEqual(result["identity_employer_overlap_root_count"], 1)
        self.assertEqual(result["identity_internal_name_overlap_root_count"], 1)
        self.assertEqual(result["employer_internal_name_overlap_root_count"], 1)
        self.assertEqual(result["all_three_residual_overlap_root_count"], 1)
        self.assertEqual(result["unique_residual_root_count"], 3)
        self.assertFalse(any("root-" in key for key in result))


if __name__ == "__main__":
    unittest.main()
