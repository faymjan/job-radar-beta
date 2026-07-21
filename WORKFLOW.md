# Codex and WorkBuddy workflow

Canonical project path:

```text
/Users/faymeg/Projects/job-radar-beta
```

Use Codex for architecture changes, API work, migrations, complex debugging, security-sensitive changes, and broad browser validation. Use WorkBuddy for small copy, styling, configuration, and isolated maintenance changes.

Before switching tools:

1. Run `git status --short`.
2. Finish or revert partial experiments.
3. Run the tests relevant to the change.
4. Commit a coherent checkpoint on the current tool's branch.
5. Tell the next tool which branch to open and what remains.

For parallel work, create separate Git worktrees. Never run both tools against the same working tree at the same time.

The former directory under `WorkBuddy/.../多来源基线/...` is a retained migration backup, not an editable working copy.
