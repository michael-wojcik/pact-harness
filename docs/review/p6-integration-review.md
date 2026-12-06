# Peer review — P6 DSH plugin integration (PR #33)

> Round 1 · branch p6-dsh-integration · head 0fc3a22 · base origin/main @ 9948504 · reviewers: review-arch-p6, review-test-p6, review-impl-p6, cold-reviewer (anonymous agent-1).
> Status: **NOT MERGE-READY** — remediation round open; verify-only re-review owed after the remediation commit.

## Round evidence (re-derived, not from HANDOFF prose)
- Node: 243/243 (env -u CLAUDE_CONFIG_DIR). Python: 801 passed. Conformance: 48 checks / 24 frames / 34-34 registrations / 0 failures. Doctor: 0 errors, claim matrix 30 rows (23 claimed / 7 declared-unsupported), bundles row.
- Class-B host lane re-run independently by review-test-p6: g16 8/8, c9 10/10, 15/15, 0 NOT RUN; both honesty seams non-zero.
- Cold lane ran the same suites; its only failures were environment-caused (AF_UNIX path too long under the long review TMPDIR), reproduced identically at the merge-base.

## Synthesized findings

### Blocking
| # | Finding | Found by | Disposition |
|---|---|---|---|
| B1 | claim-matrix declaredBy citations stale by +5 (23/30); one cites the wrong capability; evaluator only checks path + positive line | impl, arch, test, cold | FIXING (impl remediation task-52: re-baseline to dsh.py:67-89 + evaluator assertion + mutation) |
| B2 | G-16 class-B lane non-discriminating: feature-off mutation leaves g16 8/8 green; the defer is not witnessed at the sink | test, cold (F6) | FIXING (docs/claims corrected by arch task-53; class-A sink test through wire() by impl task-52) |
| B3 | APPROVAL_REJECTED stated in docs/tests/claim-matrix witness while host 0.2.2-rc.5 and the lane show allow/allow executes with zero asks | test (B2), cold (F1), arch (S-series) | FIXED in task-53 (dsh.md, lane record, design); impl to align the c9 test header/name and the claim-matrix witness wording |

