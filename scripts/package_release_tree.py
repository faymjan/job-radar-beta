#!/usr/bin/env python3
"""Create and verify a deterministic production release archive.

The archive contains exactly the entries covered by release_tree_digest. Tar
headers are constructed directly, so macOS xattrs and AppleDouble sidecars
cannot enter the transport artifact.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import os
import stat
import tarfile
import tempfile
from pathlib import Path
from typing import Optional

import release_tree_digest


TOP_LEVEL = "job-radar-beta"


class ReleasePackageError(RuntimeError):
    pass


def _safe_symlink_target(target: str) -> bool:
    path = Path(target)
    return bool(target) and not path.is_absolute() and ".." not in path.parts


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def create_archive(root: Path, output: Path) -> dict:
    root = root.resolve()
    output = output.resolve()
    digest = release_tree_digest.calculate_release_tree_digest(root)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("wb") as raw:
        with gzip.GzipFile(fileobj=raw, mode="wb", filename="", mtime=0) as zipped:
            with tarfile.open(fileobj=zipped, mode="w", format=tarfile.PAX_FORMAT) as tar:
                for entry in digest.entries:
                    source = root / entry.relative_path
                    arcname = f"{TOP_LEVEL}/{entry.relative_path}"
                    info = tarfile.TarInfo(arcname)
                    info.uid = info.gid = 0
                    info.uname = info.gname = ""
                    info.mtime = 0
                    info.pax_headers = {}
                    mode = source.lstat().st_mode
                    if stat.S_ISLNK(mode):
                        target = os.readlink(source)
                        if not _safe_symlink_target(target):
                            raise ReleasePackageError(
                                f"unsafe release symlink: {entry.relative_path}")
                        info.type = tarfile.SYMTYPE
                        info.linkname = target
                        info.mode = 0o777
                        info.size = 0
                        tar.addfile(info)
                    elif stat.S_ISREG(mode):
                        data = source.read_bytes()
                        if hashlib.sha256(data).hexdigest() != entry.sha256:
                            raise ReleasePackageError(
                                f"release file changed during packaging: {entry.relative_path}")
                        info.type = tarfile.REGTYPE
                        info.mode = 0o755 if mode & 0o111 else 0o644
                        info.size = len(data)
                        tar.addfile(info, io.BytesIO(data))
                    else:
                        raise ReleasePackageError(
                            f"unsupported release entry: {entry.relative_path}")
    return {
        "archive": str(output),
        "archive_bytes": output.stat().st_size,
        "archive_sha256": _sha256(output),
        **digest.proof(),
        "appledouble_entries": 0,
    }


def verify_archive(archive: Path, expected_tree_sha256: Optional[str] = None) -> dict:
    archive = archive.resolve()
    with tempfile.TemporaryDirectory(prefix="jobradar-release-verify-") as tmp:
        destination = Path(tmp)
        with tarfile.open(archive, "r:gz") as tar:
            members = tar.getmembers()
            names = [member.name for member in members]
            if len(names) != len(set(names)):
                raise ReleasePackageError("release archive contains duplicate paths")
            if any(
                    name.startswith("/") or ".." in Path(name).parts
                    or not Path(name).parts or Path(name).parts[0] != TOP_LEVEL
                    for name in names):
                raise ReleasePackageError("release archive contains an unsafe path")
            for member in members:
                if not (member.isfile() or member.issym()):
                    raise ReleasePackageError(
                        "release archive contains an unsupported entry type")
                if member.issym() and not _safe_symlink_target(member.linkname):
                    raise ReleasePackageError(
                        "release archive contains an unsafe symlink")
            if any(Path(name).name.startswith("._") or Path(name).name == ".DS_Store"
                   for name in names):
                raise ReleasePackageError("release archive contains macOS transport junk")
            tar.extractall(destination)
        root = destination / TOP_LEVEL
        digest = release_tree_digest.calculate_release_tree_digest(root)
        if expected_tree_sha256 and digest.release_tree_sha256 != expected_tree_sha256:
            raise ReleasePackageError("extracted release tree digest mismatch")
        return {
            "archive": str(archive),
            "archive_bytes": archive.stat().st_size,
            "archive_sha256": _sha256(archive),
            **digest.proof(),
            "appledouble_entries": sum(
                Path(name).name.startswith("._") for name in names),
        }


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create")
    create.add_argument("--root", type=Path, default=Path.cwd())
    create.add_argument("--output", type=Path, required=True)
    verify = sub.add_parser("verify")
    verify.add_argument("--archive", type=Path, required=True)
    verify.add_argument("--expected-tree-sha256")
    args = parser.parse_args()
    payload = (create_archive(args.root, args.output) if args.command == "create"
               else verify_archive(args.archive, args.expected_tree_sha256))
    print(json.dumps(payload, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
