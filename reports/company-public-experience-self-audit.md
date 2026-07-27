# Company Public Experience Self-Audit

Date: 2026-07-27  
Scope: local PostgreSQL golden clone only; ordinary, VIP, and superadmin public views; desktop and 390x844 mobile.

## Role and data scope

- Ordinary, VIP, and superadmin public company catalog responses all use `public` scope and return 9,621 entities in transition mode.
- Governance-only canonical identities remain available only at `/jobs-next/admin/company-governance` (9,771 entities).
- Public company list/detail components do not intentionally branch on role. The current detail defects therefore affect all three roles equally.

## Findings before checkpoint 1 changes

| Surface | Finding | Severity | Required correction |
| --- | --- | --- | --- |
| Company list | Missing industry/nature/location values are rendered as repeated `未公开` placeholders. | P1 | Hide absent values; retain only meaningful facts. |
| Company list/search/status filters | `locations` is derived from job work locations but appears without a recruitment-region label. | P0 | Rename the public contract to `recruitment_regions`; never present it as company location. |
| Company list/search | Company industry/nature falls back to job-level aggregates and internal `entity_type`. | P0 | Use only company-level industry and ownership facts. |
| Company detail | Base styles for `.company-page`, `.back`, `.company-head`, `.company-facts`, `.reputation`, and `.jobs-head` are absent. | P0 | Rebuild the page with existing design tokens and complete responsive styles. |
| Company detail | `COMPANY PROFILE` and `OPEN POSITIONS` mix English with Chinese product copy. | P1 | Use concise Chinese headings. |
| Company detail | Internal policy copy about showing records and missing fields is public. | P0 | Remove it entirely. |
| Company detail | Aggregated job locations are displayed as if they were a company fact. | P0 | Separate verified `company_location` from `recruitment_regions` and job `location`. |
| Company detail jobs | Shared `JobList` desktop table repeats company/industry/nature columns inside a company page. | P0 | Use a dedicated compact company-job card. |
| Company detail jobs | Shared table exposes an `更新状态` select and multiple internal-style uncertainty badges. | P0 | Remove controls; show at most one user-readable uncertainty summary. |
| Company detail jobs | Missing salary/education/industry values render as em dashes. | P1 | Omit absent fields. |
| Company detail mobile | The desktop table switches to generic job cards, but those still repeat company and show multiple placeholders/statuses. | P0 | Use the same dedicated company-job card at every viewport. |
| Zero-job detail | Empty copy describes retained database/history records. | P0 | Replace with a user-facing follow notification message. |
| Watch list | Missing industry text is rendered and job locations are unlabeled. | P1 | Hide missing facts and label aggregated locations as recruitment regions. |
| Job catalog/detail | Existing page shell and responsive cards are styled; no role-dependent company governance data observed. | Checked | Preserve behavior; do not refactor unrelated job workflows. |
| Navigation/return | Detail return link works but inherits browser-like appearance because its scoped style is missing. | P0 | Style as an explicit back control while retaining router history semantics. |

## Data semantics

- Verified company/headquarters locations in the current golden snapshot: 0.
- Verified company recruitment sources: 16 companies.
- Current `company.locations` values come from Hybrid job rows. They are recruitment regions, not headquarters or registered-office facts.
- No company location may be synthesized from these job rows.

## Checkpoint boundaries

- Checkpoint 1 fixes list/detail/watch presentation, public detail structure, responsive behavior, and the public API field separation.
- Checkpoint 2 recalculates and enables the stricter public gate using company location or explicitly labelled recruitment-region evidence; transition total remains 9,621 until that gate is reviewed.

## Checkpoint 1 result

- Public company list, search, detail, watch list, and the company jobs section now use the same public representation for ordinary, VIP, and superadmin sessions.
- Public list and detail APIs expose `company_location`, `location_type`, `recruitment_regions`, and `job_locations` separately. Only verified `HEADQUARTERS` or `REGISTERED_OFFICE` evidence can populate `company_location`.
- Job-derived locations are labelled `招聘地区`; they are never labelled as company headquarters or registered office.
- Company industry and ownership no longer fall back to job facts or internal entity types.
- The public detail page no longer uses the shared administrative job table. It has a dedicated responsive job card, no status select, no repeated company column, no missing-value dash, and at most one user-readable pending summary per job.
- Zero-job detail copy is now `当前暂无在招岗位。关注后，新岗位发布时将及时提醒你。`
- The ordinary company catalog continues to show zero-job employers during transition mode. Strict public gating remains deliberately disabled until checkpoint 2.

## Browser acceptance evidence

Tested against `127.0.0.1:55441/jobradar_p0p1_quality_v2_test` through the live backend at `127.0.0.1:38080` and Vite at `127.0.0.1:5173`.

| Check | Ordinary | VIP | Superadmin public view |
| --- | ---: | ---: | ---: |
| Public catalog total | 9,621 | 9,621 | 9,621 |
| First five company identities match | Yes | Yes | Yes |
| Technical names on inspected public page | 0 | 0 | 0 |
| Public detail admin controls | 0 | 0 | 0 |
| Public detail tables/selects | 0 / 0 | 0 / 0 | 0 / 0 |
| Active detail job cards | 2 | 2 | 2 |
| Pending summaries per inspected card | 1 | 1 | 1 |
| 390x844 horizontal overflow | No | No | No |

Additional live checks:

- Search for `360集团`: 1 result.
- Current-active filter: 3,100 companies.
- No-active-job filter: 6,521 companies; all inspected cards show zero active jobs.
- Follow and unfollow both succeeded for an ordinary user; the original unfollowed state was restored.
- Zero-job company `360集团` showed the public empty state and remained followable.
- Superadmin governance remained isolated at `/jobs-next/admin/company-governance`, with canonical total 9,771, transition public total 9,621, invalid placeholders 138, and identity conflicts 12.
- Desktop width 1440 and mobile viewport 390x844 were checked for the list and active/zero-job details. Mobile cards remained one column, buttons retained 44px height, and no horizontal overflow was found.

## Automated verification

- `python3 -m compileall -q app tests`: PASS (with a temporary pycache directory).
- `python3 tests/test_accept.py`: PASS, full local backend acceptance.
- `python3 tests/test_company_public_quality.py`: PASS.
- `tests/test_postgresql_snapshot_api.py`: PASS against an isolated PostgreSQL clone; Hybrid jobs 16,656, canonical companies 9,771, transition public companies 9,621.
- `pnpm typecheck`: PASS.
- `pnpm test`: PASS, 14 files and 72 tests.
- `pnpm build`: PASS; production assets generated under `app/static/next/`.

## Remaining checkpoint 2 work

- Current verified headquarters/registered-office facts remain 0, so strict location-backed public quality cannot yet be enabled honestly.
- The current 9,621 total is a transition scope that excludes invalid placeholders and identity conflicts but does not satisfy the final location requirement.
- Checkpoint 2 must define and backfill auditable recruitment-region evidence, recalculate `identity_ready_total`, `company_location_ready_total`, `recruitment_region_ready_total`, `public_ready_total`, and `location_pending_total`, then present the result for user approval before enabling the strict gate.
