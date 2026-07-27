# Job Browse Performance Before/After

This report is retained as the job-specific companion to `browse-api-performance-before-after.md`.

| Measurement | Before | After |
| --- | ---: | ---: |
| Production page transition | 17.4-17.5 s | local optimized P95 425.3 ms |
| Local reused-pool P50 | 7.217 s | 291.8 ms |
| Local reused-pool P95 | 8.489 s | 425.3 ms |
| Local new-connection P50/P95 | 7.972 / 8.620 s | 296.8 / 409.0 ms |
| Main SQL EXPLAIN | 1,087.580 ms | 356.292 ms |
| Jobs total | 16,656 | 16,656 |

The optimized request does not synchronously rebuild `get_job_catalog_stats` or `get_job_visibility_ledger`. It returns cached values with freshness metadata when available and exposes `/api/v2/job-catalog-stats` for independent refresh. The Hybrid CTE, incomplete-job visibility, qualification-unknown visibility, and `POSSIBLE_MATCH` rules are unchanged.
