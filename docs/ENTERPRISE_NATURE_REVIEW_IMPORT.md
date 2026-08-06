# Enterprise nature review import

`scripts/validate_enterprise_nature_review.py` validates a GPT-filled CSV,
JSON, or review workbook without changing `jobradar_local`. It requires exact
`canonical_employer_id` values, the controlled enterprise-nature enum, and
`review_decision` in `CONFIRMED`, `NEEDS_REVIEW`, or `UNRESOLVED`.

`scripts/import_enterprise_nature_review.py` defaults to the same read-only
dry-run. It only plans rows with `review_decision=CONFIRMED`; pending decisions
remain untouched. It refuses to overwrite `MANUAL_CONFIRMED`, records the input
SHA and reviewer, and its guarded apply path uses a serializable transaction,
batch idempotency, append-only `company_field_evidence` and
`company_organization_change_history`. A future operator must make a verified
local backup and explicitly set `JOBRADAR_ALLOW_ENTERPRISE_NATURE_APPLY=1`
before applying. No apply was run for the 2026-08-05 audit.

Example validation:

```bash
python3 scripts/validate_enterprise_nature_review.py review.csv \
  --output /private/tmp/enterprise-nature-validation.json
```

Example dry-run:

```bash
python3 scripts/import_enterprise_nature_review.py review.csv \
  --batch-id enterprise-nature-gpt-20260805-v1 --reviewer gpt-web --dry-run
```

The input must not contain passwords, cookies, sessions, or unrelated user
data. `confirmed_enterprise_nature` is required only for `CONFIRMED`; it must
be empty for the other decisions.
