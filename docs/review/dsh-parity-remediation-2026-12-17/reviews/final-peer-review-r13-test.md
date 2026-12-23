# Round-13 Independent Final Test and Truth Peer Review

**Reviewer:** `r13-test-reviewer` (fresh independent warm reviewer, test/truth lane)
**Verdict:** **NOT READY — 1 P1 and 1 P2 require correction before final closure sign-off.** No P0 was found.

## Frozen review target and scope

- Tracked HEAD: `ea5596d202df19b1716f4b941fe5fb0749d0d841` (`ea5596d`, branch `fix/dsh-parity-remediation-2026-12-16`), parent `d5c1ef2`, compared with `origin/main` `949ea177` and Round-12 reviewed HEAD `44939602ba77926e36e40c41cbca3a297f8a9c55`.
- Worktree: `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16`.
- Canonical source fingerprint recomputed from a private tracked-path snapshot: `4133210c03790621cac48d72b2b9bfa71761db34c73c71fef28cb04128eadd96`, 345 files. `git status --porcelain --untracked-files=no` remained empty; HEAD remained `ea5596d` after the read-only worktree run.
- Scope: test coverage, fixture soundness, collection census, truth-test assertions, and the final test/docs delta, with particular attention to `python/tests/test_parity_evidence.py` and the Round-13 documentation/test updates. Excluded generated evidence, the root closure report and official artifacts in progress were not treated as an oracle. This review does not re-litigate the Round-12 product review.

## Required findings

### F-TR-R13-01 — P1: the final-bound truth test rejects the controlling plan revision (14 instead of 15)

**Location:** `python/tests/test_claim_matrix.py:1045-1051`, specifically line 1049 in `test_claim_corrections_sidecar_binds_frozen_truth_and_final_receipts`.

The `if final_bound:` branch is explicitly the post-emission Round-13 branch: its own comment at lines 1046-1047 says “Final post-emission rebind: Revision 15, Round-13 audit run, actual receipts and final audit metadata all bind to the exact live source.” Yet line 1049 asserts:

```python
assert payload["plan"] == {"path": "docs/plans/dsh-behavioral-parity-remediation.md", "revision": 14}
```

The controlling plan heading is Revision 15 (`docs/plans/dsh-behavioral-parity-remediation.md:1`, §24 at line 955); the same plan states at lines 967/643 that the properly rebound sidecar is under plan revision 15. `docs/platforms/dsh.md:512` likewise describes the Round-13 sidecar under plan revision 15. A truthful final rebind therefore enters the final branch and deterministically fails the hardcoded revision-14 expectation. This is a latent tracked-test defect, not a complaint about the presently stale excluded sidecar.

**Reproduction (private `/tmp/r13-test-reviewer/snap` only):** the snapshot originally reproduced the canonical fingerprint. I backed up its excluded sidecar and rebound only the scratch copy: `plan.revision=15`; `codeBinding.sourceTreeSha256=4133210c…`, `fileCount=345`, `receiptSha256=8f37118e1d6803eecde05ce6db39e2fb5446f20af88a1c01314342d985b0c850`, `verifiedAgainstCurrentFingerprint=true`; `finalEvidenceAudit.planRevision=15`, `run=final-round13-4133210c`, canonical source SHA. Running from the snapshot's `python` directory:

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/tmp/r13-test-reviewer/snap/python/src:/tmp/r13-test-reviewer/snap \
  python3 -m pytest -q -p no:cacheprovider \
  tests/test_claim_matrix.py::test_claim_corrections_sidecar_binds_frozen_truth_and_final_receipts
