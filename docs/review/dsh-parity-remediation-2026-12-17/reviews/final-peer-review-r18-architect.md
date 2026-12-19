# Round-18 Final Verify-Only Peer Review — Architecture and Contract

**Reviewer:** `r17-architect-reviewer` (read-only Round-18 remediation verification)
**Date:** 2026-12-18 (America/New_York)
**Task:** `task-240`, Round-18 reopened verify-only review
**Scope:** Verify the two P3 findings from the Round-17 final architect report and check the documentation/test-only correction commit for contract or truth regressions.

## 1. Frozen target and independent state checks

| Field | Verified value |
|---|---|
| Worktree | `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16` |
| Branch | `fix/dsh-parity-remediation-2026-12-16` |
| Frozen HEAD | `5dbdd85e92a553ff08c8b4ce3ec0311ca9b068f3` |
| Parent | `edf252ba771f74b5df9b145a6425d66821ce175d` |
| Commit | `docs: reconcile Round-18 delivery observer truth` |
| Canonical fingerprint | `921f6de7eeb849d9c6724b06b3bb6060346088ab45f28971d0d4bdfed6443c46`, 345 tracked files |
| Tracked status | Clean. `git status --porcelain=v1` listed only excluded closure markdown/JSON and the excluded review directory as untracked. |

I independently recomputed the canonical fingerprint with `tools.parity_evidence.receipts.source_tree_fingerprint(Path('.'))`; it matched the lead-declared fingerprint and file count. I made no tracked edits, no commits, and no evidence, aggregate, sidecar, other-report, or closure changes.

The commit touches **eight** tracked files, not nine as the dispatch narrative estimated (`git diff --stat edf252ba..HEAD`):

- `README.md` (+5/-5)
- `docs/conformance/claim-matrix.json` (+3/-3)
- `docs/conformance/gate-matrix.json` (+9/-9)
- `docs/plans/dsh-behavioral-parity-remediation.md` (+43/-33)
- `docs/platforms/dsh.md` (+47/-43)
- `python/tests/test_claim_matrix.py` (+13/-12)
- `python/tests/test_docs_claims.py` (+242/-150)
- `python/tests/test_gate_matrix.py` (+25/-25)

Total: 387 insertions, 280 deletions. `git diff --name-only edf252ba..HEAD -- adapters tools python/src` is empty: no JS/Python product source, embedded runner, or evidence-tooling code changed. `git diff --check edf252ba..HEAD` exits 0.

## 2. Verdict and sign-off state

**CLEAN / ACCEPT for the architecture and contract content of the Round-18 documentation-only remediation.**

- **R17-ARCH-FINAL-01: RESOLVED.** Current controlling observer documentation accurately distinguishes pre-attachment in-memory staging/serialization, active Python-level text-seam observation by character count rather than byte count, completed confirmed delivery never being retried, and bounded retry only while untouched with zero forwarded characters and no ambiguity. The earlier wording is explicitly withdrawn rather than silently coexisting.
- **R17-ARCH-FINAL-02: RESOLVED.** The obsolete duplicate turn-stop gate paragraph is removed from the DSH platform page. The canonical paragraph is retained, with later policy/origin sections remaining distinct and coherent.
- **New contract/runtime regressions:** none found.
- **P0/P1/P2 findings:** none.
- **Residual editorial P3:** one internal-source wording residual is disclosed in §5. It predates this commit, is in explicitly unchanged product source, and does not contradict the corrected public docs about actual behavior. It is non-blocking for acceptance of this documentation-only correction, but is surfaced so a zero-residual policy can explicitly waive or disposition it.

## 3. Checklist for R17-ARCH-FINAL-01 — observer truth

### RESOLVED — lifecycle and serialization before attachment

Current public documentation states that payload serialization and the literal cleanup failsafe are bounded in memory **before attaching** the observer, and that the observer wraps only the active Python-level stdout text seam. This matches `tools/parity_evidence/receipts.py`: `_serialize_runner_payload` at lines 1556–1558 performs `json.dumps(payload)` to text; `_emit_cleanup_runner_payload` stages the payload/formatter at lines 1632–1657 before attaching `_RunnerDeliveryObserver` at lines 1663–1665; the literal cleanup fallback is predeclared around line 1495; `_main_exit_code` stages the ordinary candidate and attaches its observer around lines 1813–1815. No serialization retry is represented as occurring after positive forwarding or inside a confirmed-delivery condition.

### RESOLVED — characters, not bytes; bounded scope

