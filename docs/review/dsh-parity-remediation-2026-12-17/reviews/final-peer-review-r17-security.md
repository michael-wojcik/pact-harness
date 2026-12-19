# Round-17 Final Security Peer Review

- **Reviewer:** `r17-security-reviewer` (independent read-only peer review)
- **Date:** 2026-12-18 (UTC)
- **Reviewed product HEAD:** `a332d471b72632b86fb6194ff570dbe1eaff770f`
- **Frozen assignment:** 345 tracked files; canonical fingerprint `8e33939e8a6fa238bbc58e677b7d8e398ed5cb2cac961fde5974c40df6c56ab6`.
- **Disposition:** **NOT READY — NOT CERTIFIED**. One confirmed blocking **P2** and two confirmed **P3** findings. No P0 or P1 was confirmed.

## Scope and method

I reviewed the changed security-sensitive surfaces: the R17 per-origin `turn_stop` validation and steering policy; canonical task-ID handling and same-UID state confinement; compact atomic tempfile creation and symlink/parent defenses; and evidence-runner cleanup reporting and ownership-proof propagation. I inspected the implementation and controlling contract, ran the focused existing suites, and executed fresh adversarial probes from private `/tmp` scripts. I made no product, test, evidence, aggregate, sidecar, or closure edits. The report itself is written only to this excluded review path.

The lead notified me that `python/tests/test_gate_matrix.py` has two authorized test-only stale-expectation corrections in progress. The observed `M python/tests/test_gate_matrix.py` (two changed lines) is therefore expected and is not evaluated as a product finding. Product source at the reviewed commit was unchanged. Any fix to the findings below changes product HEAD and requires a new frozen snapshot and freshly bound evidence before certification.

Fresh focused executions on the frozen product source passed: Node **100 tests passed** across `turn_stop.test.js`, `turn_stopping.test.js`, `tasks.test.js`, `state_confinement.test.js`, `pre_advisories.test.js`, and `worker.test.js`; the focused Python R17 evidence selection passed **119 tests** with **55 deselected**. Those passing tests do not cover the confirmed defects below.

---

## F-R17-SEC-01 — P2 — A preceding shadow-mode block suppresses enforcement of an unrelated enforced block

**Locations**

- `adapters/dsh/lib/decisions.js:188-190` — `blockOf` returns the first directive with `kind === 'block'`, without considering its gate mode.
- `adapters/dsh/index.js:3091-3119` — turn-stopping selects that first block, then checks enforcement only on it.
- `adapters/dsh/index.js:2700-2718` — tool post-execute uses the same first-block selection for result blocking.

**Evidence**

`visibleDirectives` removes disabled (`off`) directives but deliberately retains shadow directives. The turn-stopping path is:

```js
const block = decisions.blockOf(decisions.visibleDirectives(envelope.directives ?? [], settings));
if (block && decisions.shouldEnforce(decisions.directiveGate(block), settings)) {
  // steer ...
} else if (block) {
  deps.logger?.warn?.(`pact-dsh: PACT would have refused the turn end: ${block.reason}`);
}
```

If the first block belongs to a shadow gate and a later block belongs to an enforced gate, the shadow block supplies the diagnostic and the enforced block is never examined. The shadow mode therefore changes enforcement behavior instead of being diagnostic-only. The tool post-execute path has the identical pattern: `block` is the first block, and only that block is checked by `shouldEnforce`.

This contradicts the controlling contract in `docs/plans/dsh-behavioral-parity-remediation.md:1027` (and the summary at `:159`): a shadow-origin stop continues existing block policy, so an enforced block must still steer, and a shadow block is diagnostic-only.

**Fresh runtime reproduction**

Command: `node /tmp/r17-security-v2-probe.mjs` (run from the review worktree; imports its `adapters/dsh/index.js`). The probe installs a controlled evaluator returning a valid v2 envelope and emits DSH `agent/turn-stopping`. No production file is modified.

Configuration: `{ mode: 'enforce', gates: { stop_background_gate: 'shadow', acceptance_stall_launcher: 'enforce' } }`, fresh temp `stateRoot`. Envelope metadata: `{ hook: 'turn-stop-fixture', event: 'turn.stop', adapter: 'dsh' }`. Directives: `shadowBlock = {kind:'block', reason:'SHADOW_BLOCK_REASON', gate:'stop_background_gate'}`, `enforcedBlock = {kind:'block', reason:'ENFORCED_BLOCK_REASON', gate:'acceptance_stall_launcher'}`, `shadowStop = {kind:'turn_stop', continue:false, stop_reason:'SHADOW_STOP_REASON', gate:'stop_background_gate'}`. The probe records calls to `agent.steer` and adapter warnings.

