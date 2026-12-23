# Round-17 Security Peer Review — Verify-Only Re-review on `edf252ba`

**Reviewer:** `r17-security-reviewer` (read-only)
**Date:** 2026-12-18 (UTC)
**Task:** task-236, reopened for verify-only re-review of accepted Round-17c/d remediation
**Verdict:** **PASS for the frozen product source; all three prior findings resolved.** No open P0, P1 or P2 finding. One new P3 documentation-only wording defect is recorded below; it does not change product behavior and does not block security sign-off.

## 1. Reviewed identity and scope

- Reviewed HEAD: `edf252ba771f74b5df9b145a6425d66821ce175d` (`fix: harden turn-stop origin and receipt delivery reporting`), parent `a332d471b72632b86fb6194ff570dbe1eaff770f`.
- Independently recomputed canonical source fingerprint with `tools.parity_evidence.receipts.source_tree_fingerprint`: `6aded3435b3a7a919a82d7d7fc04961e4a7b7df9d664eaa7df958b8dab5619ba`, `fileCount: 345`. Matches the frozen identity supplied by the lead.
- Tracked worktree is unchanged by this review: `git diff --exit-code --stat` is empty. Only the expected excluded review paths and two untracked closure documents are present.
- Scope: verify the three findings in the prior report on `a332d471` — [final-peer-review-r17-security.md](final-peer-review-r17-security.md), 14,245 bytes, SHA-256 `32cd26e581be76f159c4621e297e0414baffb06308ec16b00fb3713f886f95ed` — review the new code and regression tests that claim to fix them, and probe the corrected surfaces adversarially. The prior report was not edited or replaced.
- Out of scope: certifying final official evidence emission/audit, installed-host behavior, or the complete suite. Those remain with their owning reviewers. This report makes no claim about final official receipt counts or eligibility.

## 2. Prior findings — disposition

| Prior finding | Severity | Disposition on `edf252ba` |
|---|---|---|
| F-R17-SEC-01 — earlier shadow block/deny suppressed a later enforced unrelated decision | P2 | **RESOLVED** |
| F-R17-SEC-02 — JavaScript `trim` / Python `strip` disagreement on turn_stop gate blankness | P3 | **RESOLVED** |
| F-R17-SEC-03 — cleanup receipt emitter ignored a `False` writer result and skipped checked failsafe | P3 | **RESOLVED** |

### F-R17-SEC-01 (P2) — RESOLVED: enforced-first selection on all three corrected boundaries

**Source inspection.** The generic `blockOf` helper is retained for diagnostic selection only. The three active decision paths now select an enforced directive independently of an earlier shadow or off directive:

- `adapters/dsh/index.js:2701-2713` — tool post-execute keeps `blockOf(directives)` only for the all-shadow diagnostic; `enforcedBlock = directives.find(... kind === 'block' && decisions.shouldEnforce(decisions.directiveGate(...), settings))` is checked first and returns the enforced `kind: 'block'` with that directive's feedback plus additive contexts.
- `adapters/dsh/index.js:2746-2766` — pre-step uses `enforcedRefusal = directives.find(... kind === 'deny' && shouldEnforce(...))`; any enforced denial after a shadow/off denial rejects. Only when none is enforced does the first visible refusal become a shadow diagnostic.
- `adapters/dsh/index.js:3100-3138` — turn-stopping computes `visible`, then `enforcedBlock = visible.find(... kind === 'block' && shouldEnforce(directiveGate(...), settings))`. An enforced block steers with bound text; the first visible shadow block is rendered as `would have refused` only when `enforcedBlock` is absent.