`docs/plans/dsh-behavioral-parity-remediation.md:1055` (Revision 21 §30, controlling), `docs/platforms/dsh.md:678–702`, and `README.md` state that the observer counts Python `str` characters against the staged text length, not bytes, and that coincidence with UTF-8 byte counts is limited to the active ASCII-escaped JSON payload. The matrices carry the same corrected text. This matches `_RunnerDeliveryObserver.write`, `flush`, `confirmed`, and `touched` at `receipts.py:1497–1554` together with `_write_runner_text` at `receipts.py:1577–1588`: the text writer returns/records Python string lengths, strict `type(written) is int` checks are enforced, and confirmation uses exact character counts. The documents explicitly limit this to the active Python-level stdout seam and disclaim arbitrary Unicode/native-stream generalization.

### RESOLVED — confirmed complete delivery is never retried

The documents state that complete confirmed delivery returns immediately and is never retried. `receipts.py:1549–1553` requires a non-ambiguous observer, at least one write, exact full length, and a clean unambiguous flush; the cleanup loop around lines 1666–1690 returns success on confirmed delivery, and the ordinary commit loop around lines 1813–1840 breaks on confirmed delivery. No retry path follows a confirmed return.

### RESOLVED — retries only while untouched, zero-forward, unambiguous

The controlling plan and platform page state that after attachment retries occur only while the observer reports the stream untouched with zero characters forwarded and no ambiguity; only a rejected write returning strict integer zero can leave it retryable. Exception, non-integer, `None`, out-of-range or short positive counts, and non-`None` flush results are ambiguous and suppress further writes. This matches `_RunnerDeliveryObserver.write`/`flush` (`receipts.py:1516–1548`): `write_calls` increments on entry, any exception or malformed count marks `ambiguous`, positive short counts mark `ambiguous`, and a non-`None` flush result marks `ambiguous`. `touched()` is true for any positive forwarded count or ambiguity. Both delivery loops call `touched()` before retrying or attempting cleanup append. A false-success writer seam with no observer confirmation while untouched breaks to the single checked direct cleanup failsafe or fails the ordinary commit (`receipts.py:1680–1686` and the corresponding ordinary branch); does not loop on that success.

### RESOLVED — failure classification, exit 86, and non-guarantees

The documents accurately state that once any positive character count is forwarded or an attempt is ambiguous, cleanup append is suppressed and cleanup failure is reported at reserved exit 86; partial/ambiguous ordinary delivery raises `delivery_error` (`ProcessCleanupError`) mapped to exit 86 without a cleanup suffix, even with complete-looking characters; partial cleanup JSON may remain as a prefix and still exits 86. They also state that serialization/failsafe work is bounded in memory, bounded retry exhaustion fails closed, and the observer is not transactional and gives no exactly-once guarantee on a broken stream. These statements agree with the writer/observer branches at `receipts.py:1516–1554`, cleanup reporting at `receipts.py:1632–1690`, ordinary commit classification at `receipts.py:1813–1844`, and exit mapping in `_main_exit_code`/`_report_cleanup_failure`. The explicit exclusions and limits — direct FD, pre-bound native or external writes, SIGKILL, `os._exit`, native crash, hard termination, arbitrary Unicode/native streams — are consistent with the observed seam scope and are documented limits, not defects.

### RESOLVED — current truth replaced superseded claims

`docs/plans/dsh-behavioral-parity-remediation.md:1037`, `:1043`, and `:1055` mark the earlier Revision 20 observer lifecycle/byte wording as historical and withdrawn, while stating Round-18 changed documentation only. `test_docs_claims.py` splits the controlling Revision 21 section from historical §27–§29 and checks both positive correct statements and negative stale-wording controls. My grep and source reading found the withdrawn observer wording only in historical/withdrawn context, never as current plan, platform, README, matrix, or test truth.

## 4. Checklist for R17-ARCH-FINAL-02 — obsolete duplicate gate paragraph

### RESOLVED — duplicate removed, canonical paragraph retained

`docs/platforms/dsh.md:452–472` contains one canonical turn-stop gate paragraph. The Round-18 diff removes the obsolete duplicate block that previously followed it (old lines 472–483); the new file proceeds at line 474 to the distinct origin/block policy discussion. The retained paragraph matches actual JS/Python source unchanged since accepted `edf252ba`: optional additive gate only on validated v2 `turn_stop`; absent/null legacy remains wire-valid but unattributed with no authority, guidance, or suppression; present gate must be a nonblank string of at most 200 Unicode code points under the shared 30-code-point blank set; raw gate is preserved for policy/provenance while emitted diagnostics are separately sanitized/bounded; `turnStopOf` returns only continue:false, stopReason, gate string-or-null; attribution comes only from the validated stop's own gate; the Python decoder/fold stamps the actual emitter/winner; v1 bytes unchanged and older strict readers fail closed without a handshake. Lines 474 onward remain consistent with the accepted enforced-first block/refusal and independent per-origin turn-stopping behavior. No duplicate or conflicting current gate paragraph was found.

