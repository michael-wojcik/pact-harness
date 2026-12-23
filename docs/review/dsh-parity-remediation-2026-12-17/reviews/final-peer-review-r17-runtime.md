# Round-17 independent runtime peer review

**Reviewer:** `r17-runtime-reviewer` (read-only specialist lane)  
**Review date:** 2026-12-18, approximately 08:17–08:30 America/New_York  
**Worktree:** `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16`  
**Branch:** `fix/dsh-parity-remediation-2026-12-16`

## 1. Frozen subject and verdict

| Item | Verified value |
| --- | --- |
| Frozen HEAD | `edf252ba771f74b5df9b145a6425d66821ce175d` (parent `a332d471b72632b86fb6194ff570dbe1eaff770f`) |
| Claimed canonical source fingerprint | `6aded3435b3a7a919a82d7d7fc04961e4a7b7df9d664eaa7df958b8dab5619ba`, 345 files |
| Independently computed fingerprint | Same SHA-256 and file count; 345 included paths, 346 tracked-and-untracked non-ignored paths |
| Tracked working tree at review snapshot | Clean. `git status --porcelain=v1` had three entries, all under the frozen exclusions: the untracked closure `.md`/`.json` and the untracked `docs/review/dsh-parity-remediation-2026-12-17/` report tree. |
| Write scope exercised | Only this excluded review report was written. No tracked source, official evidence, manifest, aggregate, closure, sidecar, or commit was changed. |

**Verdict: READY for the runtime lane at `edf252b` only — no open confirmed runtime findings.** Both runtime findings I confirmed on the pre-remediation baseline `a332d47` are fixed at `edf252b`, and I found no new confirmed runtime defect in the final source, tests, or fresh official evidence. This is not a whole-release certification and does not extend to any successor HEAD. The lead reported a docs-only wording defect in another reviewer's lane and that `edf252b` would become historical after correction; that matter is outside this runtime report and was not independently adjudicated here.

## 2. Runtime finding ledger

| ID | Severity at discovery | Status at `edf252b` | Summary |
| --- | --- | --- | --- |
| R17-RT-01 | P2 | `closed_fixed` | Cross-language blank `turn_stop.gate` validation disagreed on six Unicode code points. |
| R17-RT-02 | P3 | `closed_fixed` | Embedded runner's delivery-false contract was ignored by cleanup emission and not retried on ordinary emission. |

### R17-RT-01 — P2, confirmed independently on baseline `a332d47`, fixed on `edf252b`

On `a332d47`, the JS optional-gate check in `adapters/dsh/lib/decisions.js` used `gate.trim().length === 0`, while the Python check in `python/src/pact_harness/contract/directives.py` used `not gate.strip()`. I exercised both actual validators with a v2 envelope containing `{kind:"turn_stop",continue:false,stop_reason:"x",gate:<single code point>}` and compared them with `Directive.turn_stop("x", gate=...)`.

- JS rejected U+FEFF but Python accepted it.
- Python rejected U+001C, U+001D, U+001E, U+001F, and U+0085; JS accepted all five.
- Both already agreed on rejection of U+0020, U+0009, U+00A0, U+1680, U+2000, U+2028, U+2029, U+202F, U+205F, and U+3000.

Impact: the two contract surfaces disagreed about which authored origin gates are blank. A gate accepted by one language and rejected by the other breaks the cross-version validation contract; this is a contract defect rather than only a presentation difference.

Final remediation verified: both languages now publish the same frozen 30-code-point set `TURN_STOP_GATE_WHITESPACE_CODE_POINTS` and use it through `isBlankTurnStopGate` in their validators. The 30 points are exactly the union of the 25 code points ECMAScript `trim()` treats as whitespace and the 29 code points Python `str.isspace()` recognizes. On the frozen final code I exhaustively checked Unicode scalar values against the two languages' native definitions and delivered each of the 30 exported points to both actual validators. Both rejected all 30; neither accepted any whitespace-only gate. Both still accepted the positive control U+200B followed by `acceptance_stall_launcher`. The helper returns true for empty input, but both validators separately reject empty gates, so this is not a reachable acceptance. Empty, non-string, overlong, and unknown/required-field handling are exercised by the passing contract suites; the optional gate remains strict, v2-only, non-blank, and at most 200 code points.

