# Round-13 Final Independent Peer Review — Runtime and Supervision Ownership

- **Reviewer:** r13-runtime-reviewer (fresh independent read-only warm reviewer)
- **Date:** 2026-12-17 (America/New_York)
- **Frozen tracked HEAD:** `ea5596d202df19b1716f4b941fe5fb0749d0d841`
- **Canonical fingerprint:** `4133210c03790621cac48d72b2b9bfa71761db34c73c71fef28cb04128eadd96`, 345 files
- **Branch / worktree:** `fix/dsh-parity-remediation-2026-12-16` / `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16`
- **Reviewed delta:** `44939602ba77926e36e40c41cbca3a297f8a9c55..ea5596d202df19b1716f4b941fe5fb0749d0d841` (r12-reviewed HEAD to Round-13 final frozen HEAD)

## Verdict

**NOT CLEAR for finalization: one confirmed P1 defect requires correction in the tracked docs-truth verification test.** The runtime production delta is clean: no adapter, worker, supervisor, evidence emission, or other production source changed. The blocking finding is not a runtime-supervision regression; it is a stale Revision-14 expectation in `test_claim_matrix.py` that rejects the truthful Revision-15 final evidence sidecar the Round-13 plan promises. Three nonblocking observations are recorded separately below.

## Required finding

### F-R13-01 — P1 — Final-bound sidecar test contradicts Revision 15

**Locations:** `python/tests/test_claim_matrix.py:1045-1055` (defect at line 1049), with related stale Round-12 text at lines 991–996 and 1057–1060 and an incomplete historical revision table at line 1063.

**Facts on frozen HEAD:**

- The plan title is already **Revision 15** (`docs/plans/dsh-behavioral-parity-remediation.md:955`) and the same test asserts that title at `python/tests/test_claim_matrix.py:1006-1008`.
- The final branch is entered when `codeBinding.(sourceTreeSha256,fileCount)` equals the current fingerprint (`test_claim_matrix.py:1040,1045`). Its own comment says “Final post-emission rebind: Revision 15, Round-13 audit run” (lines 1046–1047), and lines 1051/1053–1055 correctly require the Round-13 audit run and live binding.
- Nevertheless line 1049 requires `payload["plan"] == {"path": "docs/plans/dsh-behavioral-parity-remediation.md", "revision": 14}`. A truthful final Revision-15 sidecar therefore fails the final branch.
- The non-final branch also cannot accept Revision 15: `historical_round` at line 1063 ends at `14: ("round12", 345)` and lacks 15, so `historical_round.get(15)` is `None` and line 1064 raises. A pinned current Revision-15 sidecar fails at 1049; a superseded pinned Revision-15 sidecar fails at 1064.
- The plan's closing contract explicitly defines the supplementary final sidecar as plan revision 15 with audit run `final-round13-<first 8 fingerprint chars>` (`docs/plans/dsh-behavioral-parity-remediation.md:965-967`). The implementation test and the plan therefore cannot both be satisfied.

**Independent dynamic reproduction (no file changes):** Imported the frozen test module from the worktree with `PYTHONPATH=<worktree>/python/src` and bytecode disabled. Read the actual official `EV-RUNTIME-F01-ARMS` receipt (baseline pin `4133210c...`, 345 files, `comparison.result == "match"`). Deep-copied the excluded claims payload in memory and applied only the truthful post-emission rebind: plan revision 15; `codeBinding` bound to fingerprint `4133210c...`, 345 files, and the actual receipt SHA-256; `verifiedAgainstCurrentFingerprint=True`; audit run `final-round13-4133210c`. Monkeypatched only `_correction_payload` in that process to return the deep copy, then invoked the real test function. The result was:

```text
AssertionError at python/tests/test_claim_matrix.py:1049
assert payload["plan"] == {"path": "docs/plans/dsh-behavioral-parity-remediation.md", "revision": 14}
```

At review time the excluded sidecar was still the previously authorized historical snapshot (plan revision 11, audit run `final-round9-987cdd6f`), while the official F01 receipt already matched the live frozen fingerprint. That explains why the defect is dormant before the final rebind; it does not remove it. No tracked or excluded file was modified by this reproduction.

**Impact:** This is a tracked conformance/closure check, not merely a spelling issue. Once the final evidence is emitted and its sidecar is truthfully rebound to Revision 15, the final-bound acceptance branch deterministically fails. Keeping or misreporting the sidecar as Revision 14 to satisfy the test would contradict the plan and the stated final provenance.

**Required correction:** Change the final-bound expectation to Revision 15, update the test docstring/else comments from Round 12 to the final Round-13 contract, and update the historical-revision handling so a superseded Revision-15 snapshot is either explicitly recognized with its correct Round-13 identity or rejected for a clear intentional reason. Add a regression check for the Revision-15 final branch (or an equivalent in-memory payload case) so the test is exercised with the final metadata shape before rebind. Then rerun the docs-truth/claim-matrix checks after official evidence and sidecar rebind. No production code change is warranted by this finding.

