# Round-13 final peer review — security / fail-closed remediation delta

**Reviewer:** r13-security-reviewer (independent warm security reviewer, work task #236)  
**Reviewed frozen tracked HEAD:** `ea5596d202df19b1716f4b941fe5fb0749d0d841`  
**Branch:** `fix/dsh-parity-remediation-2026-12-16`  
**Canonical source fingerprint:** `4133210c03790621cac48d72b2b9bfa71761db34c73c71fef28cb04128eadd96`, `fileCount=345`  
**Verdict:** **NOT READY — one required P1 fix.** No P0 finding; two nonblocking observations.

## Scope and method

Read-only adversarial review of the Round-13 final delta from the Round-12-reviewed commit `4493960` to frozen HEAD `ea5596d`, on the worktree at `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16`. I inspected tracked sources and tests directly; in-progress official emission and root closure files were not treated as an oracle. No tracked/product/test/doc file was edited. The only review artifact written is this excluded report.

`git diff --name-status 4493960..HEAD` contains 10 modified files (+390/-383): five documentation/matrix/knowledge files (`README.md`, `docs/conformance/claim-matrix.json`, `docs/conformance/gate-matrix.json`, `docs/plans/dsh-behavioral-parity-remediation.md`, `docs/platforms/dsh.md`) and five test files (`python/tests/test_claim_matrix.py`, `test_docs_claims.py`, `test_docs_evidence_ledger.py`, `test_gate_matrix.py`, `test_parity_evidence.py`). **No production file under `adapters/`, `tools/`, or `python/src/` changed in this delta.** Thus the timeout-fixture synchronization and documentation truth reconciliation do not alter executable consent, process cleanup, argument admission, or other product behavior reviewed in Round 12. The fresh fingerprint computed read-only with `tools.parity_evidence.receipts.source_tree_fingerprint(root)` matched the assigned canonical fingerprint.

## Required fix

### F-R13-SEC-01 — P1: final Round-13 sidecar binding branch asserts superseded plan revision 14

**Location:** `python/tests/test_claim_matrix.py:1045-1051`, specifically line 1049, inside `test_claim_corrections_sidecar_binds_frozen_truth_and_final_receipts`.

```python
if final_bound:
    # Final post-emission rebind: Revision 15, Round-13 audit run, actual
    # receipts and final audit metadata all bind to the exact live source.
    assert binding["receiptSha256"] == actual_f01_sha
    assert payload["plan"] == {"path": "docs/plans/dsh-behavioral-parity-remediation.md", "revision": 14}
    assert binding["verifiedAgainstCurrentFingerprint"] is True
    assert final_audit_run == f"final-round13-{current['sha256'][:8]}"
```

**Why this is a defect.** The branch is the documented final post-emission state: `final_bound` is true when the excluded sidecar's `codeBinding` fingerprint/fileCount equals the live tree (`lines 1040, 1045`). Its own comment and the very next assertion require Round 13, plan Revision 15. The tracked contract is explicit: `docs/plans/dsh-behavioral-parity-remediation.md:967` and `docs/platforms/dsh.md:551-555` state the final sidecar snapshot uses plan revision 15 and audit run `final-round13-` plus the first eight live fingerprint characters; `python/tests/test_docs_claims.py:694` checks that phrase is documented. But line 1049 still requires `payload["plan"]["revision"] == 14`. A truthful Rev-15 sidecar bound to the live tree therefore cannot pass this test. This is not merely stale prose: it is an executable assertion in the only final-bound branch. It blocks the final closure/rebind evidence path and forces either a failing test or a dishonest sidecar. Reported as P1 required fix. The apparent intended change is `revision: 15`; it was not applied because this review is read-only.

**Definitive reproduction (in-memory only; no sidecar or tracked file modified).** Run from the review worktree with `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$PWD/python/src" python3 -`: load `python/tests/test_claim_matrix.py` via `importlib.util.spec_from_file_location`, deep-copy the actual excluded sidecar payload, and model only the documented final rebind in memory:

```python
current = tm._final_fingerprint(root)       # 4133210c…, 345
raw = f01_receipt_path.read_bytes()
payload["plan"] = {"path": "docs/plans/dsh-behavioral-parity-remediation.md", "revision": 15}
payload["codeBinding"].update(sourceTreeSha256=current["sha256"], fileCount=current["fileCount"],
    receiptSha256=hashlib.sha256(raw).hexdigest(), verifiedAgainstCurrentFingerprint=True)
payload["finalEvidenceAudit"]["run"] = "final-round13-" + current["sha256"][:8]
tm._correction_payload = lambda ignored_root: payload
tm.test_claim_corrections_sidecar_binds_frozen_truth_and_final_receipts()
```

The test passes all preceding assertions and deterministically raises at line 1049:

```text
Traceback (most recent call last):
  ...
  File ".../python/tests/test_claim_matrix.py", line 1049, in test_claim_corrections_sidecar_binds_frozen_truth_and_final_receipts
    assert payload["plan"] == {"path": "docs/plans/dsh-behavioral-parity-remediation.md", "revision": 14}
AssertionError
```

The actual in-progress emitted `EV-RUNTIME-F01-ARMS` receipt read at reproduction time was schemaVersion 2, receiptId `EV-RUNTIME-F01-ARMS`, comparison `match`, 801 predicate results all true, baseline source tree matching the live fingerprint/345. The actual excluded sidecar on disk was still the old Round-9 revision-11 snapshot, and the in-progress official files are not used as proof here. The failure is established by tracked line 1049 against the documented Rev-15 final state, independent of those mutable artifacts.

**Required remediation and acceptance:** correct the expected revision to 15 (and refresh stale Round-12 docstring/comment wording nearby if desired). After the authorized final sidecar is rebound on the frozen tree, run this test with the worktree's own `python/src` and require it to pass on the actual Rev-15 snapshot. Do not weaken the strict binding checks or alter evidence to permit revision 14.

## Nonblocking observations (not required fixes)

- **P3 wording drift in the same test:** `python/tests/test_claim_matrix.py:991-999` docstring still describes the final Round-12 snapshot and Round-12 emission, and the pre-emission branch comment at line 1057 says `Before official Round-12 emission and rebind`. These are misleading maintenance comments, not assertions. The executable line 1049 above is the only required correction found. Searches found other Round-12 literals only in intentional historical/superseded wording or negative stale controls.
- **Test-helper hardening opportunity:** `_timeout_starts_after_stubborn_stub_ready` at `python/tests/test_parity_evidence.py:1858` cleans up on an early exception with `os.killpg(proc.pid, signal.SIGKILL)` at line 1893. Numeric-group cleanup assumes the just-started child is a process-group leader. That assumption holds for the three owned-runner/start-new-session callsites wrapped at lines 1916, 2040 and 2161, so this is bounded to test cleanup and is not a demonstrated defect here. If the helper is reused for arbitrary `subprocess.Popen` callers, have it verify or create group leadership before targeting `proc.pid` as a PGID, otherwise a non-leader child's PID is not a group target and cleanup may fail or hit an unrelated reused group. No production process cleanup was changed by Round 13.

## Checks performed and limits

- **Timeout-fixture delta:** inspected the context-manager wrapper and all three callsites (`python/tests/test_parity_evidence.py:1858-1904,1916,2040,2161`). Readiness waits for positive parent/child PIDs and a readable tick before beginning the measured timeout; the wrapper guards early process exit/deadline and kills/waits for the process on exception, restoring `subprocess.Popen` via `monkeypatch.context`. The test margins were widened (`_wait_dead` 15 s; `_wait_for_tick`/`_wait_tick_changes` 30 s; lingering/detached waits 120 s) with bounded upper assertions still present. This is test synchronization, not product timeout relaxation. The five timeout tests covering stubborn group-member reaping, detached writers, unconfirmed group death and producer scratch preservation all passed read-only on the proper worktree path (`5 passed, 1 warning in 7.54s`).
- **Documentation truth:** read the controlling Revision-15 addendum (`docs/plans/dsh-behavioral-parity-remediation.md:955-967`), DSH status (`docs/platforms/dsh.md:508-555`), and the rewritten docs-claims test (`python/tests/test_docs_claims.py:584-852`). The new docs characterize Round 13 as test-only, retain existing external limits and F-TR-01 governance limits instead of upgrading frozen verdicts, and label the owner-reported 39-passed/96-second and six-stress-run results as dated scoped observations rather than official evidence or measured receipt predicates. The sidecar description is the Rev-15/final-round13 contract that line 1049 contradicts.
- **Mid-emission artifact reads are transient, not findings:** an early read-only run of the changed docs/matrix modules reported `3 failed, 80 passed, 1 warning`; all three failures were in `test_gate_matrix.py` fresh-receipt checks reading official artifacts while emission was rewriting them (one traceback at line 1083 was an `EV-BOUND-D08` manifest/receipt SHA mismatch; the other two were fresh runtime/boundary receipt checks). A normal run against the untouched old sidecar also fails pre-emission checks at line 1077 because the in-progress official F01 receipt already fingerprints the new tree. This review does not classify those mutable-artifact race results as tracked defects; rerun all evidence/matrix tests after official emission and the authorized sidecar rebind have settled, and keep F-R13-SEC-01 as the blocking tracked issue.
- **Review boundary:** this was a delta security review on the assigned frozen HEAD, not a new live-host exploit test or a re-audit of every Round-1–12 control. The final emitted/audited receipts, excluded closure, schema/inventory closure and final product counts must be validated by their authorized owners on the final tree; this report makes no claim that in-progress emission is complete or audited. No P0 or additional P1/P2 defect was found in the reviewed Round-13 delta.