### R17-RT-02 — P3, confirmed independently from baseline source, fixed on `edf252b`

In the embedded `PROBE_RUNNER` in `tools/parity_evidence/receipts.py` at `a332d47`, cleanup emission looped up to eight times calling `_write_runner_text(text)` and returned `True` without inspecting its boolean result. Ordinary emission returned a writer's `False` directly without retrying. I classified this P3, not P0–P2, because on an ordinary blocking `TextIOWrapper` a write either reports the full count or raises; a partial/false result is reachable through the controlled writer seam or a non-blocking/custom stream. It was nevertheless a real internal authority bug because the runner's own boolean contract said delivery had failed while cleanup reported success.

Final remediation verified in source: `_RunnerDeliveryObserver` wraps the active stdout for one emission and counts attempted writes/flushes, exact forwarded count, and ambiguity from exceptions, short/invalid results, or flush anomalies. Ordinary commit accepts only an exact boolean `True` result plus a confirmed observer; an ambiguous/touched failure becomes `_RUNNER_DELIVERY_UNRECOVERABLE` and cannot be followed by a cleanup append. Cleanup emission accepts only confirmed delivery; untouched failed attempts may retry within the bound, and an untouched exhausted path may use the checked literal failsafe. Pending SIGTERM/deferred termination checks occur before ordinary commit and cleanup reporting retains `ownedGroupVerified`; cleanup failure reporting returns 86. I reviewed the final final-code lines for the observer, ordinary commit, cleanup emission, and failure reporter and found no new confirmed defect. The clean frozen `python/tests/test_parity_evidence.py` run passed all 160 tests, including the added delivery/observer/failsafe and real termination-seam cases.

### Adjacent Round-17 remediation cross-checked, not first raised by this lane

The lead relayed that the fresh security review confirmed a P2 shadow-first suppression path: an earlier shadow block could win over a later enforced block in post-execute/turn-stopping (and the same class in pre-step). I did not claim that finding as my independent reproduction. On the authorized candidate, whose relevant final code is frozen into `edf252b`, I read the actual handlers: `tools/post-execute` now selects the first visible `block` for which `shouldEnforce(directiveGate(d), settings)` is true before returning a block result; `agent/pre-step` selects the first enforced deny and rejects even when a shadow deny precedes it; `agent/turn-stopping` selects the first enforced block for steering and only falls back to the first shadow block for diagnostics when none is enforced. Shadow-only behavior preserves additive feedback and diagnostics. The final targeted JS suite passed, including the new enforce/shadow/off cases for those boundaries. I found no new issue in those paths.

## 3. Runtime surfaces reviewed

