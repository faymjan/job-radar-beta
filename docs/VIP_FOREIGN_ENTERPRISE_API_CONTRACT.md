# VIP foreign-enterprise job content contract

Status: interface contract for first-release implementation

Version: `foreign-enterprise-access-v1`

## Scope and invariants

This contract controls fields returned for jobs that are proven to belong to a
foreign enterprise. It does not change catalog membership, canonicalization,
deduplication, ordering, pagination, or any job/company `total`.

The backend is the sole policy authority. Clients must not infer enterprise
nature from company names, English text, or terms such as `international` or
`overseas`.

## Enterprise nature and evidence

`jobs.enterprise_nature` uses this closed enum:

- `FOREIGN_ENTERPRISE`
- `STATE_OWNED_ENTERPRISE`
- `PRIVATE_ENTERPRISE`
- `JOINT_VENTURE`
- `GOVERNMENT_OR_PUBLIC_INSTITUTION`
- `NONPROFIT_OR_SOCIAL_ORGANIZATION`
- `OTHER`
- `UNKNOWN`

Missing and unrecognized values are treated as `UNKNOWN`. Only
`FOREIGN_ENTERPRISE` can be content-restricted, and only when all evidence
requirements below are met.

The auditable evidence fields are:

- `enterprise_nature_evidence_type`: one of `SOURCE_EXPLICIT`,
  `OFFICIAL_WEBSITE`, `OFFICIAL_CAREERS_SITE`, `VERIFIED_REGISTRY`, or empty.
- `enterprise_nature_evidence_url`: source URL when one exists.
- `enterprise_nature_evidence_detail`: short source value or registry fact,
  never a keyword-based inference.
- `enterprise_nature_evidence_captured_at`: ISO-8601 capture/verification time.
- `enterprise_nature_evidence_confidence`: number from `0` through `1`.
- `enterprise_nature_rule_version`: classification rule version.

`FOREIGN_ENTERPRISE` is proven for access control only when the evidence type
is allowed, evidence detail is non-empty, confidence is at least `0.8`, and the
capture time and rule version are present. `OFFICIAL_WEBSITE`, `OFFICIAL_CAREERS_SITE`, and
`VERIFIED_REGISTRY` additionally require an HTTP(S) evidence URL. An explicit
source field may omit a URL because its source record is already auditable.
When any requirement is absent, the backend treats the access classification
as `UNKNOWN` and does not lock the job.

## Job response

The ordinary authenticated job list and detail endpoints add:

```json
{
  "enterprise_nature": "FOREIGN_ENTERPRISE",
  "content_access": {
    "policyVersion": "foreign-enterprise-access-v1",
    "fullContent": false,
    "reason": "foreign_enterprise_vip_required"
  }
}
```

Evidence provenance remains internal unless an administrator requests the
ordinary endpoint with administrator privileges.

For a free user and a proven `FOREIGN_ENTERPRISE` job, the backend returns:

- job ID, title, company, location, update time, public status, and other basic
  catalog facts;
- `basic_summary`, a bounded plain-text summary safe for the free preview;
- `requirements: null`, `requirements_zh: null`, `apply_url: null`,
  `apply_instruction: null`, and `notice_url: null`;
- no match/AI analysis payload.

VIP users and active administrators receive the complete job response,
including responsibilities/requirements and official application fields.
Administrators are treated as entitled independently of membership tier.

`UNKNOWN` and every non-foreign enum value remain fully visible to all
authenticated users. The backend never locks an uncertain job.

## Protected actions

For a free user targeting a proven `FOREIGN_ENTERPRISE` job:

- endpoints that return job-specific AI analysis or match detail return `403`
  with error code `foreign_enterprise_vip_required`;
- endpoints that create or update a job-specific subscription/notification
  return the same `403` error;
- an application action that would disclose or redirect to the official apply
  URL returns the same `403` error.

General account data and existing free catalog browsing remain unchanged.

## Role matrix

| Actor | Basic catalog fields | Full duties/requirements | Apply fields | Job AI analysis | Job subscription |
|---|---:|---:|---:|---:|---:|
| Free | yes | redacted for proven foreign jobs | redacted for proven foreign jobs | denied for proven foreign jobs | denied for proven foreign jobs |
| VIP | yes | yes | yes | yes | yes |
| Admin / superadmin | yes | yes | yes | yes | yes |
