#!/usr/bin/env python3
"""Compute JobRadar's canonical production working-tree digest.

The digest covers regular files and symbolic links in the release working tree.
It intentionally ignores filesystem metadata. Symbolic links are not followed;
their per-entry digest is SHA-256(``b"symlink\\0" + normalized_target``).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import unicodedata
from dataclasses import dataclass
from pathlib import Path


CANONICAL_MANIFEST_FORMAT = "sha256-space-posix-nfc-path-lf-v1"
ROOT_EXCLUDED_DIRECTORY_NAMES = {
    ".git",
    ".pnpm-store",
    ".runtime",
    ".tmp",
    "backups",
    "data",
    "logs",
    "reports",
    "releases",
    "uploads",
}
EXCLUDED_DIRECTORY_NAMES = {
    ".pytest_cache",
    ".vite",
    "__pycache__",
    "coverage",
    "node_modules",
    "playwright-report",
    "test-results",
}
EXCLUDED_FILE_SUFFIXES = (
    ".har",
    ".log",
    ".pyc",
    ".pyo",
    ".trace",
    ".tsbuildinfo",
)
EXCLUDED_FILE_NAMES = {".coverage", ".DS_Store"}
SYMLINK_PREFIX = b"symlink\0"


class ReleaseTreeDigestError(RuntimeError):
    """Raised when a release tree cannot be represented deterministically."""


@dataclass(frozen=True)
class ReleaseTreeEntry:
    relative_path: str
    sha256: str


@dataclass(frozen=True)
class ReleaseTreeDigest:
    release_tree_sha256: str
    included_file_count: int
    canonical_manifest_sha256: str
    canonical_manifest_format: str
    entries: tuple[ReleaseTreeEntry, ...]

    def proof(self) -> dict:
        return {
            "release_tree_sha256": self.release_tree_sha256,
            "included_file_count": self.included_file_count,
            "canonical_manifest_sha256": self.canonical_manifest_sha256,
            "canonical_manifest_format": self.canonical_manifest_format,
        }


def normalize_relative_path(parts: tuple[str, ...]) -> str:
    """Return a portable POSIX path, rejecting ambiguous path spellings."""
    normalized_parts = []
    for raw_part in parts:
        part = unicodedata.normalize("NFC", raw_part)
        if not part or part in {".", ".."}:
            raise ReleaseTreeDigestError("release path contains an unsafe component")
        if any(character in part for character in ("\0", "\n", "\r", "/")):
            raise ReleaseTreeDigestError(
                "release path contains NUL, newline, carriage return, or slash")
        try:
            part.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ReleaseTreeDigestError(
                "release path is not valid UTF-8") from exc
        normalized_parts.append(part)
    if not normalized_parts:
        raise ReleaseTreeDigestError("release path cannot be empty")
    return "/".join(normalized_parts)


def _excluded(parts: tuple[str, ...], *, is_directory: bool) -> bool:
    if parts[0] in ROOT_EXCLUDED_DIRECTORY_NAMES:
        return True
    if any(part in EXCLUDED_DIRECTORY_NAMES for part in parts):
        return True
    name = parts[-1]
    if is_directory:
        return False
    if name in EXCLUDED_FILE_NAMES or name.endswith(EXCLUDED_FILE_SUFFIXES):
        return True
    if name.startswith("._"):
        return True
    # Runtime environment files may contain secrets. Examples remain release
    # inputs and are included (for example deploy/.env.production.example).
    if (name == ".env" or name.startswith(".env.")) and not name.endswith(
            ".example"):
        return True
    return False


def _hash_regular_file(path: Path) -> str:
    before = path.lstat()
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    after = path.lstat()
    identity_before = (
        before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
    identity_after = (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)
    if identity_before != identity_after:
        raise ReleaseTreeDigestError(
            f"release file changed while hashing: {path}")
    return digest.hexdigest()


def _hash_symlink(path: Path) -> str:
    try:
        target = unicodedata.normalize("NFC", os.readlink(path))
        encoded = target.encode("utf-8")
    except (OSError, UnicodeEncodeError) as exc:
        raise ReleaseTreeDigestError(
            f"symbolic link target is not deterministic: {path}") from exc
    if any(character in target for character in ("\0", "\n", "\r")):
        raise ReleaseTreeDigestError(
            f"symbolic link target contains an unsafe character: {path}")
    return hashlib.sha256(SYMLINK_PREFIX + encoded).hexdigest()


def _collect_entries(root: Path) -> tuple[ReleaseTreeEntry, ...]:
    entries: list[ReleaseTreeEntry] = []
    seen_paths: set[str] = set()

    def visit(directory: Path, raw_parts: tuple[str, ...]) -> None:
        try:
            children = list(os.scandir(directory))
        except OSError as exc:
            raise ReleaseTreeDigestError(
                f"cannot read release directory: {directory}") from exc
        for child in children:
            child_parts = raw_parts + (child.name,)
            try:
                mode = child.stat(follow_symlinks=False).st_mode
            except OSError as exc:
                raise ReleaseTreeDigestError(
                    f"cannot inspect release entry: {child.path}") from exc
            is_directory = stat.S_ISDIR(mode)
            if _excluded(child_parts, is_directory=is_directory):
                continue
            path = Path(child.path)
            if is_directory:
                visit(path, child_parts)
                continue
            relative_path = normalize_relative_path(child_parts)
            if relative_path in seen_paths:
                raise ReleaseTreeDigestError(
                    f"release paths collide after Unicode normalization: {relative_path}")
            seen_paths.add(relative_path)
            if stat.S_ISREG(mode):
                entry_sha = _hash_regular_file(path)
            elif stat.S_ISLNK(mode):
                entry_sha = _hash_symlink(path)
            else:
                raise ReleaseTreeDigestError(
                    f"unsupported special file in release tree: {relative_path}")
            entries.append(ReleaseTreeEntry(relative_path, entry_sha))

    visit(root, ())
    entries.sort(key=lambda entry: entry.relative_path.encode("utf-8"))
    return tuple(entries)


def calculate_release_tree_digest(root: Path) -> ReleaseTreeDigest:
    resolved = root.expanduser().resolve()
    if not resolved.is_dir():
        raise ReleaseTreeDigestError("release root must be an existing directory")
    try:
        entries = _collect_entries(resolved)
    except ReleaseTreeDigestError:
        raise
    except OSError as exc:
        raise ReleaseTreeDigestError(
            "release tree changed or became unreadable while hashing") from exc
    manifest = b"".join(
        f"{entry.sha256} {entry.relative_path}\n".encode("utf-8")
        for entry in entries
    )
    manifest_sha = hashlib.sha256(manifest).hexdigest()
    return ReleaseTreeDigest(
        release_tree_sha256=manifest_sha,
        included_file_count=len(entries),
        canonical_manifest_sha256=manifest_sha,
        canonical_manifest_format=CANONICAL_MANIFEST_FORMAT,
        entries=entries,
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path.cwd())
    args = parser.parse_args()
    result = calculate_release_tree_digest(args.root)
    print(json.dumps(result.proof(), sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
