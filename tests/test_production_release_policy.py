import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class ProductionReleasePolicyTests(unittest.TestCase):
    def test_sync_policy_protects_runtime_and_neighbor_services(self):
        rules = (ROOT / "deploy" / "production-sync-filter.rules").read_text()
        for name in (
                ".git", ".pnpm-store", ".runtime", ".tmp", "archive",
                "backups", "data", "logs", "migrations", "reports",
                "uploads", "releases"):
            self.assertIn(f"P /{name}/***", rules)
            self.assertIn(f"- /{name}/***", rules)
        helper = (ROOT / "deploy" / "production-release-sync.sh").read_text()
        for name in ("/deploy/.env", "/deploy/.env.*"):
            self.assertIn(f"P {name}", rules)
            self.assertIn(f"- {name}", rules)
        self.assertIn("--no-owner --no-group --omit-dir-times", helper)
        self.assertIn("--checksum", helper)
        self.assertIn("JOBRADAR_SYNC_DRY_RUN_REVIEWED", helper)
        self.assertNotIn("docker ", helper)

    def test_compose_is_loopback_source_auth_safe_and_python310(self):
        compose = (ROOT / "deploy" / "docker-compose.yml").read_text()
        dockerfile = (ROOT / "deploy" / "Dockerfile").read_text()
        self.assertIn("127.0.0.1:38080:38080", compose)
        self.assertEqual(
            compose.count("host.docker.internal:host-gateway"), 2,
            "app and profile-worker must both resolve the scoped database host alias",
        )
        self.assertIn("INSTALL_PLAYWRIGHT: ${INSTALL_PLAYWRIGHT:-0}", compose)
        self.assertIn("FROM python:3.10-slim", dockerfile)
        self.assertIn("ARG INSTALL_PLAYWRIGHT=0", dockerfile)

    @unittest.skipUnless(shutil.which("rsync"), "rsync is unavailable")
    def test_sync_filter_preserves_runtime_state_during_delete(self):
        rules = ROOT / "deploy" / "production-sync-filter.rules"
        with tempfile.TemporaryDirectory(prefix="jobradar-sync-policy-") as tmp:
            base = Path(tmp)
            stage = base / "stage"
            target = base / "target"
            stage.mkdir()
            target.mkdir()
            (stage / "app").mkdir()
            staged_formal = stage / "app" / "formal.py"
            staged_formal.write_text("new release\n", encoding="utf-8")
            (stage / ".env.production.example").write_text(
                "EXAMPLE=1\n", encoding="utf-8")
            protected = (
                ".git", ".pnpm-store", ".runtime", ".tmp", "archive",
                "backups", "data", "logs", "migrations", "reports",
                "uploads", "releases",
            )
            for directory in protected:
                path = target / directory
                path.mkdir()
                (path / "marker").write_text(directory, encoding="utf-8")
            for name in (".env", ".env.production", ".env.pre-cutover-bak"):
                (target / name).write_text(name, encoding="utf-8")
            (target / "deploy").mkdir()
            for name in (".env", ".env.pre-credential-rotation"):
                (target / "deploy" / name).write_text(name, encoding="utf-8")
            target_app = target / "app"
            target_app.mkdir()
            target_formal = target_app / "formal.py"
            target_formal.write_text("old release\n", encoding="utf-8")
            staged_stat = staged_formal.stat()
            os.utime(target_formal, ns=(staged_stat.st_atime_ns,
                                        staged_stat.st_mtime_ns))
            (target / "obsolete.txt").write_text("delete me", encoding="utf-8")
            command = [
                "rsync", "-a", "--checksum", "--delete", "--no-owner", "--no-group",
                "--omit-dir-times", f"--filter=merge {rules}",
            ]
            dry_run = subprocess.run(
                command + ["--dry-run", "--itemize-changes",
                           str(stage) + "/", str(target) + "/"],
                check=True, capture_output=True, text=True)
            changed_paths = [
                line.split(maxsplit=1)[1]
                for line in dry_run.stdout.splitlines() if " " in line
            ]
            for name in protected + (
                    ".env", ".env.production", ".env.pre-cutover-bak",
                    "deploy/.env", "deploy/.env.pre-credential-rotation"):
                self.assertFalse(any(
                    path == name or path.startswith(name.rstrip("/") + "/")
                    for path in changed_paths), (name, changed_paths))
            self.assertIn("app/formal.py", dry_run.stdout)
            subprocess.run(
                command + [str(stage) + "/", str(target) + "/"], check=True)
            self.assertFalse((target / "obsolete.txt").exists())
            self.assertEqual(
                (target / "app" / "formal.py").read_text(encoding="utf-8"),
                "new release\n")
            self.assertTrue((target / ".env.production.example").is_file())
            for directory in protected:
                self.assertEqual(
                    (target / directory / "marker").read_text(encoding="utf-8"),
                    directory)
            for name in (".env", ".env.production", ".env.pre-cutover-bak"):
                self.assertEqual(
                    (target / name).read_text(encoding="utf-8"), name)
            for name in (".env", ".env.pre-credential-rotation"):
                self.assertEqual(
                    (target / "deploy" / name).read_text(encoding="utf-8"),
                    name)


if __name__ == "__main__":
    unittest.main()
