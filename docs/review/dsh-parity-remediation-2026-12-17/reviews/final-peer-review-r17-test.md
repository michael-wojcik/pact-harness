# Round-17 final independent test peer review — r17-test-reviewer

- **Date (UTC):** 2026-12-18
- **Reviewer / task:** `r17-test-reviewer`; read-only peer review on `task-238` (the earlier teachback gate was accepted by the lead). This report supersedes the reviewer's initial Round-17 report at this excluded path; the initial report's blocking P1 on `a332d471` is retained below as history and is resolved on this HEAD.
- **Final frozen tracked HEAD:** `edf252ba771f74b5df9b145a6425d66821ce175d`, parent `a332d471b72632b86fb6194ff570dbe1eaff770f`
- **Canonical source fingerprint:** `6aded3435b3a7a919a82d7d7fc04961e4a7b7df9d664eaa7df958b8dab5619ba`, 345 files, branch `fix/dsh-parity-remediation-2026-12-16`
- **Commit:** `fix: harden turn-stop origin and receipt delivery reporting`, committed `2026-12-18T08:17:37-05:00`
- **Measured diff `a332d471..edf252ba`:** 16 tracked files, +1801 / −450 lines. Production/test changes: `adapters/dsh/index.js`, `adapters/dsh/lib/decisions.js`, `adapters/dsh/test/turn_stop.test.js`, `python/src/pact_harness/contract/directives.py`, `tools/parity_evidence/receipts.py`, `python/tests/test_{claim_matrix,docs_claims,docs_evidence_ledger,gate_matrix,parity_evidence,turn_stop_contract}.py`; the remaining changes are the Round-17c/d plan, README, DSH documentation and two conformance matrices.

## Verdict

**READY on tracked source and test scope — no blocking or non-blocking source/test defect remains on `edf252ba`.** The prior P1 is fixed, all 512 Node tests pass, and the independently run Python product, contract and receipt suites pass (179/179). The documentation-claim tests pass. Four remaining failures in the independently sampled Python modules are confined to lead-confirmed **intentionally held excluded delivery artifacts** (official manifest/audit inventory and the claims sidecar), not to frozen tracked source; final closure is therefore not certified on `edf252ba`. The lead states this commit will become historical after a docs-only wording correction, so final evidence/closure verification must be performed on its successor HEAD after re-emission and sidecar rebinding.

## Findings

- **No new confirmed P0, P1, P2 or P3 source/test finding on `edf252ba`.**
- **Prior P1 resolved (history):** on frozen `a332d471`, `python/tests/test_gate_matrix.py:942` required a sentence-initial capital `It` absent from the receipt generator's canonical lowercase limitation, and `:947` required 16 F05 boundary predicates although the fresh receipt and Round-17 contract carried 18. On `edf252ba`, `:942` expects the canonical lowercase limitation and `:947` requires `len(boundary_preds) == 18 and all(boundary_preds.values())`. Both fixes are present in tracked source. The final held-artifact failure of that same test is later, at `:964`, after both corrected assertions have run and passed.
- **Held excluded state only (not a source finding):** at the time of the final measurement, lead-confirmed PhaseB/sidecar finalization was intentionally on hold. Official `evidence/manifest.json` and `evidence/audit.json` remained at the earlier generation; their inventory hashes no longer matched the newly emitted runtime/boundary receipts. The excluded claims sidecar also remained pinned to the prior source. The exact reproduced failures are listed in §3; they are freshness guards working as designed and must be rerun after intentional finalization, not edited or waived.

## 1. Independent executions on `edf252ba`

All commands ran from the frozen worktree with `CLAUDE_CONFIG_DIR` unset and isolated `HOME=/tmp/r17-test-review/home`, `PACT_HOME=/tmp/r17-test-review/home/.pact`, `TMPDIR=/tmp/r17-test-review/tmp`, `PYTHONDONTWRITEBYTECODE=1`, worktree `python/src` on `PYTHONPATH`, and `PACT_PLUGIN_ROOT` set to the pinned worktree plugin. Test logs are private scratch under `/tmp/r17-test-review/`.

| Scope | Command (short form) | Result |
| --- | --- | --- |
| Full Node adapter suite | `cd adapters/dsh && node --test test/*.test.js` | **exit 0; 512 tests, 512 pass, 0 fail/cancelled/skipped/todo; 35.0075 s** |
| Changed Python receipt authority + turn-stop contract | `python3 -B -m pytest -q python/tests/test_parity_evidence.py python/tests/test_turn_stop_contract.py` | **exit 0; 179 passed, 1 unrelated Pytest async deprecation warning; 172.58 s** |
| Claim matrix, docs claims and evidence ledger | `python3 -B -m pytest -q python/tests/test_claim_matrix.py python/tests/test_docs_claims.py python/tests/test_docs_evidence_ledger.py` | 74 passed, **1 failed** only because excluded `claims/claim-corrections.json` is held at prior source; 6.53 s |
| Gate matrix | `python3 -B -m pytest -q python/tests/test_gate_matrix.py` | 39 passed, **3 failed** only because held official manifest/audit inventory hashes do not match newly emitted excluded receipts; 0.60 s |