**Independent runtime repro.** Re-ran `/tmp/r17-security-v2-probe.mjs` against the current worktree on the four ordering cases that mattered in the first review. Every case with an enforced unrelated block now steered exactly `["ENFORCED_BLOCK_REASON"]`: enforced block alone (no warnings); shadow-origin turn stop plus enforced block (shadowed stop logged, no suppression); shadow block + shadow-origin stop + enforced block (shadow stop warning only, enforced steering present); enforced block before shadow block and shadow stop (enforced steering present). The prior loss of `steeredText` on shadow-first is gone. Shadow-only policy still emits its diagnostic without steering; `off` directives are removed by `visibleDirectives` before selection.

**Commit tests inspected and executed.** `adapters/dsh/test/turn_stop.test.js:864-940` covers shadow-first + shadow stop + enforced block, enforced-first, all-shadow, and off-first at turn-stopping. Lines 942-1032 cover post-execute shadow-first with additive context, enforced-first, all-shadow pass-through and off. Lines 1034-1119 cover pre-step enforced-deny precedence, all-shadow and off. These tests assert exact steer/result content and diagnostic absence, not just a non-error return. Result: **105 Node tests passed, 0 failed** across `turn_stop.test.js`, `turn_stopping.test.js`, `tasks.test.js`, `state_confinement.test.js`, `pre_advisories.test.js`, and `worker.test.js`.

**Residual boundary.** `refusalOf` at the session-created display path is not part of the three enforced-first boundaries specified by Revision 20 §29; it was not reported as a defect in the original review and is not counted as one here. Installed-host hooks remain external and unpatched.

### F-R17-SEC-02 (P3) — RESOLVED: explicit shared 30-code-point blank gate predicate

**Source inspection.** `adapters/dsh/lib/decisions.js:241-253` defines the frozen 30-code-point literal and `isBlankTurnStopGate` using `Array.from(gate).every(... SET.has(character.codePointAt(0)))`; validation uses the predicate instead of `trim()`. `python/src/pact_harness/contract/directives.py:102-114` defines the same `frozenset` and `isBlankTurnStopGate` over Python code-point iteration; directive validation uses it instead of `strip()`. The union contains the prior JS-only and Python-only disagreements: U+001C–U+001F, U+0085 and U+FEFF, plus the other Unicode White_Space members and TAB/LF/VT/FF/CR/SPACE.

**Independent probes.** Re-ran `/tmp/r17-unicode-probe.mjs` and `/tmp/r17-unicode-probe.py` on the new source: JS and Python now both reject lone FS/GS/RS/US/NEL/BOM/VT/FF/OGHAM/ENQUAD/LS/PS/NNBSP/MMSP/IDEOGRAPHIC SPACE and both accept raw gates containing NBSP or BOM between nonblank characters. Extended with `/tmp/r17c-unicode-exhaustive.mjs` and `/tmp/r17c-unicode-exhaustive.py`: the two exported literal sets are equal (`js_count30`, `py_count30`, `literal_equal true`); exhaustive membership agreement over every scalar value `0..0x10FFFF` (both predicates observed 30 members); 109 validation vectors produced `case_mismatches []`. All 30 standalone blanks were rejected by both validators; all 30 embedded in nonblank gates preserved raw attribution. Empty gate rejected; ordinary nonmembers U+0000/U+0001/U+001B/U+007F/U+180E/U+200B/U+2060/U+10FFFF accepted; 200-code-point gates accepted and 201 rejected, including astral characters counted as one code point; mixed blank/nonblank controls preserved raw while rendered attribution remained sanitized. No cross-language disagreement remains on the tested input domain.

**Commit tests inspected and executed.** `adapters/dsh/test/turn_stop.test.js:749-862` pins the frozen literal, tests every blank vector, raw preservation, sanitizer separation, policy lookup by raw attribution, and cross-checks Python vectors through a real subprocess. `python/tests/test_turn_stop_contract.py` passed **19 tests**. The Node run above includes both new r17c gate tests.

### F-R17-SEC-03 (P3) — RESOLVED: delivery observed, checked fallback, explicit rc86 and no append after bytes

