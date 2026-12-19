# Round-13 Final Independent Peer Review — Architecture and Contract Coherence

- **Reviewer:** r13-architect-reviewer (fresh independent warm architect reviewer)
- **Date:** 2026-12-17
- **Frozen tracked HEAD:** `ea5596d202df19b1716f4b941fe5fb0749d0d841` (`docs: reconcile Round-13 evidence truth`)
- **Parent:** `d5c1ef2c9133fce93de7c0391ef8f592cd551817` (`test: remove startup race from evidence cleanup fixtures`)
- **Branch:** `fix/dsh-parity-remediation-2026-12-16`
- **Reviewed diff:** `44939602ba77926e36e40c41cbca3a297f8a9c55..ea5596d202df19b1716f4b941fe5fb0749d0d841`
- **Canonical source fingerprint measured from this WT:** `4133210c03790621cac48d72b2b9bfa71761db34c73c71fef28cb04128eadd96`, 345 files
- **Scope:** read-only independent adversarial architecture/contract review of the final Round-13 delta and its documentation truth; no product, test, tracked documentation, official evidence, or closure file was edited. This is the only file written.

## Verdict

**NOT READY — one required P1 fix.** Round-13 is architecturally sound as a test-fixture robustness change: it preserves all production behavior and lands coherent Round-13 truth documentation. However, the tracked final evidence-binding test still asserts the superseded plan revision on its documented final post-emission path. The defect deterministically blocks the required final state; production is unaffected.

| Severity | Count | Required? | Finding |
| --- | ---: | --- | --- |
| P0 | 0 | — | None. |
| P1 | 1 | Yes | F-R13-A-01 — final sidecar branch rejects the documented Revision 15 snapshot. |
| P2 | 0 | — | None confirmed. |
| P3 | 2 | No | Test-only wrapper error-path cleanup; two over-broad wording statements. |

## Required fix

### F-R13-A-01 — P1, blocking, test-side: final sidecar binding path still requires plan revision 14

**Locations** (all under the reviewed worktree):

- `python/tests/test_claim_matrix.py:1045-1055` is the `if final_bound:` branch explicitly commented at line 1046 as `Final post-emission rebind: Revision 15, Round-13 audit run`.
- `python/tests/test_claim_matrix.py:1049` still asserts `payload["plan"] == {"path": "docs/plans/dsh-behavioral-parity-remediation.md", "revision": 14}`.
- This contradicts the same test at `python/tests/test_claim_matrix.py:1006-1007`, which requires the plan title `Revision 15`, and line 1051, which was updated to expect `final-round13-<first 8 sha256 chars>`. It also contradicts the documentation below.
- `docs/plans/dsh-behavioral-parity-remediation.md:1` titles the plan Revision 15; `:955` is the Revision 15 addendum titled Round-13 truth; `:967` requires the supplementary sidecar under plan revision 15 and audit run `final-round13-` plus eight live fingerprint hex characters.
- `docs/platforms/dsh.md:508` declares Round-13 final evidence status; `:514` states the same revision-15/final-round13 sidecar rule; `:551-553` repeats it in the source-of-truth paragraph.
- `python/tests/test_docs_claims.py:694` independently requires that sidecar statement.
- `python/tests/test_claim_matrix.py:1063` retains revision 14 only as historical `(round12, 345)`. That map is for an honestly superseded snapshot and should remain historical; it is not a valid expectation for the final-bound branch.

**Concrete repro (performed read-only, in memory, no files changed):**

