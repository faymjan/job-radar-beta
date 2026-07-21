# JobRadar shared workspace instructions

This directory is the single canonical JobRadar working copy for both Codex and WorkBuddy.

## Collaboration

- Use `codex/<topic>` branches for larger Codex work and `workbuddy/<topic>` branches for small WorkBuddy tasks.
- Do not let both tools edit the same branch at the same time.
- Before handing work to the other tool, run `git status --short`, commit a coherent checkpoint, and record any unfinished work.
- Never create a second editable copy of the project. Temporary worktrees are allowed for genuinely parallel tasks.

## Architecture boundaries

- Python remains the authority for authentication, HttpOnly sessions, CSRF, rate limits, audit logging, user data isolation, SQLite access, collection, and scoring.
- Vue owns the `/jobs-next` interface and related client-side interaction.
- Preserve the legacy `/jobs` and `/job/:id` routes until the Vue release is explicitly promoted.
- Do not modify files in `app/static/next/` by hand. Generate them with the frontend production build.
- Do not weaken authentication, CSRF, rate limiting, audit, or per-user isolation to simplify frontend work.

## Frontend commands

Run from `frontend/`:

```bash
pnpm install --frozen-lockfile
pnpm typecheck
pnpm test
pnpm build
```

When Node is not on `PATH` in Codex Desktop, use the bundled runtime:

```bash
export PATH="/Users/faymeg/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin:/Users/faymeg/.cache/codex-runtimes/codex-primary-runtime/dependencies/bin/fallback:$PATH"
```

## Backend validation

Run from the repository root:

```bash
python3 -m compileall -q app tests
python3 tests/test_accept.py
```

Use the existing full regression and browser checks when a change affects authentication, filtering, applications, routing, deployment, or the Vue production bundle.

## Generated and private data

- Never commit `.env`, databases, logs, uploads, backups, `node_modules`, pnpm stores, or credentials.
- Keep runtime data in the existing `data/`, `logs/`, `uploads/`, and `backups/` directories.
- Preserve `pnpm-lock.yaml` for reproducible builds.

## Completion standard

- Do not report a frontend change complete until TypeScript, frontend tests, production build, Python regression, and relevant browser viewport checks pass.
- Report remaining risks and any unverified external-site behavior explicitly.

