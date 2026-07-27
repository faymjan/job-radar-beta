# Company and Job Location Data Contract

`company_location` is a reviewed company fact. `recruitment_regions` is an
aggregate of where the employer recruits or where its jobs are located. A job's
`location` is the work location for that specific opportunity. These values are
stored and exposed separately in both supported database backends.

Only evidence with `verified=true`, a non-empty `source`, and kind
`HEADQUARTERS` or `REGISTERED_OFFICE` can populate the company-level columns.
Missing or conflicting evidence remains empty and is not filled from a job.
Regions are Unicode-normalised, split on common separators, de-duplicated and
sorted. The contract version is `beta-public-v1`; the location rule is
`company-location-v1`.