| Directives in order | Observed steering | Observed relevant warning |
|---|---|---|
| `[enforcedBlock]` | `["ENFORCED_BLOCK_REASON"]` | none |
| `[enforcedBlock, shadowStop]` | `["ENFORCED_BLOCK_REASON"]` | `turn_stop_requested` for the shadow stop; enforced block still steers |
| `[shadowBlock, shadowStop, enforcedBlock]` | **`[]` — enforced steering lost** | shadow `turn_stop_requested`, then `PACT would have refused the turn end: SHADOW_BLOCK_REASON` |
| `[shadowStop, enforcedBlock, shadowBlock]` | `["ENFORCED_BLOCK_REASON"]` | shadow `turn_stop_requested` |

A second fresh probe, `/tmp/r17-security-probe.mjs`, exercised legacy envelopes without `turn_stop`: `[enforcedBlock]` steered the enforced reason; `[shadowBlock, enforcedBlock]` produced no steering and only the shadow would-have-refused warning; setting the shadow gate to `off` removed it through `visibleDirectives` and restored steering of the enforced block. Thus the defect is the retained shadow block, not the presence of a shadow stop.

**Why the existing matrix test misses it**

`adapters/dsh/test/turn_stopping.test.js:394-429` (`turn_stopping_stop_origin_policy_matrix_r17b_b1`, `shadowMixed`) places an enforced block **before** the shadow stop (`[deny, enforced block, shadow stop]`). It proves a shadow stop does not suppress an already-first enforced block, but never places a shadow-mode block first. The post-execute behavior was confirmed by source inspection; I did not dynamically probe `tool.post`.

**Impact**

In a supported mixed-mode configuration, a shadow-mode gate that emits a block before an unrelated enforced gate's block can silently disable turn-end steering or tool-result blocking for the enforced gate. A diagnostic-only shadow policy thereby weakens a separate policy it must not alter. This is P2 rather than P1 because it requires a mixed-mode configuration and multiple block directives with the shadow block first; default globally shadow or single-block paths are not affected.

**Recommended correction**

Select the block to enforce from visible blocks whose gate `shouldEnforce` is true; do not stop at an earlier shadow block. Use the first shadow block only for the would-have diagnostic when no enforced block exists. Apply the same selection rule to turn-stopping and tool post-execute. Add regression tests where a shadow block precedes (a) an unrelated enforced block with a shadow-origin stop and (b) an unrelated enforced result block. Both currently fail on the reviewed source and should steer/block from the enforced reason without losing enforcement.

---

## F-R17-SEC-02 — P3 — JavaScript `trim()` and Python `strip()` disagree on valid `turn_stop.gate` strings

**Locations**

- `adapters/dsh/lib/decisions.js:418-424` — `directive.gate.trim().length === 0`.
- `python/src/pact_harness/contract/directives.py:194-197` — `if not self.gate.strip():`.

**Evidence**

The two contract implementations claim to mirror validation of a nonblank optional attribution gate, but ECMAScript `trim` white space and Python `str.strip` white space are different character sets. Fresh paired probes: `node /tmp/r17-unicode-probe.mjs` validates through `decisions.validateEnvelope`; `PYTHONPATH=python/src python3 /tmp/r17-unicode-probe.py` constructs `EnvelopeV2.from_dict` on the same v2 `turn_stop` envelope with `continue:false`, `stop_reason:'stop'`, and a gate consisting of the tested character.

| Gate content | JavaScript | Python |
|---|---|---|
| U+001C FS, U+001D GS, U+001E RS, U+001F US, or U+0085 NEL only | **accepts** | **rejects**: `ContractError: directive.gate: turn_stop gate must not be blank` |
| U+FEFF only | **rejects** as blank | **accepts**, retaining the gate |
| VT, FF, U+1680, U+2000, U+2028, U+2029, U+202F, U+205F, or U+3000 only | both accept | both accept |
| Nonblank text containing a BOM or NBSP amid characters | both accept | both accept |

**Impact**

The cross-language wire contract is not mirrored for whitespace-only attribution gates: the JS adapter rejects an envelope Python validates and accepts gates Python considers blank. The current Python decoder stamps the actual registered hook argument as `gate` rather than trusting a wire payload, so I did not demonstrate installed-runtime origin forgery through this difference. Direct SDK/wire consumers, future decoders, and cross-version validation are affected. This is a confirmed low-severity contract defect (P3), not an independent blocker.

**Recommended correction**

