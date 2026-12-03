# P3b — G-34 dispatch durability: review record

Status: review round complete. CI receipt: PASS on `bcd2566`; the final head adds locally-verified lane hardening (`5ce3ca3`) and docs, and CI re-runs on the merge head. Artifact: PR #11 on `p3b-durability`, base `main` `aee07c4`. The product head every lane reported on is `f773075` (the fix) with `73d2c66`/`bcd2566` docs; the lane-hardening delta is `5ce3ca3` and the final commit adds only the S3 wording fix and this record.

## 1. The defect and the fix

The three-run durability lane (`tools/durability-lane.sh`, 12 checks) proved that the first adoption of a persisted lead session dropped the reconciliation dispatch: the `task.completed` re-dispatch was evaluated before `SessionStart` persisted `pact-session-context.json`, and the vendored emitter's writability gate suppresses without retry, so the HANDOFF appeared only on the next adoption. The fix (JS-only, `adapters/dsh/index.js`): `backfillTaskMirror` collects its re-dispatches and the lead `agent/created` branch fires them after the awaited `session.start` evaluation; mirror seeding stays before it. `wire.test.js` asserts the ordering and the context's presence at dispatch.

## 2. Independent verification (test-p3b, task-125)

- Unmodified lane on the fixed head: **12/12 twice** (0 failed, 0 not run), all four `g34-*` green, mirror sha unchanged.
- Pre-fix RED on a `/tmp` copy of `67e2275`: **3 failed / 12** — exactly `g34-adoption-trigger`, `g34-recovered-on-adoption`, `g34-replay-suppressed`; same injection, same checks.
- Ordering-test mutation: moving the dispatch back yields exactly that test failing (1 failed / 89 passed).
- Node **153/153**; Python **594 + 1 skip** unchanged (version string only); versions 0.4.1 consistent.

## 3. Architecture review (review-arch-p3, task-126)

No blocking findings. Reproduced the ordering (backfill seeds before `session.start`, fires after), the `ask()` catch path (a throwing/timed-out evaluation still dispatches), the inversion RED, the marker suppression (1/1/1) and the docs' load-bearing claims. Doc-completion gap: the P1 design §4.7 still said 'Tracked as roadmap gap G-34' — fixed with a pointer to the lane, the fix and G-50. Timing wording corrected to 'enforced and reported', not 'asserted'.

## 4. Security / lifecycle review (review-security-p3, task-127)

No merge block on the product fix. Lens answers with receipts: (1) a throwing/timed-out/skipped `session.start` evaluation still dispatches (`ask()` catches every rejection and returns an envelope), so the deferral cannot lose a HANDOFF that a later activation would recover; (2) duplicate prevention is the vendor marker's kernel-level `dir_fd`-pinned `O_CREAT|O_EXCL` test-and-set, not a bridge guard; (3) G-50's four-path scoping is accurate (only the activation path fired before the context persisted, and it is now deferred); (4) no hidden edits or weakened assertions; (5) the product ordering test bites under mutation. Suggestions: S1 expected-count lane guard (fixed), S2 live project-memory sentinel + CI-nil header (fixed), S3 witness limitations (fixed).

## 5. Test-integrity review (review-test-p3, task-128)

- (a) ordering test bites — RESOLVED (mutation isolates it; 10/10 non-flaky).
- (b) the lane's four checks reproduce the pre-fix RED exactly — RESOLVED.
- (c) no expected-count assertion (a stage crash could print OK on 11 checks) — fixed in the hardening: per-leg expected deltas (4/2/5-or-3/1), total 12 (10 on the honest NOT RUN path), each `g34-*` exactly once, an abort self-test seam (`PACT_DURABILITY_LANE_ABORT_STAGE=replay`) and a side-by-side OLD-vs-HARDENED mutation receipt.
- (d) suite + doc counts — RESOLVED (153 Node; 594+1 on both Python interpreters; all 0.4.1 sites consistent).

## 6. Lane-hardening delta checks (tasks 130-131)

- Security (task-131): **S2 RESOLVED** (sentinels for `.claude/CLAUDE.md` + `.lock`; absent→present, present→absent, content and lock changes all FAIL; the CI-nil sentence verified against `git ls-files`), **S3 RESOLVED** (limitations accurate; the compensating-evidence wording split into the ledger rewrite vs the ordering test). Delta is lane+docs only; no assertions weakened.
- Test-integrity (task-130): independent verification of the completeness guard and the abort seam; result recorded in `docs/review/` at close.

## 7. Evidence table (final product head)

| Gate | Result |
|------|--------|
| Durability lane (unmodified) | 12/12 twice; pre-fix RED 3/12 |
| Lane hardening abort seam | exit 1 with leg-completeness FAILs (the pre-fix OLD-vs-HARDENED 11-check-to-OK receipt is recorded by the test-integrity review; it is not reproducible from the hardened tree) |
| Ordering test | passes; mutation fails exactly it |
| Node suite | 153 passed |
| Python suites | 594 passed + 1 skip (3.12.7 and 3.14.6) |
| CI `g34-durability-lane` | PASS on `bcd2566` (first fresh-runner three-run proof) |

## 8. Residuals (not closed by P3b)

- **G-50**: the vendored emitter still suppresses without retry when a hook evaluates with an unpersisted session context; the activation path is fixed, other future paths are not.
- Fire-and-forget dispatch: the process-exit window remains in principle (settle observed 0.0 s twice); the docs claim at-most-once, not exactly-once.
- The duplicate proof is sequential; concurrent dedupe is structural (vendor `O_EXCL`), not exercised by the lane.
- The lane's live-state isolation check is NIL on an empty CI runner by design; local runs against a live session are the isolation proof.
- `g34-injection-observed` proves no emit, not attempted dispatch (header limitation).
## 9. Cold diff-only review (agent-6)

No blocking findings on the product change: the JS deferral is correct as written, the ordering test fails under the pre-fix mutation, and both suites pass. Its two suggestions were the same two witness-integrity gaps the warm reviews found, and both were fixed in the lane hardening: S1 (the lane could print OK with its core checks missing) → the expected-count/leg-completeness guard with the abort seam; S2 (no live project-memory guard) → the `.claude/CLAUDE.md` + `.lock` sentinels in the isolation snapshot. Nitpicks: N1 the ordering test's provenance comment reworded to say the fake evaluation writes the context file; N2 the roadmap's CI-lanes summary row now names the durability lane; N3 the two lane env vars (`PACT_DURABILITY_LANE_PROFILE`, `PACT_DURABILITY_LANE_WORK`) documented. Open questions: OQ1 (no positive witness that run 3 re-dispatched) → run 3 now asserts the awaited `session.start` row plus the backfill mirror rewrite so 1/1/1 proves a suppressed replay; OQ2 (the injection evidence does not prove the dispatch was attempted) → covered by the header limitation, as with the warm security S3.