1. Import the real `test_claim_matrix` from the reviewed WT with `PYTHONPATH=<WT>/python/src:<WT>/python/tests` and `PYTHONDONTWRITEBYTECODE=1`.
2. The test's own `_final_fingerprint(root)` returns the canonical `4133210c…add96`, 345 files. The freshly emitted excluded F01 receipt and manifest observed on disk were bound to that same current pin and HEAD.
3. Deep-copy the excluded sidecar, which at observation time was still the old revision-11 snapshot pinned to `987cdd6f…`, and update it exactly as the documented final state requires: `plan.revision = 15`; `finalEvidenceAudit.run = "final-round13-4133210c"`; `finalEvidenceAudit.planRevision = 15`; `codeBinding.sourceTreeSha256` and `fileCount` to the live fingerprint; `codeBinding.receiptSha256` to SHA-256 of the actual current F01 receipt bytes; `verifiedAgainstCurrentFingerprint = true`; and `codeBinding.head` from the receipt baseline. Monkeypatch `test_claim_matrix._correction_payload` to return that copy, then call the real `test_claim_corrections_sidecar_binds_frozen_truth_and_final_receipts()`.
4. Result: `AssertionError` at `python/tests/test_claim_matrix.py:1049` — `payload["plan"]` is `{'path': 'docs/plans/dsh-behavioral-parity-remediation.md', 'revision': 15}`, compared to the literal expected revision 14. The observed failing frame was exactly `python/tests/test_claim_matrix.py:1049`.

This is independent of the remaining sidecar field values: **any** sidecar satisfying the documented Revision 15 contract fails that exact dictionary equality. The test would pass its earlier revision check yet fail the final-bound branch it is meant to validate. This is therefore a required tracked-test correction, not a transient official-emission mismatch.

**Required correction:** expect revision 15 at `python/tests/test_claim_matrix.py:1049`. Update the residual Round-12 wording in that test's docstring at `:991-996` and its pre-emission comment at `:1057` to Round 13 so comments match the already-updated heading expectation and audit-run assertion. Keep revision 14 in the historical-snapshot map. Re-run the final-bound path against the final emitted and audited Round-13 artifacts after official emission and the separately authorized sidecar rebind complete.

## Nonblocking P3 observations

### F-R13-A-02 — P3, test-only error-path cleanup: helper can skip group kill after its leader has exited

`python/tests/test_parity_evidence.py:1890-1894`: in `_timeout_starts_after_stubborn_stub_ready.ready_popen`, the `except BaseException` cleanup calls `os.killpg(proc.pid, SIGKILL)` only when `proc.poll() is None`. Readiness failure at line 1885-1886 also raises after the stub parent has already exited (`proc.poll() is not None`). If the failure occurred after the child joined the parent's process group but before both PID files and the first tick became visible, that branch skips killing remaining same-group survivors. This is a low-probability test-failure-path hygiene gap only, not a product defect and not a reason to reject Round 13. Recommended hardening if touching the file: on this owned-group exception path attempt `killpg(proc.pid, SIGKILL)` unconditionally and ignore `ProcessLookupError`, then reap the leader when it is still live. The context manager's owned group is created with a fresh session by the stub launch, so this fallback targets only that disposable group.

### F-R13-A-03 — P3, wording precision: claim that no assertion was weakened is too literal

`docs/plans/dsh-behavioral-parity-remediation.md:959` says no assertion was weakened, while `python/tests/test_parity_evidence.py:1923` widens the elapsed-time upper bound from `< 8.0` to `< 30.0`, and sibling wait margins and the normal-exit timeout are widened. The intended architectural meaning is sound — no semantic cleanup or pass/fail predicate was removed, only wall-clock tolerances were widened to avoid scheduler races — but the sentence is literally inaccurate about assertions. Prefer wording such as “no semantic assertion was removed or relaxed; only wall-clock startup/wait tolerances were widened.” Documentation-only; no code change required by this observation.

## What passes the architectural assessment

### 1. Production behavior preserved

`git diff --name-status 44939602ba77926e36e40c41cbca3a297f8a9c55..HEAD` shows ten tracked paths: README, two conformance matrices, plan, DSH platform guide, and five Python test modules. **No adapater, runtime, hook, worker, CLI, or production Python/JS source file changed.** Round-13 therefore cannot alter production normalization, hook decisions, process ownership, or persisted state. The runtime, receipts-production, receipts-ownership, and frozen contracts remain whatever Round 12 already established; this review makes no new claim that older production behavior is defect-free beyond the frozen baseline accepted for Round 13.

