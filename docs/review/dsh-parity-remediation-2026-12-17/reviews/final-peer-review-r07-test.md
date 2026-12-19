# Round-7 independent tests and evidence-truth peer review

**Reviewer:** r07-test-reviewer (fresh independent Round-7 reviewer)  
**Snapshot reviewed:** 2026-12-17T20:04Z (15:04 America/New_York)  
**Worktree:** /Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16  
**Frozen tracked HEAD:** 758f0a2b47072c0df20acb6617bd82e69062cc8a  
**Verdict:** **NOT READY — blocking evidence-truth defect in tracked documentation, matrices and tests.**

This was a read-only review. The only file I wrote is this excluded report. I made no tracked, evidence-namespace or closure edits and no commits. The findings below apply to the stated HEAD and artifact snapshot; the lead reported at 15:03:16 local time that the current official evidence and closure are being superseded by a tracked fix, so this report is not a signoff of any later generation.

## 1. Blocking finding — F-TR-01 [P1]: tracked truth claims that the evidence audit verifies promotion eligibility, but no audit or gate code does; green governance tests enforce the false wording

### Claim shipped on this HEAD

The merged remediation says promotion eligibility is declaratively static matrix metadata, yet its tracked documentation, conformance matrices and supplementary claim sidecar also say the independent evidence audit verifies that metadata against measured evidence:

- docs/platforms/dsh.md:390-399 says missing/stale/unaudited evidence cannot support eligible:true and then: 'the independent evidence audit and test_gate_matrix.py verify eligibility declarations against actual measured evidence.' Its merge_guard_pre row at line 500 repeats 'Promotion eligibility is declarative static matrix metadata checked by gates.py and verified by the evidence audit and tests'.
- README.md:313-320 repeats that promotion.eligible is 'checked by gates.py and verified by the evidence audit and tests'.
- docs/conformance/gate-matrix.json merge_guard_pre (mode enforce, parity proven, promotion.eligible true, blockedBy []) repeats 'checked by gates.py and verified by the evidence audit and tests' in witness and states the audit-verification role in sideEffects.
- docs/plans/dsh-behavioral-parity-remediation.md:810 (P3-F1) says the static matrix field is 'checked by gates.py and verified by the evidence audit and tests'.
- docs/review/dsh-parity-remediation-2026-12-17/claims/claim-corrections.json:134 supplies the same wording for D2. This excluded sidecar is not an oracle, but it propagates the same factual error into the review record.

### What the code actually does

- tools/parity_evidence/receipts.py::audit_receipts validates receipt/schema/manifest pins, inventory, and separate runtime evidence. It does not read docs/conformance/gate-matrix.json or compare promotion.eligible against receipt arm coverage, predicates, or freshness. A repository search of tools/parity_evidence for gate-matrix/eligibility terms returns only the closure row mapping at tools/parity_evidence/verify_closure.py:160; the audit has no such check.
- python/src/pact_harness/conformance/gates.py:704-707 checks only a static row relation: an eligible row must have parity equal to the enforce requirement, otherwise gate_promoted_without_parity; an ineligible row without blocked_by produces gate_ineligible_without_blocker. The boolean comes from the static JSON. No receipt is opened and no evidence freshness or coverage is tested there.
- python/tests/test_gate_matrix.py does not close the gap. Its Round-7 D2 test asserts required strings in the matrix and receipt documents, including the false audit-verification phrase; it does not derive which behaviors the runtime receipt arms actually exercise or reject an unsupported promotion. No test in the repository connects audit-receipt contents to matrix eligibility.

Therefore an auditor that never consumed the matrix cannot be the independent check the prose promises. The generic evidence audit and verify-closure success say nothing about whether this particular static eligible:true is justified. The claim is a material overstatement of enforcement, not a wording nuance. It also contradicts the closure report's own D2 description at docs/review/dsh-behavioral-parity-remediation-closure.md:183-189 that only independent proof can establish eligibility, while line 183 claims D1-D8 were corrected.

### Tests currently lock in the defect

