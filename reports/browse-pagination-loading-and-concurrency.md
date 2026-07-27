# Browse Pagination Loading And Concurrency

## Root Cause

Production read-only evidence confirmed that pagination events, URL state, query keys, authentication, and the deployed bundle were correct. The page transition waited 8-17.5 seconds for the API while the UI showed no in-flight state. Users perceived a dead button because the old page remained visible and the button stayed clickable.

## Frontend Behavior After Fix

- `CompaniesPage` and `JobsPage` keep the displayed response while the target response is loading.
- The list region and pagination navigation expose `aria-busy="true"`.
- A target-page status is rendered immediately: `正在加载第 N 页`.
- Previous, next, jump, and page-size controls are disabled while the request is in flight.
- TanStack Query keys include the complete page and page-size request state.
- Vue Router query state stores page and page size; refresh and browser back/forward restore the page.
- An aborted or stale response cannot replace a newer displayed page. A failed target leaves the old page and exposes a retry action.
- Successful navigation updates the page and cards together and scrolls the results region to the top.
- `pageSize` is the canonical API parameter; the backend accepts legacy `page_size` for compatibility.

## Tests

`frontend/src/features/jobs/BrowsePagination.test.ts` covers companies and jobs: loading feedback, disabled controls, duplicate-click protection, stale responses, failure/retry, history restoration, filter-only page reset, and detail selection without a duplicate list request. `Pagination.test.ts` covers one-based transitions, bounded jumps, and loading semantics.

The targeted frontend suite passed: 12 files, 64 tests. TypeScript and production build also passed. The tests assert that first-page and second-page fixtures have different IDs, the URL changes to page 2, and a late page-2 response is ignored after returning to page 1.

## Mobile

The same controls remain visible and disabled rather than covered by an overlay at 390x844. The responsive pager wraps within the results region; loading feedback is local to the list and does not blank the cards.

Final in-app browser verification used the ordinary-user path against the local PostgreSQL quality clone and the production Vue bundle:

- Companies: page 1 showed `1-40 / 9,621`, page 2 showed `41-80 / 9,621`; the first company changed from `21世纪数字传媒` to `Akuna Capital` and no technical-name entity appeared on either sampled page.
- Jobs: page 1 showed `1-40 / 16,656`, page 2 showed `41-80 / 16,656`; the first job changed and both pages contained 40 cards.
- At 390x844 both pagers and their next-page buttons were visible and enabled while idle. Page transitions updated the URL and cards together.
- Browser back/forward restored job page 1/page 2 and their corresponding first card. Company page state was likewise restored on back navigation.

The optimized local response can complete too quickly for a manual observer to reliably sample the transient loading DOM. Delayed-response component tests therefore remain the deterministic evidence for `aria-busy`, disabled controls, duplicate-click protection, stale-response rejection and retry behavior.

## API Contract

`GET /api/v2/companies?page=2&pageSize=40` and `GET /api/v2/jobs?page=2&pageSize=40` return `items`, one-based `page`, `pageSize`, pre-pagination `total`, and `totalPages`. The page response no longer waits for a stats/ledger rebuild. Aggregate endpoints are `/api/v2/company-catalog-stats` and `/api/v2/job-catalog-stats`; they return freshness and data-generation metadata.

## Deployment Recommendation

This change is suitable for deployment after the documented PostgreSQL migration and frontend bundle checks. It does not alter database contents or pagination totals. The company public-quality strict location gate remains disabled pending verified headquarters/registered-office evidence; that is a separate P1 limitation.