**Source inspection.** `tools/parity_evidence/receipts.py:1494-1630` adds `_RunnerDeliveryObserver` around the active stdout seam. It counts strict integer forwarding, marks partial/short/None/out-of-range/exception/ambiguous-flush outcomes `ambiguous` or touched, and reports `confirmed` only after at least one write, exact expected byte count and clean flush. `_write_runner_text` at :1577 requires a strict integer count equal to text length and a flush. `_emit_cleanup_runner_payload` at :1632-1710:

- immediately refuses to emit more output when `_RUNNER_DELIVERY_UNRECOVERABLE` is set;
- retries a raised/rejected/false writer seam only for a finite 8 attempts while zero bytes were forwarded and the observer remains untouched;
- returns False and sets unrecoverable as soon as any byte was forwarded or the stream became ambiguous, so a cleanup document is never appended after a partial/ambiguous ordinary document;
- after zero-forward exhaustion, or a `True` seam result that forwarded nothing, uses one separately wrapped, return-count-and-flush-checked direct failsafe only while stdout is known untouched; failure returns False.

`_main_exit_code` at :1746-1884 wraps ordinary commit in the same observer; any touched ordinary emission becomes `ProcessCleanupError` delivery_error with truthful safe ownership proof, restores stdout, and goes through `_report_cleanup_failure` (which maps to reserved exit 86). Partial/ambiguous ordinary emission sets unrecoverable and cannot be followed by cleanup JSON. Pending SIGTERM, termination dominance and `owned_group_verified` proof remain owned by the existing reporting authority; the new observer does not convert an unproven group into verified.

**Independent repro.** Re-ran the original `/tmp/r17-receipt-writer-probe.py` on `edf252ba`. For a `_write_runner_text` seam that writes a short prefix and returns `False`: reserved exit **86**, one writer-seam call (not retried after touched bytes), only the 272-byte partial prefix emitted, not valid JSON, **no failsafe appended** — the prior silent false success is gone. For a seam returning `False` without writing: reserved exit **86**, 16 zero-forward seam attempts (8 ordinary + 8 cleanup), then a 143-byte valid single-document structured failsafe observed on the underlying stream; no ordinary success fabricated.

**Commit tests inspected and executed.** `python/tests/test_parity_evidence.py:4185-4653` adds scripted and faulting stdout doubles covering short/None/overlong/boolean return results, partial then exception, ambiguous flush, transient pre-touch failures, exhausted retries, false success with zero bytes, full forward then false result, checked direct failsafe and underlying ambiguity. They use the archived embedded-runner namespace and signal-recording helper rather than a reimplementation. Focused execution of the 13 new r17d delivery tests: **31 passed, 0 failed, 129 deselected** (the selection also matched other writer/receipt tests in that file).

## 3. New confirmed finding

### F-R17-SEC-04 — P3 — controlling plan sentence reverses the cleanup retry predicate

- **Location:** `docs/plans/dsh-behavioral-parity-remediation.md:1043` versus `tools/parity_evidence/receipts.py:1673-1688` (and the implementation docstring at :1633-1640).
- **Evidence:** Plan Revision 20 states: “Cleanup-failure serialization retries only while delivery remains confirmed and untouched.” The observer's `confirmed()` becomes true only after a complete strict-length write plus clean flush. In the emission loop, a confirmed delivery immediately returns True (:1673-1674); retries occur when the writer was rejected or raised without forwarding bytes, i.e. while delivery is **unconfirmed** and untouched. Any touched/partial/ambiguous result returns False (:1675-1679) and cannot retry. The code and the docstring (“Rejected or raised attempts with zero observed bytes may retry up to the finite bound”) are correct and the regression tests exercise that behavior; the plan wording is the inaccurate artifact and is contradicted by its own surrounding sentences and by the code.
- **Impact:** Documentation-only. A reader relying on the controlling sentence could wrongly believe retries occur after confirmation or that an unconfirmed untouched stream is not retried. No runtime, receipt truth or security boundary is weakened by the implementation itself; this does not block product sign-off. Correct the sentence when the next authorized documentation edit is made to read “retries only while delivery remains unconfirmed and untouched” (confirmed full delivery returns immediately).
- **Reproduction:** Read plan line 1043, then `_RunnerDeliveryObserver.confirmed` and the loop at receipts.py:1667-1688; the new tests `cleanup_writer_transient_pretouch_faults` and `cleanup_exhausted_pretouch_false_results_use_checked_direct_failsafe` demonstrate the actual predicate.

