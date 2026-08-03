# Company manual verification dry-run design

Status: design and dry-run tooling only. The draft schema has not been applied and production data has not been changed.

## Input contract

The importer accepts `.csv` and `.xlsx`. Each unique verification link occupies one row and the user edits only `user_verification_note`.

Required columns:

```text
review_id
current_error_name
employer_entity_id
source_id
source_row_numbers
raw_record_ids
job_titles
verification_url
user_verification_note
```

The earlier six-column workbook (`review_id`, current error name, job titles,
source row numbers, verification URL, and user note) remains importable when a
PostgreSQL resolver is supplied. The importer derives `source_id` only from an
explicit `source_id#row` value and resolves the current employer by exact
canonical name/alias lookup. Any missing or ambiguous context is blocked for
manual review. This compatibility path does not use the polluted name as a new
company fact.

Generated multi-value cells should use a JSON array or one value per line. Commas are retained as content because job titles can contain commas.

## Safety and extraction boundary

`scripts/import_company_manual_verification.py` has no execute mode. It preserves `user_note_raw` exactly and only emits reports beneath the selected output directory. A PostgreSQL resolver starts `BEGIN TRANSACTION READ ONLY` and rolls it back when finished.

Deterministic extraction recognizes only explicit user statements about page-displayed company names, legal entities, brands, enterprise nature, link failure, inability to confirm, multiple companies, and job-to-company assignments. Domains, current polluted names, and job titles are never used to invent a company fact. Exact canonical-name/alias lookup may suggest reuse of an existing employer entity; it does not broaden or fuzzy-match the name.

The JSON model is relational in shape:

```text
verification result
  -> current polluted employers (one or more existing entities)
  -> company candidates (one row per real company)
  -> evidence (one row per field and candidate in the proposed schema)
  -> job assignments (one row per source/job/root to candidate mapping)
  -> conflict flags
```

A brand without a legal entity, ambiguous existing-entity match, inconsistent enterprise nature, unresolved multi-company job assignment, or cross-review source assignment conflict is always `MANUAL_REVIEW_REQUIRED`. Results below `0.85` confidence are not write eligible.

## Existing schema assessment

The current PostgreSQL and SQLite schemas can retain employer entities, aliases, generic company field evidence, raw source records, canonical jobs, openings, and source links. They cannot represent the required review workflow without loss:

- `company_verifications` permits only one row per company key and has no raw user note or multi-company relation.
- `company_field_evidence` can hold one field value but cannot bind one note to multiple company candidates and job assignments.
- existing source/job tables describe current lineage, not proposed and approved reassignment decisions.
- JSON evidence columns are useful audit supplements but are not queryable normalized ownership for this workflow.

The unregistered draft at `docs/sql/company_manual_verification_schema_draft.sql` therefore adds normalized review, candidate, evidence, assignment, conflict, write-batch, and append-only mapping-history tables. It defines indexes, unique keys, checks, and foreign keys. It must not be applied until separately reviewed and approved.

## Future approved write sequence

1. Create and verify a database backup and PostgreSQL restore point.
2. Open one transaction and create a write-batch row tied to the explicit approval.
3. Save immutable raw notes and input hashes.
4. Save normalized candidates, field evidence, conflicts, and source/job/root assignments.
5. Abort if any approved assignment is unresolved, below `0.85`, or conflicts with another review.
6. Reuse exact existing employer entities or create approved entities. Never infer a legal name from a brand.
7. Update approved source/job/company mappings and append before/after mapping history; retain the polluted employer and its evidence.
8. Rebuild public company and opportunity projections.
9. Run `scripts/validate_company_manual_verification_write.py`, plus filter, search, detail, and pagination regression checks.
10. Commit only if every invariant passes. Otherwise roll back the whole transaction.

After a committed write, a rollback uses the write batch and `manual_verification_mapping_history` to restore previous mappings, marks newly created entities inactive when they have no prior references, rebuilds projections, reruns validation, and records `ROLLED_BACK`. Historical source records and the polluted employer are never deleted.

## Commands

Dry-run with the local PostgreSQL resolver:

```bash
JOBRADAR_DATABASE_URL='postgresql://faymeg@127.0.0.1:55441/jobradar_local' \
python3 scripts/import_company_manual_verification.py --input /absolute/path/to/user-returned-file.xlsx
```

The command produces:

```text
.runtime/reports/company-manual-verification-dry-run.json
.runtime/reports/company-manual-verification-dry-run.csv
.runtime/reports/company-manual-verification-dry-run.html
.runtime/reports/company-manual-verification-dry-run.sql
.runtime/reports/company-manual-verification-rollback-plan.md
```

The SQL report contains read-only checks and action comments only. It contains no DDL or data mutation.
