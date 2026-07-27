# Migration Checksum Safety

## Applied Set

The staging-like local PostgreSQL clone reports all expected migrations as `APPLIED` with no checksum mismatch:

| Version | State |
| --- | --- |
| 0001-0007 | APPLIED |
| 0009 | APPLIED |
| 0010 | APPLIED |
| 0011 | ADDITIVE, checkpoint 1 |
| 0012 | ADDITIVE, checkpoint 2 |

Migration `0001` retains checksum `77200a63834c9dfa9316655c34ae4568c29ad4df48e0ee6d10835ddae00b4015`. The removed/unused `0008` is not reintroduced and no ledger row is edited.

## Safety Decisions

- `app/schema.sql` was not changed, so the v0001 checksum input remains stable.
- `0009_position_classification_cache` adds classifier cache columns and a safe backfill path.
- `0010_company_public_quality` adds quality fields, audit rows, an index, and a status check; it is additive and idempotent.
- Existing migration files are not rewritten. The runner refuses a checksum mismatch before applying later work.
- `0011_beta_readiness_contract` and `0012_graduate_eligibility_v2` are new
  versions after the applied set; they do not reuse the orphaned `0008` row.
- PostgreSQL execution of 0011/0012 still requires a local staging URL and is
  intentionally not claimed by the SQLite-only backfill evidence in this
  workspace.
- No destructive migration or production migration was executed.

## Verification Command

```bash
PYTHONPATH=/private/tmp/jobradar-pg-deps \
DATABASE_BACKEND=postgresql \
DATABASE_URL=postgresql://USER@127.0.0.1:55441/jobradar_p0p1_quality_v2_test \
python3 scripts/manage_postgres_migrations.py status
```

The actual passwordless local URL is intentionally not committed. The command output was captured on the local clone only; all nine expected entries are `APPLIED`.