The four Python module runs comprise 296 collected tests: 292 passed and 4 failed against intentionally held excluded artifacts. Their failures are deterministic, not load/timing flakes. I did not claim or independently reproduce the lead's full-suite candidate run (`1505 passed, 1 skipped, 3 expected stale baseline failures`, collected 1509); the full Node run and the 296 Python tests above are this reviewer's direct evidence.

## 2. Test adequacy and truthful assertions on the final diff

### 2.1 Blank-gate contract and cross-language parity
- `python/tests/test_turn_stop_contract.py` pins the explicit frozen 30-code-point blank set, rejects every point individually through `Directive.turn_stop`, `from_dict`, and full envelope decoding, and checks the union string. It separately proves U+200B and U+0001 are nonblank, and proves raw nonblank values (including controls, emoji, 200 code points and mixed strings) survive validation, serialization, wire round-trip and JSON output unchanged.
- `adapters/dsh/test/turn_stop.test.js` mirrors the exact 30-point frozen list, all-point rejection, empty/all-blank cases and nonblank controls, and spawns the Python contract in a real subprocess to compare the code-point list and maximum length. It also tests sanitized attribution rendering and raw attribution separation. These are substantive cross-language assertions, not duplicated constants only.
### 2.2 Enforced-first directive behavior
- New JS tests cover turn-stopping steering, post-execute block feedback and pre-step denial for shadow-then-enforced, enforced-first, all-shadow and off-then-enforced orders. They assert which advisory is rendered/steered, actual warning records, absence of misleading diagnostic/would-have-refused messages, and suppression when the adapter already continued. The production change selects the first enforced block/deny for action and leaves a shadow diagnostic only when no enforced directive exists.
### 2.3 Receipt writer-delivery authority
- The added Python tests exercise the actual embedded runner authority over scripted stdout/writer faults: partial/short/`None`/overlong/boolean/zero counts; partial delivery followed by raw exception; unconfirmed flush; transient pre-touch failures with bounded retry then successful emit; exhausted and false-success paths; checked direct failsafe; full forward with false writer return; exhausted formatting; and ownership-proof propagation. Assertions verify reserved exit 86, no cleanup JSON appended to already-forwarded ordinary output, at-most-once forwarding, `_RUNNER_DELIVERY_UNRECOVERABLE`, restoration of stdout and cleanup flags, and unchanged scratch/ordinary classification. The passing 179-test run includes these new process/reporting tests.
### 2.4 Assertion removal / weakening audit
- No product assertion was relaxed to hide a defect. In `test_gate_matrix.py`, the two stale lines were corrected to the actual stronger count 18 and canonical lowercase sentence; the other changes update Round-17 to Round-17c/d witness/matrix/supersession text and stale-negative controls. The claim-matrix test now fixes the expected F05 predicate count at 18 for current evidence and separately requires 16 only for a non-final historical revision <=18, replacing the previous looser live-bound conditional. `test_docs_evidence_ledger.py` updates only the measured collected-count pin (1477 -> 1509). `test_turn_stop.test.js` is additive for this diff. Docs-claims tests were updated with the plan Revision 20 / Round-17c/d contracts and passed.

## 3. Residual failures are excluded delivery state, not tracked source

Final stable gate run (exit 1, 39 passed / 3 failed, 0.60 s):
- **D7**, `python/tests/test_gate_matrix.py:964`: manifest runtime inventory sha for `runtime-witnesses/receipts/EV-RUNTIME-D7-CALLS.json` retained the prior value `1d310177…`; newly emitted excluded receipt hashes to `f8663495…`.
- **D2**, `python/tests/test_gate_matrix.py:829`: manifest runtime inventory hash for `EV-RUNTIME-F01-ARMS.json` retained `d1084a3a…`; newly emitted excluded receipt hashes to `3f115a2d…`.
- **D8**, `python/tests/test_gate_matrix.py:1083`: manifest additive receipt hash for `EV-BOUND-D08.json` retained old inventory bytes/hash while the on-disk excluded receipt now hashes to `8874bbad…`.
- Claims run, `python/tests/test_claim_matrix.py`: the excluded `docs/review/dsh-parity-remediation-2026-12-17/claims/claim-corrections.json` remained at its prior-source binding; the one sidecar-binding failure is expected while rebinding is intentionally held.

The newly emitted excluded runtime receipts inspected during the run bind `edf252ba…`, canonical fingerprint `6aded343…`, 345 files, with runtime audit passing and D7/F01 comparisons `match` and all 209/801 predicates true; refreshed excluded F05/D08 carry head `edf252ba…`, result `match`, and 18/11 true predicates. These observations explain the inventory drift; they do not replace the required final audited generation. The lead explicitly confirmed the held state and that `edf252ba` will become historical after a docs-only correction. **Required delivery action (evidence/documentation owners, not this reviewer):** emit and audit final evidence on the new frozen successor HEAD, rebind the sidecar, then rerun gate/claims and full closure verification. No tracked, evidence, manifest, aggregate, sidecar or closure file was edited by this reviewer.

## 4. Scope and limitations

- Read-only review of tracked source/tests at `edf252ba`; only this excluded report was written by the reviewer. Evidence files observed changing were changed by their owning agents, not by this review.
- The final Node run and 296 direct Python tests above are independent observations. Other Python modules and the lead's full candidate run are not claimed as independently executed here. This report does not certify official evidence ownership, final audit freshness, sidecar binding, or closure on a successor HEAD.