### Suggestions (all tracked; none merge-blocking)
| Finding | Found by | Disposition |
|---|---|---|
| stale honestLimit line citations | impl (S1), cold (F2) | FIXING (impl re-baselines after arch's dsh.md +9 shift) |
| CP6_RESERVED cannot be flipped (evaluator rejects CP6 rows) | cold (F3), impl (S2) | FIXING (impl) |
| unproven status unusable (declared-but-class-C fails claimed==declared) | cold (F4) | FIXING (impl) |
| playbook plan-review note unconditional/untested; Auto-preset caveat missing | arch (S3/S4), cold (F5) | FIXED in task-53 (conditional note + Auto-preset note + pinned) |
| design not reconciled with CODE corrections (1.5.1, 6.3, 7.1, 7.3, citations) | arch (S5), cold (open q) | FIXED in task-53 |
| C9 RED-before-GREEN control missing from the test report | test (S2) | FIXED in task-54 (M6 row) |
| P6 G-16 witness absent from the SSOT (control.tool.ask) | test (S3) | FIXING (impl) |
| empty agent-scope capture can clobber a populated record | impl (S4) | FIXING (impl) |
| claim-matrix unproven branch never exercised | impl (S5) | FIXING (impl) |
| composition vocabulary duplicated/unbound (SCOPES vs OBSERVED_SCOPES; evidenceProfile) | arch (S2) | FIXING (impl test binding) |

### Nitpicks (post-P6 follow-ups unless already cheap)
| Finding | Found by | Disposition |
|---|---|---|
| legacy activation records render as declared/not-mounted; needs a known/legacy marker | cold (N2) | POST-P6 follow-up (doctor JSON shape) |
| unknown live_scope silently takes the agent branch | cold (N3) | FIXING (impl guard) |
| missing trailing newlines in three new files | cold (N1) | FIXING (impl) |
| bundles text nesting may omit the line when no hook modules | impl (N1) | POST-P6 follow-up |
| c9 test name/header reads as a host guarantee | test (N3), impl (N5) | FIXING (impl wording) |
| runnable-witness rule duplicated (test vs claims.py) | arch (N2) | POST-P6 follow-up |
| claims.py accepts any tools/ prefix as lane leg | arch (N3) | POST-P6 follow-up |

## Cold lane
The cold reviewer (anonymous subagent agent-1, base origin/main, head 0fc3a22) returned a valid first-round report. Its blocking finding is B3 above (the PR's own docs/tests state a host behavior the pinned host source disproves); it independently found B1 (F2), the CP6 flip (F3), the unproven-status defect (F4), the unconditional/untested playbook note (F5), and the missing sink test (F6). Its coverage boundary: full diff read; docs/plans, docs/architecture and docs/review barred by the cold prompt; workflow not run; pre-existing AF_UNIX failures named and reproduced at the merge-base. The unabridged return is in the session transcript under agent-1; the findings, severity and evidence are reproduced above.

## Remediation
- task-52 (review-impl-p6): code/matrix/tests — B1 re-baseline + assertion, sink test, honestLimit citations, CP6 flip, unproven semantics, empty-capture guard, unproven-branch test, W-APR-3 citation, c9 wording, .gitignore, vocab binding, unknown-scope guard, newlines.
- task-53 (review-arch-p6): docs/design — B3 corrections, B1-C honest G-16 wording, §1.5.1 convention, §6.3/§7.1/§7.3 reconciliation, compile.py notes + tests. COMPLETE (staged).
- task-54 (review-test-p6): C9 mutation control appended. COMPLETE (staged).

## Round 2 (verify-only at 7f418db)
Warm verify: all round-1 findings resolved (impl 9/9, arch all, test PASS). Cold re-check: F1-F6 and N3 resolved; N2 (legacy activation records) still open; new findings in the evidence-overclaim class (lane/matrix defer framing, c9 sink replica) and the import-hygiene gate RED (unused `re`). Because the re-review raised a class an earlier cycle had closed, cycle 1 is recorded as FAILED.

## Round 3 (704bea4)
Fixes: lint gate, G-16 evidence split (lane header + claim-matrix witnesses: native-ask premise vs defer; executes-half -> lane c9-b4; synthetic branch -> c9 test), c9 sink-replica disclosure, observed.at reverted to 2026-12-02, legacy activation records render null/legacy/'not probed by this record', whitespace, declaration-kind, bundles text/JSON parity, adapter binding; docs V1-V4.
Verify: all three warm lanes PASS (10/10 impl items, all V-items, evidence split complete). Cold round 3: NO blocking findings; both lane legs 15/15 on the real host; capture repair confirmed **in the headless lane** (scope agent, 33 names incl. exit_plan_mode); a desktop activation re-stamp remains unproven (U2 in the lane record) and is not claimed here; conformance 0; lint PASS; only environment-induced test failures (AF_UNIX under the long review TMPDIR, reproduced at the merge base).

## Remaining minor items (non-blocking, pending user decision)
| Item | Severity | Source | Proposal |
|---|---|---|---|
| CI workflow header still says the lane proves the G-16 defer rule | suggestion | cold r3 S1 | one-comment fix |
| doctor global-scope branch collapses per-row drift and asserts the cause | suggestion | cold r3 S2 | name the rows inside the structural warning |
| defer comment misstates the sink control flow | nitpick | cold r3 N1 | comment fix |
| lane tool_bash check is near-tautological | nitpick | cold r3 N2 | drop the or-bash clause |
| c9 fixture deny shape differs from the host PreToolDecision | nitpick | cold r3 N3 | align the fixture |
| a test reimplements the production predicate | nitpick | cold r3 N4 | call the production function |
| design example values (2026-12-05, dsh.py:65) stale | suggestion | arch r3 | three value edits |
| lane record :85 quotes the pre-split run detail | nitpick | test r3 | re-stamp/annotate the line |

## Protocol state
Two remediation cycles have each been followed by a verify re-review that raised a finding in the same evidence-overclaim class. The review protocol's failed-cycle rule therefore triggers an imPACT blocker escalation rather than a third cycle. The user was asked to choose between (a) a scoped fix round by explicit authorization, (b) imPACT escalation, and (c) merging with follow-ups; no answer was received before the review paused.

## Merge readiness
**Not merge-ready.** No correctness blocker was found by any lane at 704bea4; the remaining items are comments, wording, and doctor-detail. Merge requires explicit user authorization, and the cycle-resolution choice above must be recorded first.