The Round-7 changes to python/tests/test_docs_claims.py rewrite test_round1_review_corrections_are_documented_truthfully to require positive phrases such as 'verified by the evidence audit and tests' and 'test_gate_matrix.py verify eligibility declarations against actual measured evidence'. The Round-7 test_d2_merge_guard_rows_match_the_fresh_final_runtime_receipt expects those phrases in the matrix witness/sideEffects. Its negative controls only mutate in-memory strings and check that a substring disappears; they do not test whether an audit would notice a mismatched eligibility declaration. All 1339 Python tests pass, but that passing result cannot count as evidence truth when the tests assert the untruth.

### Why this blocks closure

1. The shipped governance documentation and conformance matrices misstate what the independent audit verifies. The remediation explicitly closes D2/documentation truth, so a false proof statement on that surface is a blocking closure defect.
2. Correcting the tracked prose/matrices/tests changes the canonical source fingerprint. Receipts in the evidence namespace embed copies of the affected matrix/claim text (for example EV-L5-002 and EV-L1-006/007/009), so those receipts must be regenerated rather than patched as a docs-only no-op. A new frozen tracked HEAD, fresh emission, fresh audit, sidecar rebind if retained, and regenerated closure are required.
3. The replacement tests should assert the real contract: a static declared promotion is not a runtime gate and the generic audit does not validate it. If independent eligibility verification is desired, it needs code that actually reads and compares the matrix/receipt and negative controls proving missing coverage or stale evidence fails. Until then, the docs must say eligibility is a human-maintained declaration whose stated proof is reviewed outside audit_receipts, not that the audit enforces it.

## 2. Required narrative correction — F-TR-02 [P2]: closure report miscounts its official runtime arms

docs/review/dsh-behavioral-parity-remediation-closure.md:101 says EV-RUNTIME-F01-ARMS 'records 801/801 predicates across 27 arms (5 affirmative, 24 negative/uncertain ...)'. Five plus twenty-four is 29, not 27, and the receipt's arm records classify as follows:

- expectedBucket retire: 4 arms (native-foreground-dto-success-retires, compound-merge-success-notify-failure-retires, foreground-terminal-send-retires, ask-user-question-positive-mint-control);
- expectedBucket keep: 22 arms;
- expectedBucket ask-cancel-negative: 1 arm.

Total = 27 unique arms. The numbers 5 and 24 are the lengths of receipt.controls.positive and receipt.controls.negative, which are control entries, not arm counts; the five positive controls include the archived-old-normalizer comparison, not a fifth affirmative arm. The receipt's main claims 27 arms, 801 predicates, 0 failed and 801/801 passed are correct. This parenthetical is a report-only factual error, but it must be corrected before signoff. It is in the Markdown narrative, not the pinned JSON bytes, so fixing it alone should not require receipt re-emission; the tracked correction in F-TR-01 still does.

## 3. What checked out on this snapshot

### 3.1 Round-7 owned tests exercise the targeted repairs

I inspected the Round-7 test changes and ran the suites fresh in isolated scratch state. The new tests are substantive rather than pass-by-construction for the declared repairs: they assert strict native foreground pwsh and Bash normalization, keep malformed/uncertain/nonforeground results wrapped and the real pinned merge token active, drive affirmative pwsh success to retirement through the real pinned merge_guard_post logic, encode custom and mixed AskUserQuestion answers so they cannot equal offered labels, and check deterministic collision-avoidance suffixes. The repeated-End-of-File apply_patch tests include an installed rc.4 ASAR parser oracle; the absent-ASAR fixture intentionally exercises nested skip behavior and is not counted as a parser pass. The official-27-arm versus test-only scope distinction in closure sections F-01 and 3.2 is honest. The runtime lane's separate P1 below shows the selected-only multi-select case is nevertheless an uncovered collision path; the targeted tests I reviewed do not make the overall Round-7 security/runtime claim sound.

### 3.2 Independent full-suite measurements

