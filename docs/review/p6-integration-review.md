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

## Round 4 (scoped re-verify at b2c081d) - imPACT resolution
Warm lanes: all three PASS. Impl: all audit section-8 items resolved with mutation-backed evidence (ui.notify sink test RED when the notify branch is removed; c9 deny-shape RED on old shape; U4 two-leg .zstd retention). Arch: all design/record items resolved, O15 string verified against the shipped evaluator on the real catalog. Test: 10/10 matrix witness rewrites spot-checked against the named tests, ui.notify RED control, a full lane run retained 4 *.zstd session logs, lane 15/15.
Cold round 4: NO blocking findings. S1 - nativeAsk should require policy exempt and gate None, else a future gated native-ask row could silently drop a gate's approval (evaluator accepts a gated row today). S2 - an empty agent-scope capture can be recorded when the record is empty and is then pinned by the new precedence; the claim asserts zero tools and the doctor reports all live rows as drift. N1 - the c9 A1d synthetic rejection branch is disclosed but still counted as a C9 case. N2 - the doctor text 'declared, not mounted' invents a declaration the record never stored (it stores only the probe boolean). N3 - unsupported.md says the direction check runs 'in both directions' while the test only iterates capability rows. O1 pre-existing AF_UNIX failures under the long TMPDIR; O2 the new CI workflow has never run on a GitHub runner; O3 with an agent-scope live record and the committed sdk-bindings catalog the doctor emits 24 drift warnings (intent unsettled); O4 the G-16 defer has no production trigger today (future-proofing, declared).
Merge-block: none. A merge would only be blocked by the CI lane failing on its first real GitHub-runner execution, or by maintainers deciding S2 is required.

## imPACT resolution
Blocker task-64 resolved: the systematic claim-to-witness audit found 4 unbound claims, 17 overstated statements and 13 false witness entries; one fix round bound them; the scoped re-verify closed all warm items and the cold lane found no blocking issue. imPACT cycle count reset to 0.

## Remaining items (post-P6 candidates, pending user decision; none blocking)
| Item | Severity | Proposal |
|---|---|---|
| nativeAsk accepts a gated row (S1) | suggestion | require policy exempt + gate None in the evaluator and the JS binding test |
| empty agent-scope capture can be recorded and pinned (S2) | suggestion | treat an empty capture as null / do not write when the record is also empty |
| c9 A1d asserts an unreachable host branch (N1) | nitpick | delete A1d (the lane covers the real allow/allow) or assert the real downstream allow |
| doctor 'declared, not mounted' invents a declaration (N2) | nitpick | say 'not mounted (probed)' |
| unsupported.md direction breadth vs test (N3) | nitpick | extend the test to event-coverage rows or narrow the doc |
| CI workflow never run on a GitHub runner (O2) | unproven | first real run |
| cross-composition doctor comparison (O3) | open question | decide whether the 24 drift warnings are expected |
| G-16 defer has no production trigger today (O4) | unproven | future-proofing; declared in lane header/matrix |

## Merge readiness
**Ready from the review lanes at b2c081d.** No correctness blocker in any round; the remaining items are hardening, wording and unproven class-C/CI surfaces. Merge requires explicit user authorization.

## Round 5 (0863e4e) - minor-fix verification
Warm lanes: impl 5/5 closed with mutation-backed evidence (gated-row probe, always-write capture mutation, synthetic-restore A1d mutation); test PASS with RED controls on the real catalog (gated exit_plan_mode row -> 2 failed) and the reverted capture guard -> 2 failed; the doctor's two bundle branches confirmed by CLI.
Cold round 5: NO blocking findings. S1 - the doctor can crash with a raw UnicodeDecodeError on a corrupted claim-matrix JSON: claims.py catches OSError/JSONDecodeError but not decode errors, and _check_declared_by catches only OSError. S2 - the control.tool.ask matrix witness cites the c9 cases without the synthetic-waterfall qualifier the veto row carries. N1 - the native_ask test header claims the real pipeline order while the fixture calls the three functions directly. N2 - two honestLimit pointers drifted by about three lines. N3 - unsupported.md says an unrecognised availability phrase is a test failure, but product-scope rows are not checked. N4 - the lane harness's plan-mode-service-missing record is unreachable because the service is injected. O2 - the probe record still names the throwaway repo (already deleted) and records that the live activation file was rewritten. O3 pre-existing AF_UNIX failures; O4 the 23 declaredBy line pins are a recurring re-baseline cost (intended B1 behavior); O5 witness parentheticals are review-audited, not machine-bound.
Merge-block: none. External only: the CI lane on a real runner (the p6-host-lane check already passed on an earlier head and re-runs on each push).

