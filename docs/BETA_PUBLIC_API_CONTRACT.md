# JobRadar Beta Public API Contract

Version: `beta-public-v1`
Backend support: SQLite and PostgreSQL
Additive schema migration: `0011 beta_readiness_contract`

This document is the backend contract for the Vue beta client. It does not
change the request or response shape of existing endpoints; the fields listed
below are additive. The canonical job/company tables and source facts remain
the authority. Derived fields can be rebuilt with the idempotent backfill.

## Public company scope

`GET /api/v2/companies`, `GET /api/v2/companies/{company_key}`,
`GET /api/v2/company-catalog-stats` and company watch responses use the same
public predicate:

```text
employer_status = ACTIVE
mapping_status = MAPPED
canonical_name is a natural, source-supported name
public_quality_status is not INVALID_PLACEHOLDER, IDENTITY_CONFLICT or DISABLED
```

When `ENFORCE_COMPANY_PUBLIC_QUALITY=1`, the final gate additionally requires
`public_quality_status=PUBLIC_READY` and the current company quality rule
version. During the current transition it remains `0`, so the public scope is
the audited 9,621-company catalog. `canonical_total` (currently 9,771) is an
admin governance metric and is never the public `total`.

Zero-job employers stay in the public scope when their identity passes the
same predicate. Their counts are zero and the client should show an empty
recruitment state rather than remove the company.

### Public company fields

Company list and company detail responses keep the legacy `company` and
`company_nature` fields for compatibility and add these stable names:

```json
{
  "company_name": "Example Co.",
  "industry": "Technology",
  "ownership_type": null,
  "company_location": "Shanghai",
  "company_location_type": "HEADQUARTERS",
  "company_location_verified": true,
  "recruitment_regions": ["Shanghai", "Shenzhen"],
  "job_count": 0,
  "is_watched": false
}
```

`company_location_verified` is derived only from a reviewed company-level
location value and type. Missing or unreliable values are `null` (or `[]` for
`recruitment_regions`); the API never substitutes display copy such as
`未公开` or `待补充`. `company_location_source` and
`company_location_verified_at` remain governance-only fields and are omitted
from ordinary company list/detail/watch payloads.

## Location contract

Company location and recruitment/job locations are different facts:

| Field | Meaning | Evidence rule |
| --- | --- | --- |
| `company_location` | A company-level address value | Only reviewed `HEADQUARTERS` or `REGISTERED_OFFICE` evidence |
| `location_type` | `HEADQUARTERS` or `REGISTERED_OFFICE` | Empty when the company location is not verified |
| `recruitment_regions` | Normalised regions appearing in job/source facts | Never promoted to company location |
| `job_locations` | Compatibility alias for the company job-location aggregate | Same values as `recruitment_regions`; individual job `location` remains authoritative on a job |

Recruitment regions are normalised with Unicode NFKC, whitespace folding,
separator splitting and deterministic sorting. Placeholder values such as
`未知`, `未公开`, `全国` and `远程` are omitted. No job work location is copied
into `company_location`.

The additive employer columns are `company_location`,
`company_location_type`, `company_location_source`,
`company_location_verified_at` and JSON `recruitment_regions`. Existing
`public_quality_evidence` remains the evidence record and is not overwritten.

## Job display contract

`GET /api/v2/jobs`, job detail, company job lists and legacy opportunity target
responses expose one additive `user_display_status`. Existing booleans remain
for compatibility, but clients should use this field for the primary label.

Allowed values and precedence (highest first):

| Value | Meaning |
| --- | --- |
| `CLOSED` | Explicit `OFFICIAL_CLOSED` |
| `EXPIRED` | Deadline has expired |
| `STATUS_UNKNOWN` | Source did not provide a reliable status |
| `NEEDS_INFORMATION` | A concrete job is identifiable but a public field is missing |
| `QUALIFICATION_UNKNOWN` | Graduate qualification has not been decided |
| `CLOSING_SOON` | `CLOSING_SOON` or `DUE_TODAY` |
| `OPEN` | Normal currently open opportunity |

