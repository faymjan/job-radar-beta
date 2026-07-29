#!/usr/bin/env python3
"""Phase1 mutation/report scripts accept only the frozen full-refresh database."""

import importlib.util
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = (
    "finalize_fresh_data.py",
    "phase1_final_baseline.py",
    "validate_status_parse_p0.py",
    "import_tencent_company_leads.py",
)
ALLOWED = (
    "postgresql://operator@127.0.0.1:55441/"
    "jobradar_full_refresh_20260730_test"
)
REJECTED = (
    "postgresql://operator@127.0.0.1:55441/jobradar_local",
    "postgresql://operator@127.0.0.1:55441/jobradar_preview_test",
    "postgresql://operator@127.0.0.1:55441/jobradar_integration_test",
    "postgresql://operator@127.0.0.1:55441/jobradar_uat_test",
    "postgresql://operator@127.0.0.1:5432/jobradar_full_refresh_20260730_test",
)


def load_script(name):
    path = ROOT / "scripts" / "phase1" / name
    spec = importlib.util.spec_from_file_location("scope_" + path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    for name in SCRIPTS:
        module = load_script(name)
        assert module.guarded_target(ALLOWED) == "jobradar_full_refresh_20260730_test"
        for database_url in REJECTED:
            try:
                module.guarded_target(database_url)
            except SystemExit:
                continue
            raise AssertionError(f"{name} accepted forbidden database: {database_url}")
    print("[OK] phase1 scripts are locked to 127.0.0.1:55441/jobradar_full_refresh_20260730_test")


if __name__ == "__main__":
    main()
