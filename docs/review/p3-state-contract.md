# P3 — state neutrality: review record

Status: review round complete; delta re-verification of the review-fix head runs on the final commit before merge (§8).

Artifact: PR #10, branch `p3-state-contract`, base `origin/main` `e97a16e`. The product head reviewed by the four review lanes was `cc463d0`; the review-fix round (security B1/S1-S6/N1-N5, test-integrity B1/S1-S5/N1-N3, cold S1-S4/N1-N6, architecture B1/B2/S1-S5/N1-N3) is the delta these reviews re-check in §8.

## 1. Independent verification (test-p3, task-104 + task-105)

Receipts at `cc463d0` and the F1 delta `6af567d..cc463d0`: Python 559 passed + 1 skip on 3.12.7 and 3.14.6; Node 152 (with `env -u CLAUDE_CONFIG_DIR`); state lane `--selftest` 4/4, `--state` 15/15, `--migration` 14/14 on a 100-row 105,099,264-byte store; memory lane 23/23. Mutation receipts: auditor selftest 3/3, contract parity, no-product-`sqlite3` AST, every migration refusal, atomicity/rollback, G-35 probes, D2 predicate. F1 (a vacuous live-project-memory check guarding a non-existent repo-root `CLAUDE.md`) was fixed and re-verified: the predicate now takes the digest branch against `.claude/CLAUDE.md` and bites on present-changed / present-disappeared / absent-created / lock-appeared.

## 2. Security review (review-security-p3, task-107)

**B1 (blocking, fixed)** — `migrate-memory --from <file>` replaced a live pinned store with a symlink to the fixture's bytes and recorded no backup of the replaced store. Fixed by refusing `--from` when the pinned path exists and is not the same file as the source (`PINNED_STORE_DIFFERS`); `--from` remains a fixture/ops path.

Suggestions, all fixed: S1 asset links restricted to `agents`/`protocols`/`dsh`/`claude-compat` protocols and the checkout observed with `git status`; S2 `contract_problems` requires the pinned target inside `PACT_HOME` and a non-symlink canonical; S3 containment/lstat checks on the migration target, backups, staging and pinned temp; S4 auditor/contract allowlists bound both ways (a `config` row added, `pact-memory`/`protocols` allowed); S5 the D2 guard consumes the resolved state root and is tested through `pact memory`; S6 the migration leg audits itself. Nitpicks: dry-run probe gated behind `--apply` (read-only plan), inspect URI percent-encoded, `_unique_dir` symlink-safe refusals, backlog witness records size+mtime, the success report states the quiescence precondition.

Nothing found: inspect shim (staging-only, read-only, only the two vendored functions, no product `sqlite3`), rollback abuse, G-35 guards, and the shipped default migration path.

## 3. Test-integrity review (review-test-p3, task-108)

**B1 (blocking, fixed)** — the W3 auditor's allowlists were not bound to the committed contract: it blessed a root `$WORK/project/CLAUDE.md` (the contract allows only `<project>/.claude/CLAUDE.md` + lock and `$WORK/artifacts/**`), omitted the declared `pact-memory` row, and allowed an undeclared `config` subtree. Fixed by removing the stale root clause, adding the `config` row, allowing `pact-memory`/`protocols`, and binding the auditor allowlists to `docs/state-contract.md` in both directions by test.

Suggestions fixed: SWITCH_UNVERIFIED and COPY_SIDECARS_LEFT now have biting witnesses and the refusal list is asserted exactly; D2 guard call sites are covered through the CLI; W6 asserts the actual `migrate-state` move; W7 gains a harvest step (input-level; the save stays with the G-06 lane — recorded in design §11); the doctor contract payload has a test. Nitpicks: live digests compared (not only path sets), the G-38 lock check precedes the absent-both branch, and a subprocess `sys.modules` check backs the AST seam test.

## 4. Cold diff-only review (agent-5)

No blocking findings. S1 (HIGH, fixed): the lane could print OK with checks silently missing — phases were run as `|| true` and only FAIL/NOT RUN lines were counted; fixed with per-phase completeness assertions (totals 8/20/21 at the final head) plus an `--abort-probe` that must fail. S2 write-phase `OSError`s now raise stable codes; S3 inspect URI; S4 read-only plan no longer mutates the pinned directory. Nitpicks fixed: the unused `state_root`, the duplicated DSH-home resolver and a tautological test, the dangling-pinned-symlink doctor gap, live digest comparison, and per-step lane artifact directories.

