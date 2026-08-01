"""DB-free guards for the frozen full-refresh reset/import tools."""

import hashlib
import importlib.util
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def load(name, relative):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


RESET = load("full_refresh_reset", "scripts/phase1/reset_full_refresh_test_db.py")
IMPORT = load("frozen_batch_import", "scripts/phase1/import_frozen_fresh_batch.py")


def test_database_guards_are_exact():
    target = "postgresql://127.0.0.1:55441/jobradar_full_refresh_20260730_test"
    local = "postgresql://127.0.0.1:55441/jobradar_local"
    assert RESET.guarded_url(target, RESET.TARGET_DATABASE).port == 55441
    assert RESET.guarded_url(local, RESET.SOURCE_DATABASE).port == 55441
    assert IMPORT.guarded_target(target) == IMPORT.DATABASE
    assert IMPORT.guarded_target(
        local, allow_jobradar_local=True) == IMPORT.LOCAL_DATABASE
    for rejected in (
        "postgresql://127.0.0.1:5432/jobradar_full_refresh_20260730_test",
        "postgresql://0.0.0.0:55441/jobradar_full_refresh_20260730_test",
        "postgresql://127.0.0.1:55441/jobradar_local",
        "sqlite:///jobradar_full_refresh_20260730_test",
    ):
        try:
            IMPORT.guarded_target(rejected)
        except ValueError:
            pass
        else:
            raise AssertionError(f"unsafe target accepted: {rejected}")

    for rejected in (
        "postgresql://127.0.0.1:5432/jobradar_local",
        "postgresql://0.0.0.0:55441/jobradar_local",
        "postgresql://127.0.0.1:55441/another_database",
    ):
        try:
            IMPORT.guarded_target(rejected, allow_jobradar_local=True)
        except ValueError:
            pass
        else:
            raise AssertionError(f"unsafe local-sync target accepted: {rejected}")

    assert IMPORT.runtime_data_dir(IMPORT.DATABASE).name == "full-refresh-test"
    assert IMPORT.runtime_data_dir(IMPORT.LOCAL_DATABASE).name == "full-refresh-local-sync"


def test_account_fingerprint_is_stable_and_non_reversible():
    row = {"email": "user@example.test", "user_id": "u1",
           "pwd_hash": "secret-hash", "pwd_salt": "secret-salt"}
    actual = RESET.fingerprint(row)
    expected = hashlib.sha256(
        b"user@example.test\x00u1\x00secret-hash\x00secret-salt").hexdigest()[:32]
    assert actual == expected
    assert "secret" not in actual


def test_frozen_artifacts_group_to_expected_identity_counts():
    frozen = ROOT / "reports/overnight/frozen/full-refresh-20260731-e3f2b74c5ebf-11e2fabe2a2a0613.json"
    if not frozen.exists():
        return
    manifest = json.loads(frozen.read_text(encoding="utf-8"))
    groups = IMPORT.load_artifacts(manifest)
    assert sum(len(group["jobs"]) for group in groups.values()) == 67135
    assert sum(len(group["leads"]) for group in groups.values()) == 3823
    assert IMPORT.stable_import_batch_id("td1", manifest["batch_id"]) == (
        "td1:frozen:" + manifest["batch_id"])


def test_custom_import_batch_id_must_remain_source_scoped():
    import sys
    sys.path.insert(0, str(ROOT / "app"))
    import tasks
    try:
        tasks.import_authorized_source_jobs(
            "td1", [], import_batch_id="other:frozen:batch")
    except ValueError as exc:
        assert str(exc) == "invalid_import_batch_id"
    else:
        raise AssertionError("cross-source batch id was accepted")


def test_identity_backfill_allows_merged_source_rows():
    """A later source key may share the compatibility row's actual job_id."""
    source = (ROOT / "scripts/phase1/import_frozen_fresh_batch.py").read_text(
        encoding="utf-8")
    assert "WHERE source_id=? AND job_id=?" in source
    assert "store.resolve_upsert_job_id" in source
    assert "source_identity_missing_compatibility_row" in source


def test_identity_resolver_uses_persisted_body_fingerprint_inputs():
    source = (ROOT / "app/store.py").read_text(encoding="utf-8")
    assert "raw_position = _identity_text" in source
    assert "raw_location = _identity_text" in source
    assert "body = job_body_fingerprint(raw_position, raw_location, requirements)" in source


def test_company_entities_are_materialized_before_fusion():
    calls = []

    class Store:
        @staticmethod
        def refresh_company_source_assets():
            calls.append("assets")
            return {"total": 2}

    class GraduateData:
        @staticmethod
        def seed_employers():
            calls.append("entities")
            return {"enabled": True, "examined": 2, "inserted": 2}

        @staticmethod
        def seed_source_mappings():
            calls.append("mappings")
            return {"examined": 2, "inserted": 2}

    assets, entities, mappings = IMPORT.materialize_company_entities(
        Store, GraduateData)
    assert calls == ["assets", "entities", "mappings"]
    assert assets["total"] == entities["examined"] == mappings["examined"] == 2


def test_company_materialization_cannot_silently_publish_empty_catalogs():
    assert IMPORT.materialization_gate_failures({
        "employers": 1, "canonical_jobs": 1, "canonical_links": 1}) == {}
    assert IMPORT.materialization_gate_failures({
        "employers": 0, "canonical_jobs": 0, "canonical_links": 0}) == {
            "employers_empty": True,
            "canonical_jobs_empty": True,
            "canonical_links_empty": True,
        }


def test_disabled_employer_mapping_fails_closed():
    class Store:
        refresh_company_source_assets = staticmethod(lambda: {"total": 1})

    class GraduateData:
        seed_employers = staticmethod(lambda: {"enabled": False, "inserted": 0})
        seed_source_mappings = staticmethod(lambda: {})

    try:
        IMPORT.materialize_company_entities(Store, GraduateData)
    except RuntimeError as exc:
        assert str(exc) == "employer_entity_mapping_disabled"
    else:
        raise AssertionError("disabled employer mapping was accepted")


if __name__ == "__main__":
    test_database_guards_are_exact()
    test_account_fingerprint_is_stable_and_non_reversible()
    test_frozen_artifacts_group_to_expected_identity_counts()
    test_custom_import_batch_id_must_remain_source_scoped()
    print("[OK] frozen full-refresh reset/import guards")