```

Result: **1 failed in 0.25s** at `tests/test_claim_matrix.py:1049`, `AssertionError: assert {'path': 'docs/plans/dsh-behavioral-parity-remediation.md', 'revision': 15} == … 'revision': 14`. Running the complete `tests/test_claim_matrix.py` against the minimally rebound copy gave **32 passed, 1 failed**, including a passing `test_stale_receipt_or_code_hash_cannot_keep_eligibility`; the only observed failure was this assertion.

**Impact:** once official emission completes and the authorized owner performs the truthful final sidecar rebind, the final-bound truth test cannot pass on the correct Revision-15 metadata. It blocks a green truth suite/final closure gate. Keeping the sidecar historical is not a valid workaround: with current canonical F01 receipts, the non-final branch's stale-binding checks require the actual official pin to differ from live source and also reject the stale sidecar elsewhere. The scratch rebind is a minimal branch witness, not a full re-creation of every final audit artifact; the wrong equality at line 1049 is nevertheless direct and deterministic.

**Required correction:** change the final-bound expected revision to **15**. Prefer deriving the expected current revision from a single authoritative constant/plan heading so this does not recur each revision. While touching the test, update stale Round-12/Round-9 comments at lines 1057-1060 and 1129-1132 so reviewers are not told the final branch is something else. Re-run the sidecar/rebind truth tests after the official rebind.

### F-TR-R13-02 — P2: tracked truth claims no assertion or pass criterion changed, but the test upper timing bound was widened from 8s to 30s

**Locations:** `docs/plans/dsh-behavioral-parity-remediation.md:959`; enforced as a literal truth phrase at `python/tests/test_docs_claims.py:623`; contradicted by the actual Round-13 diff in `python/tests/test_parity_evidence.py`.

The plan says: “These are test-fixture synchronization and margin corrections only; no assertion was weakened and no production timeout, retry, cleanup or pass criterion changed.” The tracked diff from `44939602…` to `ea5596d` proves otherwise:

- `test_archived_runner_reaps_stubborn_owned_group_members_on_timeout_and_normal_exit` changed `assert 1.0 <= elapsed < 8.0` (old line 1871) to `assert 1.0 <= elapsed < 30.0` at `python/tests/test_parity_evidence.py:1923`. The elapsed measurement now starts after stub readiness, which is a legitimate synchronization change, but the accepted upper elapsed window was also widened by 22 seconds. That is a weakened timing assertion and a changed test pass criterion.
- `test_producer_owned_process_reaps_stubborn_group_members_on_timeout_and_normal_lingering_exit` changed its production-call budget for the normal lingering case from `timeout=10.0` to `timeout=120.0` at `python/tests/test_parity_evidence.py:2172` (and similarly the archived runner's lingering call at line 1929 and normal-exit call at line 1986, previously 10.0 and 15.0 respectively). The embedded stub-script deadlines also increased from 5s/10s to 60s.
- The unconfirmed-cleanup test added a new bound, `assert 0.5 <= elapsed < 30.0` at `python/tests/test_parity_evidence.py:2047` (the timeout itself remains 0.5s).
- Production source/defaults are indeed unchanged; these are test-invoked timeout budgets and test-only assertion margins. That narrower, accurate statement should replace the unqualified claim that no assertion or production timeout changed.

`test_docs_claims.py:623` currently hardcodes the false sentence among the required strings in `check("plan current", …)`. Consequently the current truth test is green because it enforces the inaccurate wording, not because the wording is true. This is misleading governance/test documentation and should be corrected; the broad assertions at plan line 967 are also in tension with the hardcoded revision-14 truth test identified above.

**Required correction:** amend §24 line 959 together with `test_docs_claims.py:623`. State precisely that Round 13 synchronizes readiness and widens test timing margins/timeouts, including the weakening of the elapsed upper bounds 8s→30s (and the new 30s upper bound), while production code/defaults and runtime predicates are untouched. Do not simply delete the sentence from the test while leaving the inaccurate plan unchanged. Re-run `test_docs_claims.py` and the relevant truth checks after editing both.

## Verified scope, preserved behavior and test adequacy

- **Tracked final delta is test/docs-only.** Ten tracked paths changed versus Round-12: `README.md`, `docs/plans/dsh-behavioral-parity-remediation.md`, `docs/platforms/dsh.md`, `docs/conformance/claim-matrix.json`, `docs/conformance/gate-matrix.json`, and five Python test files (`test_claim_matrix.py`, `test_docs_claims.py`, `test_docs_evidence_ledger.py`, `test_gate_matrix.py`, `test_parity_evidence.py`). No product/runtime source changed.
- **Evidence-fixture suite passes on the real frozen worktree.** From `WT/python`, with `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=$WT/python/src:$WT python3 -m pytest -q -p no:cacheprovider tests/test_parity_evidence.py`: **39 passed, 1 warning in 90.86s (0:01:30), exit 0**. The warning is the pre-existing pytest-asyncio configuration deprecation. This matches the plan's dated 39-test owner count; the run was read-only and wrote no tracked file.
- **Readiness wrapper is functionally reasonable.** `_timeout_starts_after_stubborn_stub_ready(monkeypatch, pid_path, tick_path, parent_pid_path, *, startup_timeout=90.0)` at `python/tests/test_parity_evidence.py:1857-1907` wraps real `Popen` once, waits until parent PID, child PID, and a positive writer tick exist, stamps readiness, and lets the production timeout begin after startup. It guards early process exit/timeout and attempts process-group cleanup on setup errors; `monkeypatch.context()` restores `subprocess.Popen`. It is used by the three intended timeout fixtures (archived runner reap, unconfirmed ownership probe, producer-owned reap). The default and explicit sibling waits are consistent with the plan's 15s/30s/120s list. I found no functional blocker in this wrapper, only the undisclosed assertion relaxation above.
- **Census remains exact.** Hermetic `--collect-only` on the private canonical snapshot collected **1358 tests**, matching `P8_COLLECTED = 1358` in `python/tests/test_docs_evidence_ledger.py:103`; Round 13 changes only that pin's comment. No test was deleted in the tracked delta.
- **Round-13 doc/matrix updates are mechanical.** `claim-matrix.json` has three changed string leaves; `gate-matrix.json` has nine changed string leaves, each +176 characters in the observed diff, all moving current-proof/supersession wording to Round 13. No JSON keys were added/removed. `test_gate_matrix.py` updates the corresponding Round-13 expected/stale strings and `test_claim_matrix.py` includes comment updates; the substantive defects are the two above. The rewritten `docs-claims` function still asserts the eligibility/audit-limit separation, stale-generation exclusions, scope limits and required wording, but it also embeds the inaccurate phrase in F-TR-R13-02.

## Focused truth-test observations

On the initial canonical private snapshot, a focused run of `test_docs_claims.py`, `test_gate_matrix.py`, `test_claim_matrix.py`, and `test_docs_evidence_ledger.py` produced **110 passed, 6 failed**. Each failure was accounted for, rather than treated as a product regression:

- `t07` doctor check failed only because the synthetic snapshot `.git` has no reachable commit; the same test passed on the original worktree (`1 passed in 1.67s`).
- Gate/claim checks that compare the *excluded* current sidecar/receipt binding saw the expected transitional emission mismatch: official F01 receipts had already advanced to the canonical Round-13 source while the excluded sidecar was still the older Round-9 snapshot. These are not findings against frozen tracked code.
- Two claim-matrix failures from that excluded mismatch disappear after the scratch rebind; the one remaining failure is the real tracked-test defect F-TR-R13-01 at line 1049.

Official/excluded state observed only as context during this review: F01 receipt `EV-RUNTIME-F01-ARMS.json` was match/801 predicates with baseline `4133210c…`/345; boundary F05 (16 predicates) and D08 (11) matched; some other official emissions were still absent/in progress and the claims sidecar remained Rev-11/Round-9. Official emission and excluded closure artifacts are not oracle and were not modified. Absence or lag of those generated artifacts at review time is not counted as a defect.

## Nonblocking observations (P3/advisory)

- **Truth-test negative controls are weaker than their presentation suggests.** In `python/tests/test_docs_claims.py:818-848`, several mutation checks only run Python `str.replace(...)` on in-memory prose and assert that the new substring appears and the old one disappears. These confirm string-editing tautologies rather than exercising a validator on an intentionally bad document. The explicit `forbidden` scans (lines 813-816) still guard listed overclaims, so this is not a release blocker; if that function is revised again, prefer negative controls against the actual check helper/predicate so regressions in detection are meaningful. Lines 676 and 678 also repeat the same retained-limits sentence; harmless redundancy.
- **The new 30s upper bounds are generous but not inherently incorrect.** Given documented CPU contention, widening test-only margins can be defensible. The required issue is truthful disclosure and matching truth assertion, not that a 30s bound must be rejected.

## Limits

This was a read-only independent review with private `/tmp` scratch only. I did not write tracked files, official evidence, excluded closure aggregates, or commits. The actual-worktree execution was the 39-test evidence-fixture module and the focused doctor test; broader truth tests were exercised on the canonical private snapshot, so the official post-emission final-bound truth state is not available yet. The scratch rebind validates the branch logic and failure at line 1049 but is not represented as a complete official audit/report rebind. No claim is made that every Python suite is green at closure; on the contrary the two required corrections above remain outstanding.