| Suite | Command shape | Actual independent outcome |
| --- | --- | --- |
| Node full suite | node --test adapters/dsh/test/*.test.js from the worktree, clean isolated env | exit 0; 27 files; tests 458; pass 458; fail 0; skipped 0; duration about 18.57 s |
| Python full suite | hermetic env with scratch HOME/TMPDIR/PACT_HOME/DSH_HOME/XDG, PYTHONPATH=worktree/python/src, PACT_PLUGIN_ROOT=worktree/vendor/pact-plugin/pact-plugin, PYTHONDONTWRITEBYTECODE=1, python3 -B -m pytest -q -p no:cacheprovider --tb=short python/tests | exit 0; 1339 passed, 1 skipped, 1 warning in 249.15 s |

The single Python warning is third-party anyio pytest_plugin.py:14 PytestRemovedIn10Warning about _pytest.python.CallSpec2 being renamed CallSpec; it is not a product warning. The skip is the expected opt-in test excluded from the pass count. These counts corroborate the lead/closure full-suite counts; my durations differ naturally. I did not need to rerun the author's six targeted groupings separately because the full Python run includes them. Passing suites prove the implemented tests pass; they do not resolve F-TR-01.

### 3.3 Evidence and closure consistency on the reviewed snapshot

- Saved evidence audit matches fresh recomputation in my verify-closure run: pass true, savedMatchesFresh true, receiptsAudited 75 (68 owned + 7 additive), schemaErrors 0, warningCount 0, warning dispositions verified, comparison match 74 / divergence 1 (EV-L8-016), archive verification 33 objects and 75 references. The nested runtime audit passes and fresh-matches, with 2 receipts, 10 files and archive 3 objects. These are schema/integrity checks, not validation of eligibility truth.
- Independent verify-closure run: exit 0 at verifiedAtUtc 2026-12-17T20:01:44Z; report JSON SHA-256 2e03b8fe85ec38dbbfb17b354a29d94103f85634abf1ffea145081639d8cfc5f (142206 bytes) as bound. It reports ok/pass/readOnly true, report schema pass, closure rows 41/41, actions 31/31, open items 0, status counts closed_fixed 32 / closed_documented_external_limit 5 / closed_verified_not_a_defect 4. Final-code binding says baselineHead=currentHead=758f0a2b..., receiptsBoundToFinalSource true; host bindings pass for installed rc.4 ASAR SHA-256 900c93ce... and frozen mismatches are zero. The verifier explicitly does not execute listed test commands or certify review approval.
- Closure Markdown snapshot reviewed was 74fe46df36a421410433613952be64f2d4c053fe679aa9520a97436b359de039 at 15:01:36 local. It was rewritten during my review (an earlier observation had a different digest); the JSON was stable. Both remained untracked deliverables, with signoff blank. Per the lead's 15:03:16 update, this generation is now stale pending tracked remediation; hash-bound consistency is not a reason to sign it.

## 4. Coordination and residual uncertainty

- Lead message at 15:03:16 local time relayed that the runtime reviewer reproduced blocking P1 F-R7-RT-01: selected-only multi-select answers flattened with join(', ') can exactly equal an offered approval label and mint through the real pinned hook. I did not independently reproduce that runtime lane finding in this review; it is recorded as another lane's blocker. Together with F-TR-01 it makes current-HEAD closure clearly unsignable. A later verify-only review will need the new frozen HEAD, new evidence/manifest/audit binding, and a corrected closure; this report should not be carried forward as approval of those bytes.
- Minor hygiene [P3, nonblocking]: the rewritten test_round1_review_corrections_are_documented_truthfully computes unused local values missing/absent. Harmless to execution but worth removing while replacing the false assertions.

## 5. Handoff conclusion

Deliverable: this report only. Blocking count 1 (F-TR-01, P1 documentation/evidence truth and tests enforcing it). Required closure-report correction 1 (F-TR-02, P2 arm-count composition). Product-targeted Round-7 owned tests pass and generic evidence/closure verification passes on the old snapshot; neither makes the old evidence signable or fixes the false proof claim. **Verdict: NOT READY.**