The status is a sort/label field, not a visibility filter. In particular,
`NEEDS_INFORMATION`, `QUALIFICATION_UNKNOWN` and `STATUS_UNKNOWN` jobs remain
in the public job catalog. The persisted cache columns are
`user_display_status`, `user_display_status_version` and
`user_display_status_updated_at`; the SQL read path has a deterministic
fallback for rows not yet backfilled.

## Graduate Eligibility V2

The side table `job_graduate_eligibility` keeps the existing evidence and
`audience_type` enum and adds explicit three-state values:

```json
{
  "eligibility_status": "ELIGIBLE|NOT_ELIGIBLE|UNKNOWN",
  "fresh_graduate_status": "ELIGIBLE|NOT_ELIGIBLE|UNKNOWN",
  "previous_graduate_status": "ELIGIBLE|NOT_ELIGIBLE|UNKNOWN",
  "current_student_status": "ELIGIBLE|NOT_ELIGIBLE|UNKNOWN",
  "eligibility_rule_version": "graduate-eligibility-v2"
}
```

`UNKNOWN` is evidence uncertainty, not a reason to hide a job. The old boolean
fields and audience enum remain unchanged for API and migration compatibility.

The additive V2 evidence fields are exposed on job responses when available:

```json
{
  "actual_graduation_date": "2021-06-30",
  "expected_graduation_date": null,
  "graduation_status": "GRADUATED",
  "graduation_date_source": "candidate_profile",
  "graduation_date_confidence": 0.99,
  "graduation_cohort_year": 2021,
  "months_since_graduation": 60,
  "accepted_graduation_date_from": "2021-07-27",
  "accepted_graduation_date_to": "2026-07-27",
  "recruitment_cohort_labels": ["PAST_GRADUATE", "GRADUATED_0_5_YEARS"],
  "min_experience_months": 12,
  "max_experience_months": 36,
  "accepts_current_students": false,
  "accepts_fresh_graduates": true,
  "accepts_past_graduates": true,
  "eligibility_evidence": {},
  "eligibility_result": "ELIGIBLE",
  "eligibility_reason": "RULE_SIGNAL_MATCH"
}
```

Graduation dates and work experience are calculated independently. A known
actual date is used for elapsed months and the 0--5 year cohort label; an
expected date is never treated as an already completed graduation. Missing
dates remain `null`, missing booleans remain `null`, and evidence is retained
as structured JSON for review. Migration `0012` is additive and can be safely
rerun after `0011`.

## Endpoints and pagination

All list totals are calculated before `LIMIT/OFFSET`. `page` is one-based and
`pageSize` is the canonical request parameter. `page_size` remains accepted by
`/api/v2/companies` and `/api/v2/jobs` for older clients. Every response
contains `items`, `page`, `pageSize`, `total` and `totalPages`.

`includeCatalogStats=0`, `includeVisibilityLedger=0` and `includeSummary=0`
allow the client to request a fast page response. Expensive aggregate results
are served from the bounded, generation-keyed cache or their dedicated
statistics endpoint and never block a normal page response.

## Backfill and verification

From the repository root, with a local SQLite database:

```bash
JOBRADAR_DATA_DIR=/tmp/jobradar-beta-local \
  python3 app/job_radar.py beta-readiness-backfill --dry-run
JOBRADAR_DATA_DIR=/tmp/jobradar-beta-local \
  python3 app/job_radar.py beta-readiness-backfill
```

For PostgreSQL use a database name containing `test` and an explicit URL:

```bash
DATABASE_BACKEND=postgresql DATABASE_URL=postgresql://.../jobradar_beta_test \
  python3 app/job_radar.py beta-readiness-backfill --dry-run
```

The command is safe to rerun. It updates only derived contract columns and
leaves raw source data, primary keys, canonical membership and user data
untouched.
