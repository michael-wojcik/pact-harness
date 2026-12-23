# Final Peer Review — Round 16 — Architecture and Contract Coherence

- Reviewer: `r16-architect-reviewer` (independent, read-only)
- Date: 2026-12-18 (America/New_York)
- Candidate: frozen worktree `.worktrees/dsh-parity-remediation-2026-12-16`, HEAD `c185e35a3bde3b0bc6e2dcfc924dc01d2829b6e1`, parent `8148c037506dbd892247945851dd95745ce23f4f`
- Decision scope: R16 delta (`8148c03..c185e35`) plus cumulative interfaces and truth needed to assess it.

## Verdict: READY

No P0, P1 or P2 defect was found in the frozen R16 candidate. Both Round-15 architect findings are closed. Two non-blocking P3 observations are recorded below; neither contradicts a gated runtime contract, modifies an installed host, or blocks this candidate.

## Round-15 findings: closure verification

| Prior finding | Status | Evidence |
|---|---|---|
| F-R15-A-01 (P2): repeated raw `BaseException` on KILL delivery retried without bound | **Closed** | Module `tools/parity_evidence/receipts.py:1622-1708` installs fixed `term_deadline`/`kill_deadline` at state creation and enforces a finite per-stage interruption budget. An exception in KILL delivery cannot reset the fixed deadline: exhaustion at `:1700-1707` raises `ProcessCleanupError` with `owned_group_verified=False`. Independent real-process probe used a `SIGTERM`-ignoring child and forced every SIGKILL delivery to raise raw `KeyboardInterrupt`; anchored cleanup returned fail-closed `ProcessCleanupError(owned_group_verified=False)` in ~0.319 s, not an unbounded retry. The fixture was killed and reaped afterwards. |
| F-R15-A-02 (P3): public wrappers dropped `owned_group_verified` | **Closed** | Normal, timeout, setup, wait, finalization and cleanup-failure wrappers now copy `getattr(cleanup, "owned_group_verified", False)` or assign the proof supported by their own path (module `:1933-1984`, `:1987-2097`, `:1778-1910`). Independent probes observed True on verified-drain interruption and actual reap, and False on exhausted/failed cleanup. The embedded mirror has the same normalized supervisor. |

## Architecture and contract assessment

### Receipt supervision: proof is assigned only on the safe side

- `_stop_owned_process_impl` sets `drained_verified` only after a fresh anchored snapshot reports an exited/zombie leader and no live non-zombie group members (`receipts.py:1654-1657`). TERM and KILL are sent only through `_signal_anchored_group` after fresh revalidation (`:1592-1619`).
- `_cleanup_and_reap_owned_process` (`:1778-1877`) preserves the state across retries, records interruption separately from success, and returns a leader exit code only after anchored drain plus actual reap. Final-leader reaping has its own deadline/interruption bound. `_finalize_owned_process` (`:1931-1984`) reports verified drain with interrupted cleanup as failure and carries proof True; interruption before proof/cleanup completion is False. Reserved child exit 86 is mapped to `ProcessCleanupError`, not ordinary success or timeout, on normal and timed-out paths.
- `_run_owned_process` (`:1987-2097`) closes setup, waiting and finalization paths: interruption while waiting performs anchored cleanup instead of re-raising the original exception; cleanup failures copy proof or fail closed; successful cleanup followed by reporting interruption remains cleanup failure with verified proof. `_run_anchored_cleanup` and reader joining have finite retry bounds.
- Embedded `_main_exit_code` (`receipts.py` raw string, around `:1415-1457`) emits `processCleanupFailed` JSON and reserved exit 86 for `ProcessCleanupError`, `_OwnedTermination`, and deferred/pending SIGTERM. `_emit_runner_payload` retries emission; the record-only handler is installed only under `if __name__ == "__main__"` and never raises asynchronously. Module import installs no handler.
- Producer paths (`:2349-2361`) preserve scratch on a raised supervisor cleanup error or child exit 86 and refuse to publish an ordinary receipt. I found no path that upgrades an unverified owned group to True, and no installed-host behavior change hidden in this round.

### Task mirror and forge-readiness hardening

R16 `adapters/dsh/lib/tasks.js` centralizes task-ID validation in `normalizeTaskId` (`:84-93`), canonicalizes every direct read/write/remove/claim boundary, writes the canonical payload ID (`:275-322`), and removes the predictable temporary counter in favor of the shared atomic writer. R16 `adapters/dsh/lib/forge_readiness.js` routes writes through `ensurePrivateDir` and `writeStateFileAtomic` (`:379+`), and stale cleanup only matches its two temp-name patterns (`:344-354`), unlinks only regular same-UID files older than one hour, and skips symlinks/foreign entries. The actual shared temp suffix in `state_paths.js:549-551` matches the atomic cleanup pattern. This is appropriately separated in the truth text from receipt supervision and from installed-host runtime behavior.

## Fresh independent verification