Use one explicitly specified shared blank predicate (Unicode `White_Space` or an explicitly documented ASCII/selected set) in both implementations, not host-language `trim`/`strip`. Add mirrored table-driven cases including exactly the disagreements above and U+FEFF embedded versus alone.

---

## F-R17-SEC-03 — P3 — Cleanup reporting ignores `False` from the writer seam and bypasses retry/failsafe

**Locations**

- `tools/parity_evidence/receipts.py:1517-1525` — `_write_runner_text` returns a boolean; `False` means the ordinary-commit seam was blocked by termination or the write was incomplete.
- `tools/parity_evidence/receipts.py:1571-1604` — `_emit_cleanup_runner_payload` ignores that boolean return value.
- `tools/parity_evidence/receipts.py:1715` — the ordinary commit path correctly tests `if committed is not True` and enters cleanup reporting.

**Evidence**

The embedded cleanup emitter stages its JSON, then attempts delivery:

```python
for _attempt in range(8):
    try:
        _write_runner_text(text)
        return True
    except BaseException:
        continue
```

`_write_runner_text` reports both exceptions and ordinary unsuccessful results by returning `False`; it does not raise on a short write. Consequently the cleanup emitter treats a `False` return as success on the first attempt, never retries, and never emits `_RUNNER_FAILSAFE_CLEANUP_JSON`. The fallback direct write at `:1599-1602` also ignores its returned character count, although the principal defect is the checked-seam result being ignored.

**Fresh runtime reproduction**

Command: `PYTHONPATH=python/src:. python3 /tmp/r17-receipt-writer-probe.py` from the review worktree. The probe imports `tools.parity_evidence.receipts` and `test_parity_evidence`, creates the archived runner ownership namespace, makes `main` raise `ValueError('ordinary error enters cleanup reporting path')`, overrides `_write_runner_text` with a recording writer that returns `False`, executes under `_record_only_embedded_sigterm` with `contextlib.redirect_stdout(StringIO())`, and invokes `_main_exit_code()`.

- **Partial short write:** first writer call receives the 544-character ordinary error document and writes 272 characters, returning `False`; ordinary commit enters cleanup. Second call receives the 678-character cleanup document and writes 339 characters, returning `False`. Cleanup returns immediately after this first call. Exit code is **86**, total emitted output is **611 characters** (truncated ordinary document concatenated with truncated cleanup document), invalid as a single JSON document (`Expecting ',' delimiter: line 1 column 275 (char 274)`), and no failsafe document is emitted.
- **No write:** second writer records both calls but emits nothing and returns `False`. Exit code is **86**, emitted length is **0**, and no failsafe document is emitted.

**Impact**

A partial or absent cleanup write can be accepted as delivered, leaving malformed or empty evidence rather than retrying or using the conservative structured failsafe. This is P3 because it requires the writer seam to return a short count or `False` (standard `TextIOWrapper`/`StringIO` normally write fully or raise), and the process still exits nonzero (86), so it does not silently report ordinary success. It is deterministic, contradicts the documented retry/failsafe behavior, and is distinct from the acknowledged residual final-stdout-delivery race under termination.

**Recommended correction**

Check the return value explicitly (for example `if _write_runner_text(text) is True: return True`; otherwise raise/continue into the bounded fallback), and check the failsafe write count as well. Add tests for a writer returning `False` after a partial write and returning `False` without writing, and verify that a short ordinary write leading into cleanup produces either one complete cleanup/failsafe JSON document or an explicit exhausted-delivery failure, never success after a rejected write.

---

## Review limits and acknowledged boundaries

This review is not a proof of universal safety. It does not supersede the documented limits: direct OS-file-descriptor writes that bypass Python `sys.stdout` interception, SIGKILL/`os._exit`/native crashes, processes that detach into a new session outside the owned group, coarse `ps` start-time identity limits, the narrow final stdout-delivery race under a termination signal, or the fact that installed host behavior is not patched by this worktree. I did not confirm any P0 or P1 within those surfaces. Passing focused tests and unchanged evidence for the earlier candidate do not certify a later product revision.

## Required disposition

1. Correct **F-R17-SEC-01** and add the missing mixed-order regression coverage before requesting final security signoff.
2. Correct **F-R17-SEC-02** and **F-R17-SEC-03**, or record an explicit owner acceptance if either P3 is intentionally deferred. Neither is the blocking P2.
3. Because a product fix advances HEAD, regenerate and rebind the final R17 evidence on that new frozen snapshot and return the new HEAD/fingerprint for independent final verification. This review's verdict for `a332d471b72632b86fb6194ff570dbe1eaff770f` is **NOT READY / NOT CERTIFIED**.
