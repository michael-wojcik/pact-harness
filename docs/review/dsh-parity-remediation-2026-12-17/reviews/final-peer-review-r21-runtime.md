# Round-21 independent peer review — runtime and product-hardening lane

**Reviewer:** `r21-runtime-reviewer` (read-only peer reviewer)  
**Date:** 2026-12-18 (America/New_York)  
**Task:** task-234, team `session-db331ca4`  
**Frozen tracked HEAD:** `4fc201d9a475d5c34dc06f23f62d8a8aa890ce9d`  
**Worktree / branch:** `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16` / `fix/dsh-parity-remediation-2026-12-16`

## Verdict

**NOT READY — one confirmed low-severity P3 runtime-contract and test-coverage gap in the explicit Python adapter-owned mode.** No P0, P1, or P2 defect was confirmed. Both R21 product corrections behave as claimed on the normal HarnessWorker/Python paths inspected and exercised. The P3 is a cross-language defense-in-depth discrepancy on the hidden direct Python opt-in: Python accepts a root-owned physical adapter state root such as `/tmp` that JavaScript's `resolveStateRoot` rejects, and the owning Python tests do not cover that case. The integrated adapter is unaffected because the JS guard runs first. This is a runtime-lane verdict on the frozen tracked source, not certification of excluded receipts, aggregate, closure, sidecar or final release. The lead owns disposition.

## Findings

### R21-RT-01 (P3, confirmed) — Python adapter-owned validation accepts a root-owned physical state root that the JS side refuses

**Affected locations**

- `python/src/pact_harness/runtime/worker_identity.py:461-492` (`_canonical_adapter_root`): after `realpath(strict=True)` and `lstat(physical)`, lines 486-492 require the existing physical target to be a non-symlink directory, but never compare its owner to the effective UID.
- `python/src/pact_harness/runtime/worker_identity.py:495-538` (`ensure_adapter_socket_parent`): line 529 validates only `expected_parent = canonical_root / 'pact-harness'` through `ensure_private_dir(..., strict_existing=True)`. `ensure_private_dir` (`139-255`) explicitly permits traversing root-owned non-final directories read-only, so a root-owned canonical root is accepted when the final leaf is owned by the caller at exact `0700` (or is missing and created that way).
- Comparison guard: `adapters/dsh/lib/worker.js:115` calls `resolveStateRoot(rawRoot)`; `adapters/dsh/lib/state_paths.js:235-245`, specifically line 244, rejects a physical state root with a different owner (`state root is not owned by this user`).
- Test gap: `adapters/dsh/test/worker_private_state.test.js:612-652` (`r21_direct_cli_without_opt_in_or_bad_adapter_leaf_refuses_without_mutation`) checks direct CLI opt-out, bad leaf shape and a broad caller-owned leaf. The new Python adapter-root validation has no Python unit test covering foreign/root ownership of the physical state root.

**Reproduction actually run (read-only; no directories created)**

On this host the process UID is `501`; `lstat('/private/tmp')` reported directory mode `01777` (printed `1023`) and UID `0`. With the worktree's Python runtime:

```text
_canonical_adapter_root(Path('/tmp')) -> /private/tmp
ensure_adapter_socket_parent('/tmp/pact-harness/dsh-1-1.sock', '/tmp')
  reached ensure_private_dir(Path('/private/tmp/pact-harness'), strict_existing=True)
os.path.lexists('/private/tmp/pact-harness') -> False
```

The second line used an in-memory `unittest.mock.patch` of `ensure_private_dir` that raised at entry solely to record the call and prevent any mutation. Thus the root-owned-prefix acceptance and exact expected leaf are observed, not inferred from a successful mocked return. Source of `ensure_private_dir` then shows that a missing `/private/tmp/pact-harness` would be created by the current user or an existing one would require current-user ownership and exact `0700`; no shared `/private/tmp` path was created or changed by this review.

In the same snapshot Node `v26.13.1` importing `resolveStateRoot` from `adapters/dsh/lib/state_paths.js` returned:

```text
STATE_PATH_UNSAFE pact-dsh: state root is not owned by this user: /private/tmp
```

**Why P3 rather than blocking**

The hidden `python -m pact_harness serve --adapter-state-root ...` surface (`cli.py:3179-3200,3527-3538`) accepts an explicit root-owned physical root such as `/tmp` and would create/use a private caller-owned `pact-harness` leaf under it. This differs from the JS worker's same-UID physical-root check. However, the supported `HarnessWorker` flow rejects `/tmp` in JS before spawning Python, and the Python mode still refuses a broad/foreign/symlinked final `pact-harness` leaf. Passing `/tmp` to a hidden adapter-trust option does not by itself provide an escalation or unauthorized write on this host: it lets the caller create its own private directory under a root-owned sticky world-writable prefix. This is a confirmed consistency and negative-test gap, not a demonstrated compromise.

**Suggested disposition:** enforce the physical state-root same-UID ownership check in `_canonical_adapter_root` for the adapter-owned opt-in (or explicitly document why Python deliberately admits a root-owned physical prefix), and add a Python negative witness using a simulated foreign owner or an existing root-owned fixture. The fix belongs to the owning implementation lane; this review made no product edits.

## Behavior verified

