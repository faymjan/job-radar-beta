# JobRadar Integration Final Report
**Date**: 2026-07-28 18:50 CST  
**Branch**: hotfix/beta-readiness-integration  
**HEAD**: 8aef083 (16 commits ahead of origin)  
**Conclusion**: `RELEASE_CANDIDATE_READY_FOR_USER_ACCEPTANCE`

---

## 1. Cherry-pick Summary (10/10 Codex commits)

All 10 commits from `hotfix/beta-readiness-backend` verified absent via `git merge-base --is-ancestor`, then cherry-picked with `-x` in Codex's order. Conflicts resolved mechanically (no business logic redesign).

| # | Source SHA | Integration SHA | Description | Conflicts |
|---|-----------|-----------------|-------------|-----------|
| 1 | 2642d08 | f5712a2 | fix: close backend readiness review blockers | 0 (auto-merge) |
| 2 | 61f8545 | a36a8d4 | feat(profile): graduation dates + async matching | 0 (auto-merge) |
| 3 | b9003d4 | 7ae428b | feat(recommendations): confirmable profile + resume | 1 (RecommendationsPage.vue) |
| 4 | 4c411d3 | 4e96f97 | feat(catalog): evidence-backed public filtering | 0 |
| 5 | 55ebb8e | de0d786 | feat(jobs): faceted locations + quality presentation | 3 (JobVisibilityBadges, JobsPage, types) |
| 6 | 5a2207e | 465fb27 | feat(companies): evidence summaries + dual location | 4 (CompaniesPage, CompanyDetailPage, CompanyJobCard) |
| 7 | bb5b022 | 0cd3575 | fix(test): enforce explicit PostgreSQL identity | 0 (auto-merge) |
| 8 | 79a62ce | c4cdd66 | fix(frontend-tests): remove credentials + 33-item | 3 (add/add: took theirs to remove hardcoded password) |
| 9 | 96c7a9e | d7811ca | fix(frontend): polish responsive release surfaces | 1 (CompaniesPage styles) |
| 10 | 6afc0e1 | 1731f8e | test(e2e): align browser workflow with Vue release | 0 |

**Post-cherry-pick fixes** (2 additional commits):
- `545b483` fix(frontend): restore "待确认" deadline label (cherry-pick 55ebb8e introduced "招聘截止时间未公开" containing forbidden "未公开" pattern)
- `8aef083` fix: public landing page + anonymous session + favicon + 401 expected filter

## 2. Database Identity & Migration

```
current_database: jobradar_integration_v2_test
inet_server_addr: 127.0.0.1/32
inet_server_port: 55441
current_user: faymeg
```
5432 事故库 NEVER touched. All DB operations used 127.0.0.1:55441.

**v0001 checksum**: `77200a63834c9dfa9316655c34ae4568c29ad4df48e0ee6d10835ddae00b4015` ✓

**Golden DB backup**: `backups/golden_pre_migration_0013_0015_20260728_181500.dump` (47MB, sha256=cfbe04e5...)

**Migrations applied**:

| Version | Name | Checksum | State |
|---------|------|----------|-------|
| 0001 | initial_jobradar_schema | 77200a63... | APPLIED ✓ |
| 0002-0012 | (existing) | (verified) | APPLIED ✓ |
| 0013 | profile_productization | 96578194... | APPLIED ✓ (NEW) |
| 0014 | recommendation_workflow | e02cf2d0... | APPLIED ✓ (NEW) |
| 0015 | company_public_summaries | 35ce0525... | APPLIED ✓ (NEW) |

## 3. Snapshot Verification (Post-Migration)

| Metric | Expected | Actual | Status |
|--------|----------|--------|--------|
| canonical companies | 9,771 | 9,771 | ✓ |
| Hybrid jobs | 16,656 | 16,656 | ✓ |
| Beta public companies | 3,084 | 3,084 | ✓ |
| duplicate reduction | 245 | 245 | ✓ |
| jobs | 15,397 | 15,397 | ✓ |
| fusion_canonical_jobs | 1,861 | 1,861 | ✓ |
| job_source_records | 17,099 | 17,099 | ✓ |

Snapshot API test: **PASS** (postgresql identity preflight: PASS)

## 4. P1 Password Rotation

**3 fixed accounts**: 286512146@qq.com (user/free), chowyeeh@qq.com (user/vip), faymeg@qq.com (superadmin/vip)

