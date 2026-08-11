import importlib.util
import json
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
SPEC = importlib.util.spec_from_file_location(
    "package_release_tree", ROOT / "scripts" / "package_release_tree.py")
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)


class ReleasePackageTests(unittest.TestCase):
    def test_archive_is_digest_exact_and_contains_no_appledouble(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "source"
            root.mkdir()
            (root / "app.py").write_text("print('ok')\n", encoding="utf-8")
            (root / ".runtime").mkdir()
            (root / ".runtime" / "secret").write_text("excluded", encoding="utf-8")
            (root / "._app.py").write_text("junk", encoding="utf-8")
            archive = Path(tmp) / "release.tar.gz"
            created = module.create_archive(root, archive)
            verified = module.verify_archive(
                archive, created["release_tree_sha256"])
            self.assertEqual(verified["appledouble_entries"], 0)
            self.assertEqual(created["release_tree_sha256"],
                             verified["release_tree_sha256"])
            with tarfile.open(archive, "r:gz") as tar:
                self.assertNotIn("job-radar-beta/.runtime/secret", tar.getnames())
                self.assertNotIn("job-radar-beta/._app.py", tar.getnames())

    def test_archive_is_byte_deterministic(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "source"
            root.mkdir()
            (root / "formal.txt").write_text("value\n", encoding="utf-8")
            first, second = Path(tmp) / "a.tar.gz", Path(tmp) / "b.tar.gz"
            one = module.create_archive(root, first)
            two = module.create_archive(root, second)
            self.assertEqual(one["archive_sha256"], two["archive_sha256"])

    def test_archive_verifier_rejects_unsafe_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "unsafe.tar.gz"
            with tarfile.open(archive, "w:gz") as tar:
                info = tarfile.TarInfo("job-radar-beta/link")
                info.type = tarfile.SYMTYPE
                info.linkname = "../../outside"
                tar.addfile(info)
            with self.assertRaisesRegex(
                    module.ReleasePackageError, "unsafe symlink"):
                module.verify_archive(archive)


if __name__ == "__main__":
    unittest.main()