| Surface | Result and basis |
| --- | --- |
| Additive `turn_stop` contract and origin attribution | **No open defect.** A `turn_stop` directive is additive, v2-only, at most one per envelope, requires literal boolean `continue:false`, a bounded `stop_reason`, and now a strict optional non-blank `gate` bounded to 200 code points. JS `turnStopOf` / `turnStopAttribution` reads the authored gate only from a valid directive and obtains attribution from envelope metadata; it does not infer a gate from a refusal rule or joined refusal metadata. Python decodes with the emitting hook's registration identity, and the engine carries the winning authored reason and gate together. The JS and Python boundary sets now agree. |
| Per-origin behavior at `tools/pre-execute` | **No open defect.** Enforce returns the deny decision with pinned reason plus structured `PACT_TURN_STOP_GUIDANCE` for a routed turn-stop request, and logs the structured `turn_stop_requested` warning with boundary, hook, gate, reason, and `shadowed:false`. Shadow passes through and logs the pinned would-deny warning plus attributed warning with `shadowed:true`; it does not append guidance to a next result. Explicitly off is silent for the turn-stop intent; an enabled/non-off mode with unattributed intent emits the unattributed diagnostic with null gate. G-16 additive delivery is not performed behind an enforced deny or policy shadow decision. |
| Turn stopping, pre-step, and post-execute | **No open defect.** `agent/turn-stopping` consumes validated routing to log rendered intent and suppress steering only in enforce, passes in shadow, emits unattributed diagnostic or stays silent in off, then applies enforced-first block steering with its existing loop/sink guards. Pre-step rejects on the first enforced deny regardless of earlier shadow directives. Post-execute returns the first enforced block's feedback and preserves additive contexts rather than being hijacked by an earlier shadow block. Malformed envelopes at tool-pre-execute retain the fail-closed contract when any gate is enforced; shadow/off do not silently turn malformed input into an enforced deny. |
| Task-ID canonicalization and dependency normalization (`adapters/dsh/lib/tasks.js`) | **No confirmed defect.** `MAX_TASK_ID_LENGTH` is 250; canonical task IDs are real strings trimmed and validated against the confined ASCII name grammar before reads/writes/claims/removal. Dependency normalization operates only on arrays, preserves canonical references and order/duplicates, and drops invalid, non-string, overlong, or otherwise non-canonical refs from inverse-edge derivation rather than coercing them into paths. Derived siblings are confined directory entries that pass the same canonicalization; invalid and self references do not create edges. Final tests include the 250-character fresh/existing boundary, overlong refusal, and nested/write/inverse-edge normalization. |
| Atomic state publication near `NAME_MAX` (`adapters/dsh/lib/state_paths.js`) | **No confirmed defect.** The compact same-directory temporary name uses 128 random bits, a disjoint dot prefix, and owner pid/counter when the normal suffix cannot fit. Publication uses exclusive no-follow creation at mode 0600, ownership/type checks, fsync, final target checks, and contained cleanup only of an entry this call successfully created. A deterministic EEXIST/symlink collision under the compact name raises `STATE_PATH_UNSAFE` with the canonical path and native cause; it neither retries over nor deletes the planted entry. A failed publication over an existing directory retains native EISDIR, leaves the directory and its sentinel intact, removes its own temp, and does not expose a partial target. Final confinement/path/task tests passed. |
| Receipts, embedded runner authority, and producer propagation | **No confirmed new defect.** Rechecked final observer/failsafe, SIGTERM blocking around commit/cleanup, cleanup failure return 86 with structured owned-group proof, and the outer producer's `ProcessCleanupError` handling: verified proof is preserved, raw stdout is not mistaken for an ordinary receipt, cleanup failures remain visible, and scratch evidence is retained on failure. Ordinary probe divergence remains an exit-zero structured result with `passed:false`, which is intentional. |
| Runtime witness runner and D7/F-01 outputs | **No confirmed defect.** Runner on disk and archived script are the same SHA-256 and size. Final D7 witness still emits 209 passing predicates with real enforce/shadow calls and checks rendered guidance and attribution rather than only a boolean summary; F-01 still emits 801 passing predicates over 27 arms. Fresh official nested evidence is bound to final HEAD and passes audit. The witness accurately disclaims host graceful end; that remains a separate installed-host proof `EXT-F05`. |

## 4. Fresh official runtime evidence on final HEAD

All paths below are relative to `docs/review/dsh-parity-remediation-2026-12-17/evidence/runtime-witnesses/`. I observed the freshly emitted files on disk before taking a final integrity snapshot at 08:28:20 local. The receipts record emission on 2026-12-18: F-01 `13:22:38Z`–`13:23:00Z`, D7 `13:23:00Z`–`13:23:02Z`, nested audit generated `13:23:35Z`. These are the post-freeze emissions, not the earlier `10:58Z` `a332` evidence.

| Artifact | SHA-256 | Bytes |
| --- | --- | ---: |
| `receipts/EV-RUNTIME-F01-ARMS.json` | `3f115a2db19dccb5d0cc3ea29f1159589c0384d410191f41387af9a36fd6e5ae` | 405469 |
| `receipts/EV-RUNTIME-D7-CALLS.json` | `f866349518807fb36e0acb202d18c88d589404ea1d89316450ea51c6f75c3084` | 193699 |
| `audit.json` | `4f72ac8eb386089faf6c29d00be6dd2126eed1c30388a737825e79b8d59c847d` | 3384 |
| `raw/f01-arms.trace.json` | `205911300b9b179014dccca3ff388470c01c1d222283390a9f76276e12968d7e` | 395919 |
| `raw/d7-calls.trace.json` | `273682b32a3f14c2950f3264602dc53c8e28b10d68c43db1aa7085867356c3ee` | 117264 |
| `tools/parity_witnesses/runtime_witness_runner.py` (also archived at `archive/scripts/56847a9c3a3e532af0d70fd71197546edf325a2670c92ead6005ca355c98d90e`) | `56847a9c3a3e532af0d70fd71197546edf325a2670c92ead6005ca355c98d90e` | 140493 |