## 4. Fresh execution record (all on frozen tracked source `edf252ba`)

| Check | Command summary | Observed result |
|---|---|---|
| Identity | `git rev-parse HEAD`; independent `source_tree_fingerprint` | `edf252ba…`; `6aded343…dab5619ba`, 345 files |
| Worktree | `git status --short`; `git diff --exit-code --stat` | no tracked edits; only expected untracked closure/review documents |
| Node boundary bundle | `node --test adapters/dsh/test/{turn_stop,turn_stopping,tasks,state_confinement,pre_advisories,worker}.test.js` | **105 pass, 0 fail, 0 skipped** (10.35 s) |
| Python turn-stop contract | `PYTHONPATH=python/src:. python3 -m pytest -q --tb=short python/tests/test_turn_stop_contract.py` | **19 passed** |
| New receipt-delivery regressions | `PYTHONPATH=python/src:. python3 -m pytest -q --tb=short python/tests/test_parity_evidence.py -k '<new delivery test names>'` | **31 passed, 129 deselected** |
| Direct adversarial probes | old v2 steering, old+extended Unicode, original writer-seam probe | prior defects not reproducible; details in §2 |

**Deliberately disclosed non-green run.** An over-broad read-only command also attached `python/tests/test_gate_matrix.py` to the focused Python invocation. It finished **109 passed, 3 failed**: `test_d7_acceptance_stall_launcher_matches_fresh_runtime_and_ext_f05_receipts`, `test_d8_validate_handoff_matches_the_fresh_boundary_receipt_and_product_scope`, and `test_d2_merge_guard_rows_match_the_fresh_final_runtime_receipt`. Each failed only on SHA-256 comparisons of live official receipt files or manifest inventory entries while the separately owned evidence emission was rewriting those excluded artifacts concurrently. These are evidence-freshness assertions, not behavioral/security failures, and they are neither concealed nor counted as a green result. Clean behavioral reruns above exclude that concurrent official-artifact surface. Final official evidence acceptance belongs to the evidence owner and independent audit, not to this security review.

## 5. Residual limits and sign-off

The Remediation Plan Rev20 §29 acknowledged limits remain: the observer covers only the Python-level embedded stdout reporting seam and is not transactional; direct fd writes, pre-bound native streams, external writers, SIGKILL, `os._exit`, native crash or hard termination are outside its guarantee; a broken stream cannot provide exactly-once output. Process cleanup remains identity-anchored to a verified fresh owned group; detached `setsid` descendants and coarse `ps` start-token limits remain external. Turn-stopped enforcement remains subject to the installed host's actual hook surface and is not a graceful-turn-end guarantee; no installed host was patched. Shadow-mode hooks remain diagnostics, never enforcement.

**Final verdict:** **PASS on frozen product source `edf252ba771f74b5df9b145a6425d66821ce175d` / `6aded3435b3a7a919a82d7d7fc04961e4a7b7df9d664eaa7df958b8dab5619ba`.** F-R17-SEC-01 (P2), F-R17-SEC-02 (P3) and F-R17-SEC-03 (P3) are independently reproduced as fixed and covered by meaningful committed tests. No P0/P1/P2 remains. The sole new finding is the non-blocking P3 documentation wording in F-R17-SEC-04, with no runtime defect identified in the frozen product.
