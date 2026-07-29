# Phase 1 release cut closeout

Generated: 2026-07-30 (Asia/Shanghai)

Decision: `CONDITIONAL_GO_FOR_PHASE1_RELEASE_CUT`

This closeout changes prioritization, not historical evidence. The earlier
`CODE_VALIDATED_WITH_EXTERNAL_P0_BLOCKERS` status remains an accurate record of
the stricter monitoring-readiness definition used when it was generated. For
the Phase 1 product release, monitoring follow-ups do not block the cut unless
they prove a material error or a large current-public-job omission. No such
proof exists in the current evidence.

No production deployment, provisioning, `jobradar_local` write, account
password change, or provider mutation was performed for this closeout.

## Commit and branch inputs

- Final Data/integrated backend checkpoint:
  `a0a8ae16a2487111d08bf1ab390d5e8bae2ec9ba`
  (`fix(phase1): harden fresh monitoring checkpoint`). This is the final
  integrated Data checkpoint and contains migration `0021`, the corrected
  Fresh/xiaolin evidence, monitoring integrity, and the current closeout data
  baseline. The initial Fresh P0 checkpoint was
  `dbe1f700aa96763b19d05dcb7f41415ac0d99dd5`; it is superseded by `a0a8ae1`.
- VIP Backend commit:
  `89affceec74eeb48daa3d643caf07d046239a8d1`
  (`feat: gate verified foreign enterprise job content`). Its API contract
  preparation commit is
  `af5d2b15eb40fbd16b75543b0c040a25fe8f4670`. Both are already ancestors of
  the Data/integrated checkpoint.
- VIP Frontend branch: `codex/vip-frontend-access`, head
  `d02179a260381eeed728818a6a03a3349ec1b7ec`.
- VIP Frontend merge range: base
  `89f1b3451786304505ed6535af75d303b695eb65` exclusive, head `d02179a`
  inclusive. The range is exactly:
  1. `90232628921c613396cde41ec4e8c178d60db184` - VIP access UI and API states.
  2. `0a91bf787d693163b4e67479201685ccc1149a5b` - VIP state tests, browser QA,
     and generated production bundle.
  3. `d02179a260381eeed728818a6a03a3349ec1b7ec` - explicit session bootstrap
     failure page and tests.
- Closeout content baseline before the documentation-only checkpoint:
  `a0a8ae16a2487111d08bf1ab390d5e8bae2ec9ba`. The checkpoint commit containing
  this report is the WorkBuddy handoff baseline; use its actual commit ID from
  `git rev-parse HEAD` after handoff.

The VIP Frontend head is not a descendant of `a0a8ae1`; WorkBuddy must merge or
rebase the stated three-commit range onto the closeout checkpoint. Do not merge
the whole historical frontend branch by an inferred date range.

## Migration identity and checksum

Checksums below distinguish the migration runner's SQL checksum from the hash
of the complete Python file.

| Version | Complete filename | Owning commit | Runner SQL SHA-256 | File SHA-256 |
| --- | --- | --- | --- | --- |
| 0020 | `app/db/migrations/postgres/v0020_foreign_enterprise_vip_access.py` | `89affceec74eeb48daa3d643caf07d046239a8d1` | `d25d326cd171ad7b8733af0dcd0dca644fd351cb2a8f1725df759892120f5814` | `3984f5aac898c69e9269702f7c24003bf9e7934b39abdc9f17a336482b194a71` |
| 0021 | `app/db/migrations/postgres/v0021_source_monitoring_integrity.py` | `a0a8ae16a2487111d08bf1ab390d5e8bae2ec9ba` | `200a2b1136198bc5a27667ff51b172b4ce9a32fae934d43b6490779670ad1eaf` | `6d0870d41e0df11f3bed47422645a747f04ac5fd8d006c6b4735ffb8e7bf6570` |

There is no numbering conflict: `0020` and `0021` each occur once in the
migration modules and once, in order, in `MIGRATIONS`. The runner reported all
migrations through `0021` as `APPLIED` with no checksum mismatch and a rerun
applied nothing. The historical absence of `0008` predates these migrations
and does not duplicate or conflict with `0020`/`0021`.

## Fresh data baseline

Evidence database: `jobradar_phase1_release_data_test` on `127.0.0.1:55441`.
This is an isolated test database, not `jobradar_local` or production.

| Measure | Final value |
| --- | ---: |
| jobs | 34,945 |
| job source records | 34,278 |
| active and historical source occurrences | 36,724 |
| canonical jobs | 14,166 |
| canonical source links | 26,462 |
| Hybrid public opportunities | 16,935 |
| active Hybrid public opportunities | 16,815 |
| legacy public opportunities before confirmed dedup | 18,356 |
| confirmed duplicate reduction | 1,421 |
| confirmed canonical overlays | 6,238 |
| legacy passthrough opportunities | 10,697 |
| possible matches, deliberately not force-merged | 2,751 |
| employers | 9,771 |
| public company summaries | 9,621 |