## Nonblocking observations (not required runtime fixes)

### OBS-R13-01 — P3 — Associated stale Round-12 test commentary

`python/tests/test_claim_matrix.py:991-996` still describes the sidecar as the final Round-12 snapshot and lines 1057–1060 still say “Before official Round-12 emission” and cite Round-9/Round-10 examples. This is documentation drift inside the same function as F-R13-01; fix it in the same docs-truth patch rather than tracking it as an independent blocker.

### OBS-R13-02 — P3 — Test-only readiness wrapper timeout exceeds its stub parent's lifetime

`python/tests/test_parity_evidence.py:1858,1874,1887` allows `startup_timeout=90.0` seconds for two fresh interpreters and the first writer tick, but the unchanged stubborn parent stub (`python/tests/test_parity_evidence.py:1737-1744`) writes its child then only sleeps about 60 seconds. Under pathological CPU starvation exceeding that natural parent lifetime, the parent can exit before readiness is observed. The wrapper then raises “stub parent exited…” (lines 1885–1886); its exception cleanup only calls `killpg` when `proc.poll() is None` (lines 1890–1899), so an already-exited parent is not cleaned up by that branch, and any child pid already written relies on the outer fixture cleanup. Alternatively, if readiness files exist but the parent has just exited, returning the reaped process can make the timeout assertions fail. This is test-fixture robustness, not production supervision: production code is not patched, all three timeout fixtures are wrapped, and the targeted fixtures passed independently (3 passed, 1 warning in 6.26 s). It is nonblocking because it requires extreme scheduling delay beyond the stub's lifetime and affects only test cleanup/diagnostics; it does not establish a runtime or receipt defect. A follow-up could keep the stub parent alive longer than the wrapper bound or make cleanup target the recorded child process group even after the parent has exited.

### OBS-R13-03 — P3 — Plan wording overstates the Round-13 file scope

`docs/plans/dsh-behavioral-parity-remediation.md:957,967` says Round 13 changes only owned evidence-test fixture readiness/timing in `python/tests/test_parity_evidence.py`. The final delta also updates the four docs-truth test modules (`test_claim_matrix.py`, `test_docs_claims.py`, `test_docs_evidence_ledger.py`, `test_gate_matrix.py`) and five tracked documentation/truth files. The substantive claim is accurate if read as “changes only the owned evidence-fixture tests, with no runtime production change”; the literal “only … in test_parity_evidence.py” is imprecise. Clarify the wording while fixing F-R13-01. Nonblocking precision issue, not evidence of a product behavior change.

## Scope verification and positive findings

**Tracked delta.** `git diff --name-status 4493960..HEAD` lists exactly ten paths: `README.md`, `docs/conformance/claim-matrix.json`, `docs/conformance/gate-matrix.json`, `docs/plans/dsh-behavioral-parity-remediation.md`, `docs/platforms/dsh.md`, and the five Python test modules named above. There are no edits under adapters, runtime, tools/parity_evidence, or tools/parity_witnesses. `git status --short -uno` was empty at the frozen HEAD throughout source inspection.

**Runtime-supervision truth preserved in this delta.** The Round-13 `test_parity_evidence.py` changes are confined to evidence-test fixture synchronization and wait margins. `_timeout_starts_after_stubborn_stub_ready` wraps only the test-side `subprocess.Popen` call under `monkeypatch.context()` and returns the real process once parent/child/tick readiness has been observed; it does not modify production timeout, signal, group-reaping, or receipt code. The unchanged production semantics described in §24 — scoped fresh owned process group, verified-root anchor requirements, refusal to signal unverified numeric PGIDs, forced fallback limitations, and dedicated cleanup-failure outcome — therefore remain the r12-reviewed behavior. No runtime production regression was found attributable to this delta.

**Independent read-only checks.** All Python checks were run against the worktree with `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=<worktree>/python/src` (explicit source-path precedence was necessary because the installed editable package otherwise resolves to the main checkout). The three rewritten stubborn-group/timeout/lingering fixture tests in `python/tests/test_parity_evidence.py` passed: `3 passed, 1 warning in 6.26s`. Temporary pytest data was removed and no `stubborn_parent.py` or `stubborn_writer.py` process remained. The rewritten docs claims test and the docs evidence-ledger test passed against the frozen docs. Other docs tests that read excluded official artifacts were being affected by the concurrently progressing official emission (the excluded sidecar was still historical while the official F01 receipt already matched current HEAD); those transient excluded-artifact mismatches are not reported as tracked-source defects and excluded artifacts/root closure were not used as an oracle.

**Boundary.** This was a read-only review. No tracked product, tests, documentation, official evidence, runtime artifact, excluded aggregate, or git state was changed. The only written deliverable is this excluded report. The confirmed P1 is in the tracked docs-truth test and must be fixed before claiming a clean final Round-13 closure.