- Focused owned evidence tests: `python3 -m pytest python/tests/test_parity_evidence.py -q -k '<R16 ownership/interruption names>'` — **33 passed, 64 deselected**, one third-party warning, ~20.97 s.
- Owned Node tests: `node --test adapters/dsh/test/tasks.test.js adapters/dsh/test/forge_readiness.test.js` — **45 passed, 0 failed**.
- Dynamic binding check: embedded `PROBE_RUNNER` = 57,310 UTF-8 bytes, SHA-256 `e4f205a28a1f4f38e0717182f542b3a83ed7efbc1470278563ee9d4bfc36a291`, equal to `RUNNER_SHA256` and `sha256(RUNNER_BYTES)`; normalized AST equivalence holds for mirrored supervisor functions (raw only `_run_owned_process` annotations differ, as intended).
- Independent `/tmp` fault-injection/real-process probe: **9/9 PASS**. Normal success returned rc 0 with both streams. Natural child exit 86 and timed-out child exit 86 each raised `ProcessCleanupError(owned_group_verified=True)`, with reserved exit taking precedence over timeout. A timed-out TERM-ignoring child with a lingering group member was drained and reaped (`OwnedProcessTimeout`, child gone). One wait interruption and wait+cleanup interruptions returned cleanup failure with verified proof. An always-live fake snapshot hit the fixed deadline (~0.20 s) with SIGTERM then SIGKILL sent and proof False. Repeated interruption exhaustion before TERM returned proof False immediately. Repeated raw exceptions on KILL delivery remained bounded and fail-closed as above.
- Independent Node probes: padded IDs wrote only canonical files; invalid traversal/non-string writes threw `TypeError`; invalid reads returned `{}`; invalid removal was quiet; null/undefined claim inputs were no-ops; padded claim transitioned once and canonical payload carried the trimmed ID; repeated claim did not transition; padded deleted claim removed the canonical file.
- Real `git config --file` oracle comparison: mixed-case section/key inherited the subsection's actual case; with upstream first, capital `Origin` second and lowercase `origin` third, adapter and real git both selected lowercase origin's URL. Case-specific R16 behavior is confirmed.

## Non-blocking P3 observations

### P3-a — Nested dependency references are not trimmed (low-risk robustness gap)

Public direct-ID paths behave as documented. However `canonicalTask` copies `blockedBy` with `value.map(String)` and `derivedBlocks` tests `blockedBy.includes(id)` (`adapters/dsh/lib/tasks.js:186-187`, `:381-395`). Repro on a fresh temp root: write `task-a` with padded id; write `task-b` with padded id and `blockedBy: [' task-a ']`; rewrite `task-a` so inverse blocks are derived. `task-b.blockedBy` remains `[' task-a ']` and `task-a.blocks` remains `[]`. Control with canonical `blockedBy: ['task-a']` yields `task-a.blocks: ['task-c']` after the blocker's canonical rewrite. Thus a padded nested dependency reference is not an inverse edge. Real host-minted board IDs are canonical and the plan's promise is about padded IDs addressing canonical filenames/operations, so this is not a blocker. Suggested hardening: trim string dependency entries when building `canonicalTask`/`derivedBlocks`, or state explicitly that references inside arrays are host-canonical and not normalized.

### P3-b — Git-config parser scope wording (pre-existing grammar limit, not an R16 regression)

`parseRemoteUrl` (`adapters/dsh/lib/forge_readiness.js:156+`) is a line-based parser. R16's case-insensitive section/key and exact-subsection preference pass independent oracle checks. Two broader grammar differences remain: with only `[remote "Origin"]`, adapter returns its URL as the first-URL fallback while `git config --get remote.origin.url` exits 1 (git does list `remote.Origin.url`); and a real inline comment (`url = https://example.test/repo.git # trailing comment`) is returned including the comment by the adapter but stripped by git. The R16 diff did not introduce these parser limits. Recommendation for a future change: either delegate to git's config parser or qualify docs/platforms/dsh.md:604 wording as case/selection alignment within the adapter's supported line grammar, noting that a capital-`Origin` URL can still be selected as the generic first-URL fallback. This does not block R16.

## Truth and disclosure check

Plan Revision 18 §27 (`docs/plans/dsh-behavioral-parity-remediation.md:1001-1019`) and `docs/platforms/dsh.md:604` accurately distinguish two changed surfaces: owned evidence tooling and separate tracked adapter support hardening. I found no claim of a patched installed host, new runtime arm/predicate, changed promotion/gate verdict, or deterministic contract count change. The limits are honestly bounded: record-only safe checkpoints rather than universal async safety; `SIGKILL`/`os._exit`/native crashes/detached `setsid` descendants outside protection; best-effort timeout output; portable `ps`/`lstart` rather than kernel ownership; fail-closed exhausted interruption budgets preserving scratch for operator cleanup. Dated suite observations are explicitly scoped and not official evidence; the report does not claim this reviewer reran those complete suites or emitted official receipts.

## Limits of this review

Read-only review of the frozen candidate only. I did not modify tracked files, issue official receipts, or rerun the full Python/Node suites. Untracked review artifacts already present in the worktree were excluded from candidate evaluation. All independent probes used disposable `/tmp` fixtures and cleaned up owned groups. This is an architecture/contract/truth verdict on R16, not an independent official evidence audit.
