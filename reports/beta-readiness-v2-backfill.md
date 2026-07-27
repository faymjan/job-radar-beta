# Beta Readiness V2 Local Backfill

The run used a copy of the local SQLite golden snapshot at
`/private/tmp/jobradar-company-v2-audit.ocjtDK/golden.sqlite3`; the golden
original was not opened for writes. No PostgreSQL production endpoint was
used.

## Commands

```bash
python3 scripts/backfill_company_public_quality.py \
  --backend sqlite \
  --sqlite-path /private/tmp/jobradar-company-v2-audit.ocjtDK/golden.sqlite3 \
  --dry-run

DATABASE_BACKEND=sqlite SQLITE_DATABASE_PATH=/private/tmp/jobradar-company-v2-audit.ocjtDK/golden.sqlite3 \
  python3 app/job_radar.py beta-readiness-backfill --dry-run

DATABASE_BACKEND=sqlite SQLITE_DATABASE_PATH=/private/tmp/jobradar-company-v2-audit.ocjtDK/golden.sqlite3 \
  python3 app/job_radar.py beta-readiness-backfill

DATABASE_BACKEND=sqlite SQLITE_DATABASE_PATH=/private/tmp/jobradar-company-v2-audit.ocjtDK/golden.sqlite3 \
  python3 app/job_radar.py beta-readiness-backfill --dry-run
```

## Results

| Check | Result |
| --- | ---: |
| Canonical employers | 9,771 |
| Transition public company scope | 9,621 |
| Invalid placeholders | 138 |
| Identity conflicts | 12 |
| Location pending | 9,621 |
| Public ready under strict location gate | 0 |
| Company-quality execute changes | 0 |
| Company-quality safe rerun changes | 0 |
| Eligibility V2 first run | 15,397 |
| Eligibility V2 second run | 0 |
| Location field changes | 0 |

The zero location changes are intentional: the snapshot contains no reviewed
headquarters or registered-office evidence. Recruitment/job locations were not
promoted to company locations. The 9,621 entities remain queued for explicit
location evidence; no canonical entity, source row, job relation or watch row
was deleted.

The V2 backfill uses `eligibility_reason` as its completion marker. A legitimate
empty cohort-label list is therefore not treated as a missing backfill on a
subsequent run.