### 2. Test-only wrapper is appropriately scoped

`python/tests/test_parity_evidence.py:1857-1905` adds only a test helper that monkeypatches `subprocess.Popen` within a scoped context. It returns the real process only after parent PID, child PID, and first writer tick exist, and records readiness time. Production `_run_owned_process`, `receipts.py`, and archived runner code are unchanged. The helper is used by exactly three timeout fixtures at `:1916`, `:2040`, and `:2161`. Sibling fixture deadlines were widened at `:1753`, `:1764`, `:1793`, `:1825`, `:1835`, `:1923`, and `:1931-1958`. These are test synchronization/margin changes only and keep real TERM/KILL cleanup and tick-stability assertions.

### 3. Documentation truth is coherent apart from F-R13-A-01

The plan's Revision 15 heading and §24 (`docs/plans/dsh-behavioral-parity-remediation.md:1,955-967`) accurately describe a test-only change, retain prior truth, preserve the external limits and F-TR-01 governance distinction, and avoid claiming a fresh complete Round-13 passing count. Earlier §22/§23 are explicitly marked historical and superseded. README updated its current-proof wording (`README.md:188`, `:272`, `:316-318`); the DSH guide's final-evidence status and sidecar paragraph are Round-13-consistent (`docs/platforms/dsh.md:508-553`). Both conformance matrices and the matching tests moved the current Round-13 wording together. A grep of tracked truth documents found remaining Round-12 references only in the explicitly historical plan sections, not as current proof. The documentation tests passed in the independent run below.

### 4. Commands and observed results

- Frozen identity: `git rev-parse HEAD` returned `ea5596d202df19b1716f4b941fe5fb0749d0d841`; `git diff --name-status 4493960…HEAD` listed only the ten docs/test paths above.
- Targeted Round-13 fixture verification, from the reviewed WT with `PYTHONPATH=<WT>/python/src` and `PYTHONDONTWRITEBYTECODE=1`: the three wrapper-modified tests (`archived_runner_reaps_stubborn_owned_group_members_on_timeout_and_normal_exit`, `unconfirmed_owned_group_death_is_never_masked_and_preserves_producer_scratch`, `producer_owned_process_reaps_stubborn_group_members_on_timeout_and_normal_lingering_exit`) returned **3 passed, 36 deselected, 1 third-party asyncio warning in 5.35s**.
- Broader docs/contract modules run the same way: `tests/test_claim_matrix.py tests/test_docs_claims.py tests/test_docs_evidence_ledger.py tests/test_gate_matrix.py` returned **111 passed, 5 failed in 6.38s**. All five observed failures were in excluded official-artifact freshness checks while emission was in progress: `test_claim_matrix.py:1077` and `:1286` saw the actual F01 receipt already rebound to current `4133210c…` while the excluded sidecar was still old `987cdd6f…`; `test_gate_matrix.py:829`, `:964`, and `:1083` saw manifest inventory hashes not yet matching freshly re-emitted receipt bytes. Those are mid-emission artifact inconsistencies, not production defects and not the basis of this verdict. They must of course be green after the final official emission/audit and sidecar rebind; F-R13-A-01 will remain a deterministic failure at line 1049 even then.
- Environment note for reproducing: the installed editable package points `find_harness_root()` at the primary checkout. Tests must be run with the reviewed WT's `python/src` first on `PYTHONPATH`; without it, results reflect the wrong tree and were discarded.

## Integration recommendation

Apply the one-line Revision-15 expectation at `python/tests/test_claim_matrix.py:1049` (plus the nearby stale docstring/comment wording), then have the owner re-run the final-bound evidence test on the frozen artifacts. The P3 items are optional hygiene and should not be used to expand scope. Once the required fix is landed and the official final artifacts/rebind are complete, this architect review has no remaining production-architecture objection to Round 13. Final readiness still requires the lead's other independent reviewers and final artifact verification.
