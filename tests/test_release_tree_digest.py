#!/usr/bin/env python3
"""Tests for the canonical production release-tree digest."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unicodedata
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "release_tree_digest.py"
SPEC = importlib.util.spec_from_file_location("release_tree_digest", SCRIPT)
module = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
sys.modules[SPEC.name] = module
SPEC.loader.exec_module(module)


class ReleaseTreeDigestTests(unittest.TestCase):
    def _tree(self, root: Path) -> None:
        (root / "app").mkdir()
        (root / "scripts").mkdir()
        (root / "deploy").mkdir()
        (root / "app" / "main.py").write_bytes(b"one\n")
        (root / "scripts" / "worker.py").write_bytes(b"two\n")
        (root / "deploy" / "docker-compose.yml").write_bytes(b"three\n")

    def test_formal_file_change_add_and_delete_change_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._tree(root)
            initial = module.calculate_release_tree_digest(root)
            formal = root / "app" / "main.py"
            formal.write_bytes(b"One\n")
            changed = module.calculate_release_tree_digest(root)
            self.assertNotEqual(initial.release_tree_sha256, changed.release_tree_sha256)
            added = root / "app" / "new.py"
            added.write_bytes(b"new\n")
            with_added = module.calculate_release_tree_digest(root)
            self.assertNotEqual(changed.release_tree_sha256, with_added.release_tree_sha256)
            added.unlink()
            after_delete = module.calculate_release_tree_digest(root)
            self.assertEqual(changed.release_tree_sha256, after_delete.release_tree_sha256)
            formal.unlink()
            without_formal = module.calculate_release_tree_digest(root)
            self.assertNotEqual(changed.release_tree_sha256, without_formal.release_tree_sha256)

    def test_runtime_reports_and_private_runtime_files_are_excluded(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._tree(root)
            initial = module.calculate_release_tree_digest(root)
            for directory in (
                    ".runtime", "reports", "backups", "uploads", "data",
                    "releases"):
                path = root / directory
                path.mkdir()
                (path / "changed.bin").write_bytes(os.urandom(32))
            (root / ".env").write_text("SECRET=value\n", encoding="utf-8")
            (root / "run.har").write_text("trace", encoding="utf-8")
            after = module.calculate_release_tree_digest(root)
            self.assertEqual(initial.release_tree_sha256, after.release_tree_sha256)
            self.assertEqual(initial.included_file_count, after.included_file_count)

    def test_manifest_uses_utf8_byte_order_and_nfc_posix_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._tree(root)
            (root / "app" / "z.py").write_bytes(b"z")
            (root / "app" / "A.py").write_bytes(b"a")
            result = module.calculate_release_tree_digest(root)
            paths = [entry.relative_path for entry in result.entries]
            self.assertEqual(paths, sorted(paths, key=lambda value: value.encode("utf-8")))
            decomposed = "re\u0301sume\u0301.py"
            self.assertEqual(
                module.normalize_relative_path(("app", decomposed)),
                "app/" + unicodedata.normalize("NFC", decomposed),
            )
            manifest = b"".join(
                f"{entry.sha256} {entry.relative_path}\n".encode("utf-8")
                for entry in result.entries)
            self.assertEqual(
                hashlib.sha256(manifest).hexdigest(), result.release_tree_sha256)
            self.assertEqual(
                result.release_tree_sha256, result.canonical_manifest_sha256)

    @unittest.skipUnless(hasattr(os, "symlink"), "symlinks unavailable")
    def test_symlink_hashes_tagged_normalized_target_without_following(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._tree(root)
            link = root / "app" / "entry-link"
            os.symlink("main.py", link)
            result = module.calculate_release_tree_digest(root)
            entry = next(item for item in result.entries
                         if item.relative_path == "app/entry-link")
            expected = hashlib.sha256(
                module.SYMLINK_PREFIX + b"main.py").hexdigest()
            self.assertEqual(expected, entry.sha256)

    def test_cli_reports_canonical_digest_and_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._tree(root)
            result = subprocess.run(
                [sys.executable, str(SCRIPT), "--root", str(root)],
                check=True, capture_output=True, text=True)
            payload = json.loads(result.stdout)
            self.assertRegex(payload["release_tree_sha256"], r"^[0-9a-f]{64}$")
            self.assertEqual(payload["included_file_count"], 3)
            self.assertEqual(
                payload["release_tree_sha256"],
                payload["canonical_manifest_sha256"])


if __name__ == "__main__":
    unittest.main()