## 5. Architecture review (review-arch-p3, task-106)

**B1 (blocking, fixed)** — the migration's quiescence refusal tested `-wal`/`-shm` beside the pinned symlink while SQLite writes them beside the resolved canonical, so a re-target `--apply` with a live WAL writer could switch the pin to a copy missing committed rows (reproduced: 6 live rows, migration reported 5). Fixed by checking sidecars on both paths, copying/verifying the resolved canonical, and a live-WAL-writer regression.

**B2 (blocking, fixed)** — after a migration, `migrate-state` moved `PACT_HOME/memory` and dangled the absolute compat link; the documented `migrate-memory` remedy then refused `SOURCE_MISSING` and a vendored save failed. Fixed by atomically re-pointing the compat link after the move, verifying `pact memory status`, and restoring the link + failing `MIGRATE_STATE_LINK_FAILED` when verification does not hold; W6 now asserts the moved store + re-pointed link + resolvable status.

Suggestions: S1 auditor/contract drift (fixed by the test-integrity B1 work); S2 W7 harvest (narrowed — input proven in the state lane, save proven in G-06); S3 the ratified D2 lane-header sentence (added); S4 rollback now verifies store resolution; S5 dry-run read-only (fixed). Nitpicks: contract traceability/evidence coda corrected at close (19 rows, 21 codes, 6 doctor contract errors, `session_init` link mechanism, evidence citations), `plan.md:35` accepted as a faithful superset, and the D-cell payload's extra `target` key adopted.

## 6. Release-gate evidence (fix head)

| Gate | Result |
|------|--------|
| Python suite (3.12.7 CI interpreter) | 594 passed + 1 skip |
| Python suite (3.14.6) | 594 passed + 1 skip |
| Node suite | 152 passed |
| state-contract lane | `--selftest` 8/8, `--state` 20/20, `--migration` 21/21 |
| memory lane (G-38) | 23/23 |
| CI (`cc463d0`, superseded by the fix head) | contract-and-pin pass (35m30s), g06 pass, g11 pass |

## 7. Residuals and NOT RUN

- The live 103 MB production store was not migrated by this review round (the lane proves the procedure on a 100 MB-shaped copy; the operator runs `pact migrate-memory` on the real store).
- Windows symlink support is refused by design (`SYMLINK_UNSUPPORTED`); the stated hardlink limit (design §8.3) is accepted as same-trust-domain.
- G-33 (two-writer mirror window) is unchanged and not claimed closed; G-34 is deferred to P3b.

## 8. Delta re-verification (review-fix head)

Product head `a7cd53b` (the final commit `8a33bef` is docs-only on top of it). Three scoped delta passes, all on the committed product:

- **Security delta (task-114): 5/5 RESOLVED, no block.** D1 write-phase OSError wrapping proven with permission-denied mkdir, staging-as-directory and rollback-restore failures (stable codes, no traceback, nothing written); F3 target gate refuses a production `--to` outside the resolved state root (`TARGET_OUTSIDE_STATE_ROOT`) and allows temp targets; RESTORE_UNVERIFIED fires on a stubbed status failure and not on a healthy rollback; lane selftest 8/8 and migration 21/21 on a clean export; the state-lane header's digest-fail claim proven truthful against crafted snapshots.
- **Test-integrity delta (task-115): 6/6 RESOLVED, no block.** The asset-link locations bind as an exact set (adding `logs` or dropping `dsh` fails the test); the D2 save/search MCP witnesses fail when the `_run` guard is removed; RESTORE_UNVERIFIED bites under mutation; the 21-code exact set matches the contract doc; lane totals 8/20/21 with the abort probe failing; all close-doc counts read true.
- **Architecture delta (task-116): 5/5 RESOLVED, no block.** Rollback post-restore status verification and the `migration-rollback-status` lane check verified; W6/W7 rows, §3.2 and §4.5 match the implementation (move+re-point+status; harvest input only); counts 19 rows / 21 codes / 6 doctor errors / 8-20-21 / 30 min verified in code; the close-doc sweep caught the roadmap §6 capability matrix, which is corrected in `4871609`.

The earlier architecture review's two blockers are resolved with receipts: the live-WAL quiescence refusal on both the pinned path and its resolved canonical, and the atomic `migrate-state` compat-link re-point with a fault-injected link restore.