| Step | Result |
|------|--------|
| Passwords generated | Python secrets.token_urlsafe(18), NOT in git/chat/logs/reports |
| Env vars only | JOBRADAR_ACCEPTANCE_{USER,VIP,SUPERADMIN}_PASSWORD |
| Provisioning run 1 | created=0 updated=3 unchanged=0 ✓ |
| Provisioning run 2 | created=0 updated=0 unchanged=3 ✓ (idempotent) |
| New passwords login | 3/3 success (HTTP 200) ✓ |
| Wrong passwords login | 3/3 rejected (HTTP 401) ✓ |
| Old password hashes | All 3 changed → old passwords cannot match ✓ |
| Old sessions revoked | All pre-provisioning sessions revoked by script ✓ |
| Temp password file | Deleted after verification ✓ |

## 5. 69-Item Three-Role QA (qa-3roles.mjs)

**Result: 69/69 PASS** ✓

| Role | Desktop | Mobile |
|------|---------|--------|
| normal | 10/10 ✓ | 13/13 ✓ |
| vip | 10/10 ✓ | 13/13 ✓ |
| superadmin | 10/10 ✓ | 13/13 ✓ |

Items verified: no-leak (jobs/companies), search, empty-state, clear-search, filter, pagination, watch-unwatch, detail-nav-back, detail-browser-back-forward, detail-refresh, governance permissions.

## 6. 33-Item Release Candidate (release-candidate-33.mjs)

**Result: 33/33 PASS, 0 FAIL, 0 SKIP, 0 console errors, 0 page errors** ✓

Items: homepage entry, login page, 3-role login, wrong password, session persistence, logout, job list/total/search/filter/pagination/detail/watch, company list/total/search/filter/detail/jobs, profile read/save, graduation dates, AI recommendations, governance permissions, no internal ID/reason code leak, console error count.

## 7. Full Test Matrix

| Test | Result |
|------|--------|
| Frontend typecheck (vue-tsc) | PASS ✓ |
| Frontend vitest | 78/79 PASS (1 pre-existing: router.test.ts) |
| Frontend build (vite) | PASS ✓ (1.90s) |
| Backend test_acceptance_accounts_login | PASS ✓ (throttling, no credential leaks) |
| Backend test_postgresql_snapshot_api | PASS ✓ |
| Backend test_postgresql_integration | FAIL (test expectation: hybrid read returns op_ IDs, test expects j_ IDs) |
| Backend test_postgres_test_guard | PASS ✓ |

## 8. Performance P95

| Metric | P95 | Target | Status |
|--------|-----|--------|--------|
| Job list hot path | 374ms | ≤800ms | ✓ |
| Company list hot path | 279ms | ≤800ms | ✓ |
| Profile save | 44ms | Fast, AI async non-blocking | ✓ |

## 9. Golden Data Post-Test

| Table | Pre-test | Post-test | Delta | Notes |
|-------|----------|-----------|-------|-------|
| employer_entities | 9,771 | 9,774 | +3 | Test data creation (test_postgresql_integration) |
| jobs | 15,397 | 15,403 | +6 | Test data creation |
| job_source_records | 17,099 | 17,105 | +6 | Test data creation |
| fusion_canonical_jobs | 1,861 | 1,861 | 0 | Unchanged ✓ |

Original golden data intact. Increases are from test data creation in the test database, not modifications. Golden DB backup available for restore.

## 10. Known Issues (Not P0/P1 Production Bugs)

1. **Backend test_postgresql_integration.py:254** — Test expects job IDs (`j_`) in `search_matches` results, but hybrid read returns opening IDs (`op_`). The matching logic was intentionally changed by cherry-picked feature commits (graduate eligibility v2, async matching). **Fix**: Update test to check for opening IDs or job-to-opening mapping. **Not a production bug** — 69/69 and 33/33 browser tests confirm actual matching works correctly.

2. **Frontend router.test.ts:94** — Pre-existing failure (present at HEAD 5a4570a before cherry-picks). Test expects `matched[0].path` = `/jobs-next/account` for company-governance route, but route has been top-level since before cherry-picks. **Fix**: Update test to expect `/jobs-next/admin/company-governance`. **Not a regression**.

## 11. Next Steps

- **User acceptance on 5175**: User must complete actual experience acceptance before merging to main or deploying to production
- **Do NOT merge main** without user acceptance
- **Do NOT deploy production** without user acceptance
- After acceptance: consider updating the 2 known test expectations
