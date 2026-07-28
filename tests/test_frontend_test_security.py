#!/usr/bin/env python3
"""Frontend scripts must not contain machine paths or credential fallbacks."""

import os
import re


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRONTEND = os.path.join(ROOT, "frontend")
EXTENSIONS = (".cjs", ".mjs", ".js", ".ts", ".vue")
named_scripts = (
    os.path.join(FRONTEND, "verify_entry_quick.mjs"),
    os.path.join(FRONTEND, "e2e", "jr_5175_verify.cjs"),
    os.path.join(FRONTEND, "e2e", "release-candidate-33.mjs"),
)

for script in named_scripts:
    assert os.path.isfile(script), script

for directory, folders, files in os.walk(FRONTEND):
    folders[:] = [name for name in folders if name not in ("node_modules", "dist")]
    for filename in files:
        if not filename.endswith(EXTENSIONS):
            continue
        path = os.path.join(directory, filename)
        with open(path, "r", encoding="utf-8") as handle:
            content = handle.read()
        assert "/Users/faymeg/" not in content, path
        assert "chromium_headless_shell" not in content, path
        assert not re.search(r"channel\s*:\s*['\"]chrome['\"]", content), path
        fallbacks = re.findall(
            r"process\.env\.[A-Z0-9_]+\s*\|\|\s*(['\"])(.*?)\1",
            content,
        )
        assert all(value == "" for _, value in fallbacks), (path, fallbacks)

with open(os.path.join(ROOT, ".env.example"), "r", encoding="utf-8") as handle:
    env_example = handle.read().splitlines()
for line in env_example:
    if not line or line.lstrip().startswith("#") or "=" not in line:
        continue
    key, value = line.split("=", 1)
    if any(marker in key for marker in ("PASSWORD", "SECRET", "TOKEN", "KEY")):
        assert not value.strip(), key

print("frontend test security: PASS")