### Adapter-owned derived socket path and Python serving path

- `adapters/dsh/lib/worker.js:339-425` keeps raw `stateRoot`, sets `adapterOwned` only for the default derived socket without an explicit socket option (line 413), and passes `--adapter-state-root path.resolve(String(this.stateRoot))` (line 419). `preparePrivateSocketPath` (`139-196`) retains the AF_UNIX byte-limit check before the adapter branch and returns the raw absolute spelling for short alias paths. `validateAdapterOwnedSocketParent` (`103-137`) requires the exact derived raw `pact-harness/dsh-<pid>-<counter>.sock` shape, canonicalizes the root, rejects the filesystem anchor, preserves the broad/foreign/symlink leaf refusals without chmod, and requires canonical and raw-parent realpaths to agree.
- `python/src/pact_harness/runtime/worker_identity.py:495-639` mirrors the raw-shape restriction and revalidates around identity publication. `warm.py:450-612` validates the adapter parent before hooks import, after the tree-stamp check and before unlink/bind, passes `expected_parent` into `write_identity_record`, and keeps raw spelling for bind, identity and cleanup. These checks are point-in-time cooperating pathname checks, as docs disclose; I did not treat static ordering as a proof against concurrent same-UID rename.
- Existing strict/default paths were not widened: `ensure_private_dir(strict_existing=True)` refuses an existing wrong-mode or foreign leaf without chmod, while adapter opt-in mode is only explicitly enabled by the worker default or the hidden CLI argument.

### Project-memory resolver pinned-leaf loops

- `python/src/pact_harness/runtime/project_memory.py:260-284` maps only a strict realpath `ELOOP` to typed `ResolverError`; `_resolve_with_pinned` (`362-460`) probes the state root before public availability and, on the pinned builder's `RuntimeError`, re-probes the baseline/parent then candidate using the pinned slug/session sanitization (`178-229,1839-1877`) rather than exception text. A baseline/parent loop retains the baseline diagnosis; an unattributable or non-loop normalization failure keeps the distinct generic diagnosis. Normal-return paths also probe the pinned leaf (`_resolve_with_pinned`, line 452) for interpreters that return an unresolved cycle.
- The R21 claims at `docs/platforms/dsh.md:333-351` and plan Revision 24 lines 1121 match the code read. Documented R21 worker semantics at `docs/platforms/dsh.md:1366-1399` and plan lines 1115-1118 otherwise match the inspected behavior; they do not state that Python enforces root ownership of the physical root, which is why the discrepancy above is scoped as P3 rather than a demonstrated contradiction of an explicit Python sentence.

## Independent checks actually run

1. **Repository tests passed.** `PYTHONPATH=python/src python3.12 -m pytest python/tests/test_project_memory_resolver.py -q -p no:cacheprovider`: **27 passed**. Same test file with Python 3.14: **27 passed, 1 warning, 0 failed**. Node v26.13.1 `node --test test/worker_private_state.test.js` in `adapters/dsh`: exit 0, **11 passed, 0 failed, 0 skipped**. These targeted runs use the worktree's code; the real Node fixture exercises the default adapter-owned alias/worker start and refusal paths.
2. **Read-only interpreter behavior probe.** Python 3.12 raises `RuntimeError` for a cyclic leaf under `Path.resolve` with strict or lenient resolution; newer Python returns an unresolved path rather than raising. The resolver implementation has both the `RuntimeError` classification and the normal-return leaf guard and the exercised 3.12 and 3.14 runs both passed their relevant branches.
3. **Read-only cross-language ownership probe.** Described under R21-RT-01. It confirmed JS refusal and Python acceptance before leaf validation, with no filesystem mutation. No target path was created.
4. **Static review of actual frozen HEAD.** `git log` showed HEAD `4fc201d` (`fix: close R21 worker alias and resolver loop gaps`) with parent `a6e1116`; `git status --short` showed only the expected excluded untracked closure mirrors and review tree, no tracked modifications. The R21 touched-file/diff scope and changed code were inspected directly. No tracked, evidence, closure, sidecar or commit file was written by this lane.

## Non-blocking observations and limits

- **No new lifecycle defect asserted here.** `warm.serve` creates, binds and listens on the raw socket before entering the `try/finally`; this ordering predates R21. I inspected the new adapter revalidation path but did not re-audit every pre-existing failure-cleanup branch as a separate finding.
- **Point-in-time model.** Revalidation before bind and before identity publication is not inode pinning or protection against concurrent same-UID rename; the code and docs say so. No real race was induced or claimed.
- **Test coverage boundary.** I ran the targeted Node private-state and Python resolver suites, not the entire Node/Python/evidence matrix or official receipt regeneration. Python 3.13 had no pytest available in this environment, so I did not claim a fresh 3.13 pytest result; Python 3.14 exercised the newer interpreter behavior. Only this macOS host was tested.
- Other lanes' proofs, sidecars, matrices and excluded reports were not independently recertified. Reading the earlier R21 independent verification report is not a substitute for their author's attestations.

**Review boundary:** only this excluded report was written by this lane; it is outside the tracked source fingerprint. The six-field HANDOFF is delivered to the lead through task metadata; this reviewer does not self-complete task-234.
