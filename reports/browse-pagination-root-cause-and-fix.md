# Browse Pagination Root Cause And Fix

## Finding

The production forensic report showed an end-to-end healthy pagination chain. Page 2 requests reached the backend with the correct `page` and `pageSize`, returned non-overlapping IDs, updated the URL and cards, and survived refresh/history navigation. The shared failure was synchronous latency plus zero user feedback, not a broken click handler or a stale bundle.

## Why Both Catalogs Failed

Both catalogs performed an expensive full read-set operation on every page request. Jobs rebuilt the Hybrid opportunity CTE, total count, catalog stats, and visibility ledger. Companies rebuilt the canonical-employer list, full Hybrid job aggregation and summary. During that work the UI retained the old page, had no spinner or `aria-busy`, and allowed repeated clicks. The same backend pattern therefore affected both pages.

## Fix

- Jobs use one paginated Hybrid statement with `COUNT(*) OVER()` and no duplicate count query.
- Companies keep canonical employers as the base and use the same paginated total pattern; zero-job employers remain in the result.
- Stats and ledger use bounded, generation-aware cache reads on list requests and dedicated refresh endpoints.
- Position classification is stored with a rule version by migration `0009`; it is backfilled idempotently and invalidated on relevant job changes.
- Company public-quality state and indexes are additive in migration `0010`.
- Vue pages retain cards, show target-page loading, disable controls, handle stale/error responses, and persist page state in the URL.

## Evidence

Production observations (from the supplied read-only report): jobs 17.4-17.5 s, companies 7.9-10 s. The final local PostgreSQL rerun measured jobs P95 425.3 ms and companies P95 487.8 ms using a reused pool. Page totals remain 16,656 jobs and 9,621 transition-public companies; canonical company total remains 9,771.

The final ordinary-user browser run against the current working tree confirmed on desktop and at 390x844:

- Companies moved from page 1 (`1-40 / 9,621`) to page 2 (`41-80 / 9,621`), changed the first company, and exposed no sampled technical-name entity.
- Jobs moved from page 1 (`1-40 / 16,656`) to page 2 (`41-80 / 16,656`) and changed the first job while retaining 40 cards.
- Both pagers were visible and clickable at the mobile viewport. URL query state changed with the requested page, and browser back/forward restored the matching page and cards.
- The deterministic delayed-response Vue tests verified the transient loading label, `aria-busy`, disabled controls, retry path and stale-response protection that are too brief to sample reliably against the optimized local API.

## Scope

No production server, production PostgreSQL, migration 0001-0007, or business data was modified. The strict company location gate is intentionally not enabled until evidence exists.