## 5. Residual P3 editorial observation (pre-existing, unchanged product source)

**R18-ARCH-EDIT-01 — P3, non-blocking internal comment terminology.** `tools/parity_evidence/receipts.py:1498` says the observer accounts for “bytes handed to the active text stdout”; `:1636` says “zero observed bytes”; `:1681` says “no forwarded bytes”; and `:1844` says “zero forwarded bytes”. The observable behavior and corrected public docs are character-count based for Python `str` on the active text seam; the docstring at `:1500` itself correctly says “Python-level stdout writes.” The comments are stale terminology from before the docs-only correction and are not executable behavior. Because the frozen docs-only commit intentionally does not modify product source, I did not edit them. Recommended future cleanup: replace those four “bytes” references with “characters”/“text units” in a separately authorized code commit. This is not a regression introduced by Round-18 and not a P0–P2 issue; it is recorded for explicit zero-residual disposition.

## 6. Documentation, matrices, tests, and truth-label checks

### Matrix and docs review

Structured comparison of `gate-matrix.json` and `claim-matrix.json` between `edf252ba` and HEAD found only string changes in existing fields. No row mode, parity verdict, eligibility flag, promotion blocker count, or witness count changed. Gate-matrix changes: row 0 sideEffects[1] and witness[0]; row 5 witness[2]; row 11 promotion.blockedBy[0] and witness[0]; row 12 promotion.blockedBy[0..1] and witness[0..1]. Claim-matrix changes: `control.tool.veto.honestLimit`, `control.turn.block.honestLimit`, `event.agent.stop.honestLimit`. Changes update current-generation labels to Round-18 and observer wording; prior generations are labeled superseded historical evidence. No final aggregate digest or newly measured F01 numeric total is hardcoded in changed tracked docs/tests. Current proof is conditional on final emitted and audited Round-18 receipts bound to the exact frozen tree; F-TR-01 stays static governance, generic audit does not adjudicate eligibility, D7/D8/worktree_guard remain shadow/blocked/ineligible, and EXT-F05 remains external guidance only with no verdict upgrade. No graceful installed-host turn-end claim or installed-host patch is asserted.

### Independent test run

Run in this lane with private scratch `TMPDIR=/private/tmp/pact-review-db331ca4/r18/r17-architect-reviewer/tmp`, `PYTHONDONTWRITEBYTECODE=1`, `PYTHONPATH=<worktree>/python/src:<worktree>/tools`, and pytest cache disabled (no `--basetemp`):

```text
python3 -m pytest -p no:cacheprovider -q \
  python/tests/test_docs_claims.py \
  python/tests/test_claim_matrix.py \
  python/tests/test_gate_matrix.py \
  python/tests/test_docs_evidence_ledger.py
```

**Result: 117 passed, 0 failed, 1 third-party warning in 4.04s, exit 0.** This includes the updated docs-claims truth and negative mutation controls and the matrix/evidence-ledger consistency tests. The stale Round-17 failures noted during the earlier freeze are gone. I did not rerun the full JS or full Python suite in this docs-only lane; no result is claimed for those beyond what is explicitly attributed to the lead below.

### Evidence context and limits

The lead reports, for context only: final Node 512/512 pass; official aggregate manifest `3416851ae7dda7315b79d1257d3c627123ed4e168312c470c209a80eb544686f` (174878 B), audit `7fca621eefcdedacd111951d49377c9971fdf717c24aa649c436ccdb2613771b` (47717 B); sidecar `e8a4d87d5879dd92d8dfa77bb64f771c822e522e5df68e54986753caea620090` (97242 B); final full Python still running lead-side. I independently computed SHA-256 for the on-disk excluded manifest, audit, dispositions, and claims sidecar files; the digests match those lead-supplied values (`cd39dc7404881c6e926634204040b8471c9f2bc132c5377f0ea07d408d6290ba` for dispositions). Hash agreement is not an independent rerun of the aggregate audit or of any runtime receipt. I did not invent or execute a final full-Python result, did not treat any candidate/lead-reported count as official receipt evidence, and did not modify any official artifact. This report records a verify-only architecture/contract sign-off on frozen HEAD `5dbdd85e92a553ff08c8b4ce3ec0311ca9b068f3`; official evidence status remains governed by the controlling plan's emitted-and-audited exact-tree conditions and the lead's final acceptance.