## Remaining post-P6 candidates (none blocking, pending user)
| Item | Severity | Proposal |
|---|---|---|
| doctor crashes on a corrupted matrix (S1) | suggestion | catch UnicodeDecodeError -> ClaimMatrixError/row failure |
| ask witness lacks synthetic qualifier (S2) | suggestion | add the qualifier like the veto row |
| native_ask header pipeline-order claim (N1) | nitpick | reword or add the sink case |
| two honestLimit pointers drifted (N2) | nitpick | re-baseline |
| availability breadth vs product-scope rows (N3) | nitpick | extend the test or narrow the sentence |
| lane harness dead service-missing path (N4) | nitpick | remove or exercise |
| probe record names a deleted repo / rewritten activation file (O2) | record note | annotate as historical |
| declaredBy line-pin maintenance cost (O4) | accepted | intended B1 behavior |
| witness parentheticals review-audited only (O5) | accepted | evaluator checks existence only |

## Merge readiness
**Ready at 0863e4e.** All warm lanes PASS; cold round 5 no blocking; CI checks green on the prior head (p6-host-lane included). Merge awaits explicit user authorization; the merge prompt has timed out twice.

## Open-question rulings (merge-readiness)
Each review open question is closed here with the ruling and its evidence. None is deferred.

| # | Question | Ruling | Evidence |
|---|---|---|---|
| R1 | Pre-existing AF_UNIX worker failures under the long review TMPDIR (rounds 3-5) | Environment-induced, not attributable to the diff. Closed. | Reproduced identically at merge base 9948504 with the same TMPDIR/interpreter; all suites pass with CLAUDE_CONFIG_DIR unset and a short TMPDIR. |
| R2 | The new CI lane had never run on a GitHub runner (round 4 O2) | Resolved: it ran and passed. Closed. | The p6-host-lane required check shows SUCCESS on GitHub for the pushed heads (b2c081d and later); it re-runs on every push. |
| R3 | Cross-composition doctor comparison (agent-scope live record vs sdk-bindings catalog -> 24 drift warnings) (round 4 O3) | Intended behavior. The catalog observed block declares the sdk-bindings composition; a live record from a different composition legitimately shows per-row drift, and the structural-warning collapse exists only for the global-capture case by design. A structural cross-composition warning is a post-P6 improvement. Closed. | catalog.py:338-347; docs/architecture/p6-design.md §2.6; the committed catalog observed block. |
| R4 | The G-16 defer has no production trigger today (round 4 O4) | Declared future-proofing, not a defect: no vendored hook emits an ask for ExitPlanMode, and the lane header, the claim matrix and the design all say so. The rule is witnessed class-A at the sink (wire.test.js) and the defer branch is exercised by that sink test. Closed. | tools/p6-host-lane.sh header; claim-matrix control.tool.ask; adapters/dsh/test/wire.test.js sink case. |
| R5 | Linux/npm composition of the lane (round 5 O1) | Resolved by the GitHub runner run under R2. Closed. | p6-host-lane required check SUCCESS. |
| R6 | The probe record names a deleted throwaway repo and a rewritten live activation file (round 5 O2) | Fixed: the record is annotated as historical/resolved. Closed. | docs/preparation/p6-probes.md annotation (this round). |
| R7 | AF_UNIX failures (round 5 O3) | See R1. Closed. | Same evidence. |
| R8 | 23 declaredBy line pins are a recurring re-baseline cost (round 5 O4) | Intended fail-closed behavior: traceability beats convenience, and the evaluator now asserts the cited line names the capability, so drift fails loudly. Closed. | claims.py declaredBy content check; test_claim_matrix mutation control. |
| R9 | Witness parentheticals are review-audited only (round 5 O5) | Accepted with a binding record: the evaluator binds existence and the declaredBy line content; the parentheticals were exhaustively audited in docs/review/p6-claim-audit.md and every audit fix is closed. Future drift is caught by review, as intended for prose. Closed. | docs/review/p6-claim-audit.md; this review record. |
| R10 | Corresponding GitHub issue link | No open issue corresponds to P6 (the only issues, #1/#7/#18, are closed upstream-release trackers). Nothing to link; the PR body states this. Closed. | gh issue list. |
| R11 | Bugbot summary | Bugbot is not enabled for this repository (no bot reviews or comments on the PR, no bot configuration). No summary is expected. Closed. | PR reviews/comments empty; repo config. |

## Round 6 (d01e799) - merge-readiness verify
Warm lanes: impl closed all six round-5 items with resolver-backed evidence; test PASS (non-UTF-8 input, doctor warning, qualifier, pointers); arch re-measured the PR body against the tree, confirmed the p6-host-lane check succeeded on all five pushed heads, and caught one ruling-citation mismatch (fixed).
Cold round 6: NO blocking findings. S1 - the witness resolver accepted absolute paths and ../ traversal, so a row could cite an artifact the repo does not ship and still evaluate clean (a real gate bypass); fixed with _contained_path (absolute/traversal rejected, symlinks resolved) plus negative tests for witnesses and declaredBy. S2 - _assert_availability fell through to the DSH-only branch for product-scope labels; fixed with an explicit dsh-only branch and a raise for product-scope phrases, with a test over all three phrases. S3 - the capture repair's host API was only exercised by a fake while dsh.md stated it as fact; closed with a class-B lane check (g16-b5) that reads the lane's activation record and requires tools.scope == 'agent' plus exit_plan_mode, and the lane was run: 16/16 checks, 0 failed, 0 NOT RUN, activation record scope=agent with 33 names. N1 production _split_witness reused; N2 evidenceProfile exact-key; N3 dead loop replaced by the real binding.
Cold round-6 open questions: the host API contract is now witnessed at the record level by g16-b5 (host-internal semantics remain source-derived, as the probe doc states); evidenceClass is pinned by a claims.py docstring (strongest class of a committed CI artifact witness; class-B lane scripts named in witnesses do not upgrade the row); the AF_UNIX failures are R1; branch-protection configuration is outside the repo, and the p6-host-lane check runs and is green on every head.
Final measured numbers at this round: Node 247/247, Python 821 (baseline re-pinned 2026-12-08 at `922e89e`; this round's own count was 818), class-B lane 16/16, conformance 48/0, doctor 0 errors, claim matrix 30 (23/0/7).

## Round 7 (76de8ae) - final cold round
Cold round 7: one blocking finding, resolved before commit, and three further items fixed.
- B1: the lane artifact did not retain activation-G16.json (g16-b5's referenced evidence). RESOLVED at 4501c5b: cleanup copies $ART/*.json into the lane-out dir (tools/p6-host-lane.sh:150); the re-run retained /tmp/p6l/run3/out/activation-G16.json and still passed 16/16.
- S1: the c9 replica was listed as a class-A witness for control.tool.veto/ask. FIXED: c9_coexistence entries dropped from both lists (a text qualifier would not satisfy the evaluator's runnable-witness rule); honestLimit retains the replica statement and names the real sink (wire.test.js) and class-B lane evidence; design 5.5 mirrored.
- N1: the lane self-test seams were not exercised in CI and the abort path masked the guard's verdict. FIXED: the workflow gains a self-test step that runs the abort stage, requires exit 1 and asserts the completeness marker; verified locally (SEAM_EXIT=1, marker present) and the YAML parses.
- N2: the claim inventory cited pre-shift dsh.py line numbers. FIXED: annotated as a pre-change record with the current lines.
Cold round-7 open questions: TMPDIR failures are R1; the CI npm capability question is resolved by the p6-host-lane check succeeding on GitHub; the re-stamp policy is ruled no (the lane profile composition differs from the committed pact profile, so observed.captureScope stays sdk-bindings); real-profile agent-scope drift remains class-C unproven by design (no live agent-scope record in a normal profile; listed in the test report); the host-lane provenance nuance is ruled accurate as written (g16-b1 reads the host-assembled request recorded by the lane-owned plugin; the lane header's 'never from the script's decisions' concerns decisions, not observables).
