# Company Public Quality Audit

- Backend: `sqlite`
- Rule version: `company-public-v2`
- Canonical total: **9,771**
- Name ready: **9,633**
- Location ready: **0**
- Public ready: **0**

Company location is accepted only from verified headquarters or registered-office evidence. Job work locations, remote work and nationwide recruiting scope are excluded.

## Statuses

| Status | Count |
| --- | ---: |
| `IDENTITY_CONFLICT` | 12 |
| `INVALID_PLACEHOLDER` | 138 |
| `LOCATION_PENDING` | 9,621 |

## Reasons

| Reason | Count |
| --- | ---: |
| `IDENTITY_CONFLICT` | 12 |
| `LOCATION_EMPTY` | 9,771 |
| `LOCATION_UNVERIFIED` | 9,771 |
| `NAME_COHORT_PLACEHOLDER` | 6 |
| `NAME_DOLLAR_PREFIX` | 26 |
| `NAME_INTERNAL_ID` | 29 |
| `NAME_PLACEHOLDER` | 1 |
| `NAME_RECRUITMENT_LABEL` | 32 |
| `NAME_ROW_INDEX_PREFIX` | 9 |
| `NAME_STRAY_PREFIX` | 35 |
| `NAME_URL` | 29 |
| `NAME_UUID` | 26 |

## Evidence

The JSON companion contains 100 sampled evidence chains, plus source, batch, asset-status and entity-type distributions.

## Name Pattern Ledger

| Finding | Count |
| --- | ---: |
| `emptyOrWhitespaceTotal` | 0 |
| `dollarPrefixTotal` | 48 |
| `dollarNaturalNameTotal` | 22 |
| `dollarUuidTotal` | 26 |
| `bareUuidTotal` | 0 |
| `internalIdentifierTotal` | 29 |
| `urlTotal` | 29 |
| `emailTotal` | 0 |
| `placeholderTotal` | 1 |
| `strayPrefixTotal` | 35 |
| `rowIndexPrefixTotal` | 9 |
| `cohortPlaceholderTotal` | 6 |
| `recruitmentLabelTotal` | 32 |
| `unsupportedBySourceEvidenceTotal` | 0 |
| `pureNumericTotal` | 2 |
| `normalizedIdentityConflictTotal` | 12 |

## Corporate Location Ledger

| Finding | Count |
| --- | ---: |
| `emptyTotal` | 9,771 |
| `placeholderTotal` | 0 |
| `unverifiedTotal` | 9,771 |
| `conflictTotal` | 0 |
| `readyTotal` | 0 |