Both receipts are schema version 2, `fresh_deterministic_probe`, replayable, with the exact script/archive identity above. Their baseline reports `head=edf252b…`, source fingerprint `6aded343…/345`, and the frozen hooks manifest SHA-256 `de07243a95790ed87bcb5a8d71532bd9126c3bee4a07db297dcf439405ce8b57`, asserted equal to the manifest baseline. They report `sourceTreeDirtyAtRun:true` with three status entries: those are the excluded untracked report trees outside the fingerprint's included inputs, not tracked source edits. The reported host version was `0.3.0-rc.4`; version CLI reported PACT `v4.9.5 (edfea49920a2)`, harness `0.11.1`, contract `1`.

**F-01 (`EV-RUNTIME-F01-ARMS`).** Observed `predicateCount:801`, `allPredicatesPassed:true`; comparison matched with summary `801 runtime predicates passed; all 27 arms matched pinned-hook expectations`; five evidence rows were present. The raw JSON trace hash and size equal the receipt's `rawArtifacts` entry. The receipt also lists raw F-01 stderr as 71,369 bytes, SHA-256 `7f287c1219871b94934255d22006e09f6105043ccfd391050de850b63e60628d`; I did not separately recompute the two stderr digests.

**D7 (`EV-RUNTIME-D7-CALLS`).** Observed `predicateCount:209`, `allPredicatesPassed:true`; `requiredTurnStopGate:"acceptance_stall_launcher"`; `pinnedStopReasonLength:1265`. Summary: enforce calls 1–2 `__next__`, calls 3–4 `deny` without guidance, calls 5–6 `deny` plus the exact guidance formula; shadow returns `__next__` on all six with the attributed v2 intent shadowed; structured intent/guidance diagnostics and validated origin attribution only, with no claim of host graceful end. Raw D7 trace hash and size equal the receipt's `rawArtifacts` entry. Receipt-listed raw D7 stderr: 8,195 bytes, SHA-256 `70426856d118336a762baeea498f7fa8f27e989d3e6b73369075e2b0593e3fa3` (not separately recomputed).

Independently parsing the fresh raw D7 JSON confirmed the summary against actual emitted results and logs:

- **Enforce scenario:** settings `{mode:"shadow",gates:{acceptance_stall_launcher:"enforce"},enforceGates:[]}`. Returned kinds were `next,next,deny,deny,deny,deny`. Calls 3–4 denied with reason length 1385 and no guidance marker; calls 5–6 denied with reason length 2736 and the `PACT_TURN_STOP_GUIDANCE (gate: acceptance_stall_launcher):` section. Its logs had four warnings total and exactly two actual `pact-dsh: turn_stop_requested` records. Each parsed record had `boundary:"tools/pre-execute"`, `gate:"acceptance_stall_launcher"`, `shadowed:false`, reason length 1265, and hook `acceptance_stall_launcher,bootstrap_gate,worktree_guard,pin_staleness_gate,pin_caps_gate,task_claim_gate`.
- **Shadow scenario:** settings `{mode:"shadow",gates:{acceptance_stall_launcher:"shadow"},enforceGates:[]}`. All six returned strict `__next__`; there was no deny or appended guidance in a returned call. Its logs had eight warnings total and exactly two actual `pact-dsh: turn_stop_requested` records, with the same boundary, hook, gate, and 1265-character reason, but `shadowed:true`.

