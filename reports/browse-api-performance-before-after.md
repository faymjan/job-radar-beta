# Browse API Performance Before/After

Date: 2026-07-27  
Environment: local PostgreSQL clone at golden data volume; production comparison from `reports/pagination-p0-forensics-20260727.md`.

## Result

The production symptom was slow page transitions, not a broken pagination event. The optimized local clone keeps the same Hybrid read set and returns both page 1 and page 2 without waiting for catalog-wide aggregates.

| Endpoint | Production observation | Local before P50/P95 (reused pool) | Local after P50/P95 (reused pool) | Local after P50/P95 (new connection) | Total after |
| --- | ---: | ---: | ---: | ---: | ---: |
| `/api/v2/jobs` | 17.4-17.5 s | 7.217 / 8.489 s | 291.8 / 425.3 ms | 296.8 / 409.0 ms | 16,656 |
| `/api/v2/companies` | 7.9-10 s | 3.586 / 4.317 s | 207.9 / 487.8 ms | 221.4 / 282.4 ms | 9,621 transition-public |

The before values are a local baseline using the pre-optimization store implementation. They are not a claim that the production server had the same cache, hardware, or data snapshot. The production values are retained as the incident baseline. "New connection" closes and recreates the application pool for every sample; the test does not evict macOS filesystem cache or PostgreSQL operating-system pages, so it is cold-connection evidence rather than a destructive host cold-cache test.

## Query and Serialization

The benchmark runs 10 samples per endpoint and connection mode (page 1 and page 2, five each) and records SQL, application, and JSON time. The optimized list response uses one paginated statement with `COUNT(*) OVER()`; catalog stats and the visibility ledger are returned only from a bounded cache or from their dedicated endpoints.

| Work | Before | After | Effect |
| --- | ---: | ---: | --- |
| Job catalog stats P50 | 225.5 ms | 0.42 ms cached read | Removed from page transition |
| Job visibility ledger P50 | 553.3 ms | 0.35 ms cached read | Removed from page transition |
| Company catalog stats P50 | 201.8 ms | bounded cached read | Removed from page transition |
| Separate job count query | about 655 ms/sample | 0 | Window total shares list query |

An aggregate cache miss is a stale/empty response with freshness metadata, not a synchronous full-catalog rebuild. A dedicated stats request may refresh it. A failed refresh never prevents a page response.

## EXPLAIN Summary

Captured plans are in:

- `reports/jobs-explain-before.txt`
- `reports/jobs-explain-after.txt`
- `reports/companies-explain-before.txt`
- `reports/companies-explain-after.txt`

| Query | Before | After | Notes |
| --- | ---: | ---: | --- |
| Jobs paginated SQL | 1,087.580 ms | 356.292 ms | Classifier calls read precomputed columns; one statement includes window total |
| Companies paginated SQL | 2,075.565 ms | 273.980 ms | Canonical-employer base and zero-job `LEFT JOIN` semantics preserved |

The after plans still materialize the Hybrid CTE because it is the authoritative de-duplicated read set. The expensive per-row position classifier is no longer evaluated repeatedly. The plans contain no new unbounded result limit; page size and total remain independent.

## Cache Invalidation

Catalog writes bump `catalog_data_generation` in the same transaction. Cache keys include generation, Hybrid mode, and (for company aggregates) the company public-quality rule version. The process cache has a bounded TTL from `CATALOG_AGGREGATE_CACHE_TTL_SECONDS` (default 60 seconds, capped at 300). A stale value is explicitly labeled and is safe to serve while a dedicated refresh is pending.

## Acceptance

- Jobs page 1 and page 2 have different IDs and total 16,656.
- Companies page 1 and page 2 have different IDs; zero-job canonical companies remain eligible in transition mode.
- `POSSIBLE_MATCH`, incomplete jobs, qualification-unknown jobs, and Hybrid de-duplication are unchanged.
- No production database or server was contacted.
