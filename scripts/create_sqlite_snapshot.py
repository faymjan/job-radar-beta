#!/usr/bin/env python3
"""Create and verify a transactionally consistent SQLite backup snapshot."""

import argparse
import os
import sqlite3
import sys
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--pages", type=int, default=1000,
                        help="pages copied per backup step")
    args = parser.parse_args()

    source_path = os.path.realpath(args.source)
    output_path = os.path.abspath(args.output)
    if not os.path.isfile(source_path):
        raise SystemExit(f"source does not exist: {source_path}")
    if os.path.exists(output_path):
        raise SystemExit(f"output already exists: {output_path}")
    if source_path == os.path.realpath(output_path):
        raise SystemExit("source and output must be different files")
    if args.pages < 1:
        raise SystemExit("--pages must be positive")

    output_dir = os.path.dirname(output_path)
    os.makedirs(output_dir, exist_ok=True)
    descriptor, temporary_path = tempfile.mkstemp(
        prefix=".jobradar-snapshot-", suffix=".sqlite3", dir=output_dir)
    os.close(descriptor)
    try:
        source = sqlite3.connect(
            "file:" + source_path.replace("?", "%3f") + "?mode=ro", uri=True)
        target = sqlite3.connect(temporary_path)
        try:
            source.backup(target, pages=args.pages)
            target.commit()
            quick = target.execute("PRAGMA quick_check").fetchone()[0]
            foreign_keys = target.execute("PRAGMA foreign_key_check").fetchall()
            if str(quick).lower() != "ok" or foreign_keys:
                raise RuntimeError(
                    f"snapshot validation failed: quick_check={quick}, "
                    f"foreign_key_errors={len(foreign_keys)}")
        finally:
            target.close()
            source.close()
        os.replace(temporary_path, output_path)
        print(f"snapshot created: {output_path}")
        print(f"size_bytes: {os.path.getsize(output_path)}")
        return 0
    except Exception as exc:
        try:
            os.unlink(temporary_path)
        except FileNotFoundError:
            pass
        print(f"snapshot failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