**Nested audit.** `audit.json` reports `pass:true` / `audit_pass:true`, zero schema errors, `errors:[]`, `manifestErrors:[]`, no warnings, `warningCount:0`, `warningsDispositioned:true`, `receiptsAudited:2` (`EV-RUNTIME-D7-CALLS`, `EV-RUNTIME-F01-ARMS`), both comparisons match, two additive receipts audited, zero owned receipts in this nested pass, and archive verification true. The frozen manifest already binds final HEAD and fingerprint; the clean `python/tests/test_parity_evidence.py` run passed all 160 tests against these fresh files, including final-code/evidence binding checks.

## 5. Commands and results on frozen `edf252b`

All commands ran in the frozen worktree with the final tracked tree clean. Exit status was zero for every final run below; warnings were third-party deprecation notices only.

| Independent run | Command | Observed result |
| --- | --- | --- |
| Runtime JS tests | `node --test adapters/dsh/test/turn_stop.test.js adapters/dsh/test/turn_stopping.test.js adapters/dsh/test/tasks.test.js adapters/dsh/test/state_confinement.test.js adapters/dsh/test/state_paths.test.js` | 85 tests, 85 passed, 0 failed/cancelled/skipped/todo; includes actual pinned acceptance-stall D7 calls 5–6 guidance gate test and installed foreground paths. |
| Turn-stop contract, decoder, engine, directives/decode/engine | `PYTHONPATH="$PWD/python/src" python3 -m pytest -q -p no:cacheprovider python/tests/test_turn_stop_contract.py python/tests/test_turn_stop_decoder.py python/tests/test_turn_stop_engine.py python/tests/test_contract_directives.py python/tests/test_decode.py python/tests/test_engine.py` | 128 passed, 1 third-party warning, 0 failed (1.34 s). |
| Receipts, embedded runner, closure verification | `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$PWD/python/src:$PWD/tools" python3 -m pytest -q -p no:cacheprovider python/tests/test_parity_evidence.py` | 160 passed, 1 third-party warning, 0 failed (153.52 s). |
| Read-only fingerprint | Invoked `parity_evidence.receipts.source_tree_fingerprint(Path('.'))` with `PYTHONDONTWRITEBYTECODE=1` and the frozen Python/tools paths | `6aded3435b3a7a919a82d7d7fc04961e4a7b7df9d664eaa7df958b8dab5619ba`, file count 345. |
| Blank-gate sweep | Read-only Node/Python probes of actual native whitespace predicates, exported sets, actual JS `validateEnvelope`, and Python `Directive.turn_stop`/contract validation | 25 JS trim points, 29 Python `isspace` points, union exactly 30; both reject all 30 at the validator; positive U+200B control accepted by both. |

A pre-freeze run of `test_parity_evidence.py` against the authorized uncommitted candidate had 158 passes and two expected stale frozen-evidence binding failures while receipts still bound older source. It was not a product regression: after final freeze, post-emission binding, and tracked cleanup, the same full module passed 160/160. That transient result is superseded and is not counted as a failure or defect in the final verdict.

## 6. Limitations and documented non-goals

- This was an independent source review plus targeted hermetic tests/probes on final HEAD. I did not regenerate the official witness receipts myself; I inspected their fresh on-disk outputs, independently checked receipt/raw hash and size relationships, independently parsed the raw traces, computed the canonical fingerprint directly, and relied on the passing clean evidence-binding suite and nested audit for archive/binding verification. I did not run the entire repository test corpus; whole-suite execution and final closure consolidation remain the lead's gate.
- Documented limitations are not findings: portability of `ps`, a between-sample orphan interval, absence of a live-host graceful-end proof, and controlled fixture scope are disclosed limits of the runtime witnesses. D7 establishes structured intent, guidance, rendered diagnostics, and validated origin attribution; it does not claim the host gracefully ends itself. `EXT-F05` is the separate installed-host proof.
- The verdict is deliberately bounded to the runtime lane at `edf252b`. It is not evidence for an untested successor HEAD and is not an overall release/closure sign-off. A docs-only defect in another lane was reported to me by the lead; if tracked wording is corrected, runtime confirmation should be limited to verifying that the successor changes documentation/evidence binding only as applicable.
- Report integrity is recorded in the canonical task-234 HANDOFF (actual report SHA-256 and byte length) rather than self-embedded here, which would be circular. This file is the only artifact this lane wrote.