Deadline buckets are: `OPEN=861`, `CLOSING_SOON=145`, `DUE_TODAY=8`,
`ROLLING=16,557`, `UNKNOWN=16,071`, `EXPIRED=1,302`, and
`OFFICIAL_CLOSED=1`. The 315 month/day-only deadlines remain `UNKNOWN`; the
public CTE does not exclude them, so their unconfirmed year changes labels but
does not hide those rows.

Integrity results are all zero: job-source orphans, fusion-source orphans,
monitor run/snapshot/idempotency/stage-event orphans, duplicate non-empty
source-record keys, duplicate active occurrences, duplicate company lead keys,
duplicate snapshot business keys, and row-index-based stable keys.

## Two idempotency results

1. Full Fresh finalize replay reached the same fixed point before and after:
   jobs `34,945`, source records `34,278`, canonical jobs `14,166`, canonical
   links `26,462`, company summaries `9,621`, employers `9,771`, exact OPEN
   `861`. The safe company-tier rerun changed `0` rows.
2. Source-monitor same-key retry changed the initial run
   `smr_3924b43566074cdd8719d46624ba628f` into an audit-only
   `IDEMPOTENT_NOOP` run `smr_de82a853c3c04abfb4d6db41b4d57db4`, with
   `publishedSheets=0` and `duplicateOfRunId` pointing to the initial run. A
   row-reordered run also passed stable identity/diff validation with no
   business delta.

Additional independent evidence: the Tencent company-lead import produced
`new=3,603, changed=0` on round one and `new=0, changed=0` on round two, while
jobs and canonical totals stayed unchanged.

## Tencent damaged Sheet assessment

All eight captures have a valid hash for the captured file but every cell in
the job-bearing TSV is empty. Therefore the file proves capture damage, not an
empty upstream Sheet. None of the eight has a usable, evidenced Sheet-level
LKG pointer in the monitoring ledger. Source-level rows from other valid
Sheets must not be relabeled as these Sheets' LKG.

| Source / Sheet | Physical rows | Usable Sheet LKG | Could contain current public jobs? | Effect if recapture is deferred |
| --- | ---: | --- | --- | --- |
| `td_spring26 / BB08J2 / 2026秋招表` | 7,099 | No evidenced Sheet LKG | Possible, not provable from empty cells | 0 current rows removed; unknown possible additions, at most 7,099 physical rows before parsing/dedup/status gates |
| `td_spring26 / 697ld1 / 2026企业内推` | 232 | No evidenced Sheet LKG | Possible, not provable | 0 current rows removed; unknown possible additions, at most 232 physical rows |
| `td_spring26 / 7ygb35 / 2026猎聘秋招速推` | 9,389 | No evidenced Sheet LKG | Possible, not provable | 0 current rows removed; unknown possible additions, at most 9,389 physical rows |
| `td27_delivery / kh2o4d / 2027校招正式版` | 201 | No evidenced Sheet LKG | Likely job-bearing by name, still unprovable | 0 current rows removed; unknown possible additions, at most 201 physical rows |
| `td27_delivery / 5zaxmq / 2027实习正式版` | 199 | No evidenced Sheet LKG | Likely job-bearing by name, still unprovable | 0 current rows removed; unknown possible additions, at most 199 physical rows |
| `td_niuma_delivery / BB08J2 / 总表` | 1,256 | No evidenced Sheet LKG | Possible, not provable | 0 current rows removed; unknown possible additions, at most 1,256 physical rows |
| `td_niuma_delivery / 8izlxh / 外企（周更）` | 248 | No evidenced Sheet LKG | Possible, not provable | 0 current rows removed; unknown possible additions, at most 248 physical rows |
| `td_niuma_delivery / rg50mb / 往届生（周更）` | 673 | No evidenced Sheet LKG | Possible, not provable | 0 current rows removed; unknown possible additions, at most 673 physical rows |

Total damaged physical rows: `19,297`. This is not a job count and not a
public-job estimate. The exact number of currently publishable jobs is
unknowable from all-empty payloads. Deferral leaves the audited Hybrid baseline
at `16,935` and causes no deletion or inactivation; it leaves a freshness and
possible-addition blind spot. There is no evidence that the blind spot is a
large current-public-job omission, so it is Phase 2 monitoring work under the
release-cut policy.

The same Tencent document also supplied `3,603` company-level leads without a
job-title field. They are valid company evidence and correctly create `0`
atomic jobs.

## Xiaolin historical false quarantine

The accurate unit reconciliation is:

- captured physical rows: `14,327` (`11,490 + 2,837`);
- structured rows: `13,904`;
- active occurrences frozen before write: `10,352`;
- newly active identities written in the run: `11,114`;
- post-write union incorrectly compared as if it were the old LKG: `21,466`;
- stored unique xiaolin source records now: `19,020`, composed of `7,905`
  legacy-preserved, `10,618` initial Fresh, and `497` later Fresh retry records.

The `13,904 / 21,466` drop was therefore a post-write-baseline false positive,
not a partial source capture. No absence or deactivation was published.

Read-only public-CTE audit found `9,846` xiaolin-associated opportunities in
the current Hybrid public total: `3,091` associated with Fresh batches and
`6,755` with the legacy-preserved batch. The corresponding legacy-public count
before confirmed dedup is `10,705` (`3,367` Fresh and `7,338` legacy). This
proves that Fresh xiaolin jobs entered the current Hybrid public catalog.

Conclusion: xiaolin is a governance-state residue only. Clearing the stale
`source_status.state=quarantine` remains necessary monitoring hygiene, but it
does not block this product release and must not be described as completed.

## Release blockers versus next phase

Current Phase 1 product-release blockers:

- Merge or rebase the exact VIP Frontend three-commit range onto the closeout
  checkpoint and run the post-merge frontend/backend/browser release gate.
- Stop if that merge or gate reveals a functional, authorization, isolation,
  migration, or material public-data regression. No such regression is known
  at this checkpoint.

Current data P0 blockers: `none demonstrated`.

Next-phase monitoring and data-quality work, not Phase 1 blockers:

- recapture and validate the eight damaged Tencent Sheets;
- clear xiaolin's stale false-quarantine governance status through the fixed
  pre-write-baseline path;
- install LaunchAgent only after a mode-600 keystore exists;
- obtain real signed no-change receipts;
- exercise live provider authorization and dynamic Sheet enumeration;
- perform company network enrichment and verified location evidence work;
- manually/source-aware confirm the 315 missing-year deadlines.

These items are incomplete. They may be promoted back to P0 only if new
evidence proves current public jobs are materially missing/wrong or a safety
control is broken.

## Recommended release state

Recommendation: proceed with the Phase 1 release cut after branch convergence
and the normal post-merge gate. Data and VIP Backend are `GO`; monitoring
follow-ups are accepted, explicit Phase 2 risk. This is not authorization to
deploy production.

## Checkpoint validation

Passed against this checkpoint or its existing VIP Frontend worktree:

- Python compilation (`PYTHONPYCACHEPREFIX` redirected to `/tmp` only),
  `tests/test_accept.py`, Tencent damaged-Sheet regression, pre-write-drop
  baseline regression, source-monitoring schema regression, public opportunity
  view regression, and VIP Backend HTTP authorization regression.
- VIP Frontend `pnpm typecheck`, `pnpm test` (`20` files / `114` tests), and
  `pnpm build` on `codex/vip-frontend-access` at `d02179a`.
- Existing side-channel UI at `http://127.0.0.1:5178` with backend
  `http://127.0.0.1:38081`: VIP browser QA passed free desktop (`1440x900`),
  free mobile (`390x844`), VIP desktop, and admin desktop. All scenarios had
  no horizontal overflow, console/page errors, request failures, or unmatched
  mocked API calls.

The VIP browser test uses API routing/mocks to isolate UI authorization states;
it is not a live-provider capture test. A full post-merge gate is still
required because the frontend range has not yet been converged with the
closeout checkpoint.

## WorkBuddy final convergence input

1. Start from the checkpoint commit that contains this report on
   `codex/product-closeout-20260729`.
2. Confirm its parent content baseline is `a0a8ae1` and VIP Backend `89affce`
   is already an ancestor.
3. Bring in only `89f1b34..d02179a` from `codex/vip-frontend-access` (the three
   commits listed above), resolving against the checkpoint rather than
   replacing newer backend/data files.
4. Confirm migration filenames and runner checksums exactly as recorded above;
   do not renumber, edit historical migration SQL, or rewrite ledger checksums.
5. Preserve Fresh baseline `34,945 / 34,278 / 14,166 / 26,462 / 16,935` for
   jobs / source records / canonical jobs / canonical links / Hybrid public.
6. Treat Tencent `19,297` as damaged physical rows with unknown possible
   additions, not missing-job count; do not publish or absence-reconcile them.
7. Treat xiaolin as stale governance status with `9,846` current Hybrid public
   opportunities, not as an unpublished-source blocker.
8. Run `pnpm typecheck`, `pnpm test`, `pnpm build`, Python compileall,
   `tests/test_accept.py`, focused VIP/migration/source-monitoring tests, and
   desktop/mobile browser checks after convergence.
9. Keep 5178/38081 available for side-channel viewing while doing the cut.
10. Do not deploy production, write `jobradar_local`, run provisioning, install
    LaunchAgent, alter credentials, or claim next-phase items are complete.
