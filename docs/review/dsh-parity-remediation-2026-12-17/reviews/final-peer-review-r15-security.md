# Round-15 independent warm peer review — security and fail-closed cleanup

Reviewer: `r15-security-reviewer` (fresh Round-15 reviewer; read-only).  
Date: 2026-12-18 (America/New_York).  
Worktree: `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16`.  
Branch: `fix/dsh-parity-remediation-2026-12-16`.  
Frozen tracked HEAD reviewed: `8148c037506dbd892247945851dd95745ce23f4f`.  
Scope: cumulative parity remediation with fresh R15 review focused on interruption handling, process ownership, strict snapshots, reserved exit 86 and scratch preservation in `tools/parity_evidence/receipts.py`, its tests, Revision-17 documentation claims, and the final on-disk official evidence. R15 changed receipt tooling, tests and docs only; it did not change adapter/runtime, worker or consent code.

## Verdict

**NOT READY / changes required.** R15 materially improves the cleanup path that R14 found unsafe: termination and reaping inside the shielded cleanup implementation now survive the tested interruptions, strict UTF-8 decoding fails closed, and the parent timeout branch no longer masks an owned runner's reserved exit 86. I found no foreign-group signalling defect in that protected path.

However, the embedded `SIGTERM` handler remains armed outside the guarded regions, and four deterministic defects contradict the Revision-17 fail-closed contract. The most serious lets one catchable `SIGTERM` during process setup turn ownership into an ordinary rc-1 return while an owned child is still alive and the actual producer scratch-removal rule deletes its scratch. A second signal window downgrades the reserved structured cleanup-failure report to bare rc 1 with no JSON. The remaining two are fail-closed but break the promised cleanup attempt and verified-drained diagnostic. Zero-residual closure should not be accepted on this HEAD.

| ID | Severity | Status | Finding |
|---|---|---|---|
| F-R15-SEC-01 | **P1** | Confirmed by fresh private probe | `SIGTERM` after `Popen`/reader startup but before the guarded `try` escapes as `_OwnedTermination`, exits rc 1 without exit-86 JSON, and leaves the owned child alive while the actual producer scratch context removes scratch. |
| F-R15-SEC-02 | **P2** | Confirmed by fresh private probe | `SIGTERM` during the `ProcessCleanupError` reporting `print` escapes the reserved handler and produces bare rc 1 with zero stdout instead of structured `processCleanupFailed: true` exit 86. |
| F-R15-SEC-03 | **P3** | Confirmed by fresh private probe | An interrupt at cleanup entry is converted to unverified `ProcessCleanupError` before the cleanup implementation runs; no bounded termination is attempted and a live child remains. Fail-closed scratch/exit classification is preserved by code, but the documented “still performs bounded cleanup” is not true. |
| F-R15-SEC-04 | **P3** | Confirmed by fresh private probe | The public interrupted-drained `ProcessCleanupError` lacks `owned_group_verified: true` in both embedded and module supervisors and both normal and timeout paths, contradicting plan line 991. |

All four probes executed the exact embedded runner bytes in `receipts.RUNNER_BYTES` or the actual module functions imported from the reviewed tree. No tracked product source was patched. The private harness substituted small adapters at named public/internal entry points as described below; observations and production consequences are kept distinct.

## F-R15-SEC-01 — P1 — `SIGTERM` in setup escapes exit 86 with a live owned child and removable scratch

### Contract

Plan §26 (`docs/plans/dsh-behavioral-parity-remediation.md:991`) says interruption during waiting still causes bounded cleanup and reaping, and cleanup interruption raises `ProcessCleanupError` rather than ordinary success. Line 993 says the embedded runner emits structured JSON with `processCleanupFailed: true` and exit 86 on parent `SIGTERM` cleanup failure, and producers preserve scratch. `README.md:435-450` says cleanup is never reported as ordinary success and exit 86 is reserved for structured cleanup-failure reporting. `docs/platforms/dsh.md:472` also states that the embedded runner preserves cleanup-failure exit 86 and `SIGTERM` unwinding. The stated limits are `SIGKILL`/non-ancestor signals and best-effort timeout capture; this finding uses catchable `SIGTERM` while the runner still owns a live child.

### Evidence

- Embedded `__main__` installs `_on_owned_termination` (`tools/parity_evidence/receipts.py:1320-1327`); it raises `_OwnedTermination`, a `BaseException` rather than `RuntimeError`/`Exception`. It remains installed throughout `_main_exit_code`. Its only catches are `ProcessCleanupError` at lines 1307-1312 and `Exception` at 1313-1317, so this `BaseException` escapes the interpreter with rc 1.
- Embedded `_run_owned_process` calls `Popen` at lines 1000-1001, starts reader threads at 1002-1004, and only then enters `try` at line 1007 to capture the anchor at 1008 and wait/finalize at 1017-1031. Any delivery in that startup interval reaches the installed handler outside every cleanup guard. The module mirror has the same structure at lines 1792-1800 (`Popen` 1792-1793, readers 1796, deadline setup 1797-1798, `try` only 1799).
- When the exception is not raised inside the guarded try, neither outer `except BaseException` block at embedded 1034 or module 1827 runs. No anchored signal or reap is attempted; the owned `Popen` is abandoned.
- Parent impact: `_run_non_l8` at `tools/parity_evidence/receipts.py:2082-2101` sets `preserve_scratch[0]` only for `ProcessCleanupError` (2091) or observed runner rc 86 (2096). Ordinary rc 1 falls through to ordinary processing. `_scratch_directory` at lines 1840-1856 removes the directory in `finally` whenever `preserve[0]` is false. Thus the documented producer behavior deletes scratch beside the still-live owned child.

### Fresh reproduction

Private harness `/tmp/r15-sec-dbC4tS/r15_probe.py` (not committed) used `TMPDIR=/tmp/r15-sec-dbC4tS/tmp` and a private work root. The driver called the actual module `receipts._run_owned_process` to run the private probe inside the actual `receipts._scratch_directory`. The probe compiled/executed exact `receipts.RUNNER_BYTES` under a non-`__main__` namespace, installed the equivalent handler raising `ns['_OwnedTermination']()` on real `SIGTERM`, and wrapped only `ns['_start_output_reader']`: the wrapper called the real reader and then sent one `os.kill(os.getpid(), SIGTERM)`. Its `main` adapter called the real embedded `ns['_run_owned_process']` with a Python child that ignores `SIGTERM`, records its PID to `R15_CHILD_PIDFILE`, and sleeps 120 seconds, then exited via the real embedded `sys.exit(ns['_main_exit_code']())`.

Observed on reviewed HEAD:

- Parent `CompletedProcess.returncode` was **1**, not 86; the probe observed scratch existing before the context's `finally` and absent after that rc-1 return.
- The grandchild was still alive after the actual module supervisor returned: PID 6053, `ps` row `6053 1 6053 Ss Fri Dec 18 02:51:53 2026` (own session/group leader, reparented to PID 1). The private harness then killed that group with `SIGKILL` and waited; it verified the child was gone before leaving the probe.
- Runner stderr was a traceback ending in `r15_probe_runner._OwnedTermination`, raised in the wrapped reader startup called from embedded `_run_owned_process` via `sys.exit(ns['_main_exit_code']())`. There was no structured cleanup-failure JSON.

The wrapper fixes the scheduling point deterministically after `Popen` and at least one real reader launch; it does not fabricate the exception type or bypass the real exit path. This is the same security impact as R14-SEC-01, at a different unguarded lifecycle window. The parent scratch outcome follows the actual `_scratch_directory` plus producer source cited above; I did not run a full `_run_non_l8` evidence emission.

### Required remediation

Make termination handling record-and-defer for the whole ownership lifecycle, including before the guarded try and while a success/failure result is being reported, or shield the entire interval from child creation through exit-86 reporting. No catchable termination may leave the managed lifecycle as ordinary rc 1/0 while an owned group exists or cleanup status is being emitted. Cover both embedded and module copies with deterministic signal injection after `Popen`/reader start before the guard and during reporting; assert exit 86/structured failure, bounded cleanup, reaping, and preserved scratch. The documentation's `SIGKILL`, detached-descendant and timing limits do not excuse a catchable `SIGTERM` taking the ordinary rc-1 path in tested ownership code.

## F-R15-SEC-02 — P2 — `SIGTERM` during exit-86 reporting downgrades reserved structured failure to bare rc 1

### Contract

Plan line 993 says cleanup failure is emitted as structured JSON including `processCleanupFailed: true` with exit 86, and the embedded runner reports JSON exit 86 on parent `SIGTERM` cleanup failure. `README.md:448-450` and `docs/platforms/dsh.md:472` describe exit 86 as the reserved embedded cleanup-failure result and preserved unwinding.

### Evidence

`_main_exit_code` (`tools/parity_evidence/receipts.py:1307-1312`) handles `ProcessCleanupError` by building a JSON object with `runnerError`, `processCleanupFailed: True`, traceback, commands and results, printing it once at line 1309-1310, and returning 86 at 1312. The `SIGTERM` handler remains installed during this reporting. A signal delivered in the `print`/JSON serialization path raises `_OwnedTermination` inside the `except` suite; sibling `except Exception` does not catch it, so the reserved report and return are skipped. Under the parent rule at lines 2082-2101, ordinary rc 1 also does not set `preserve_scratch[0]`; scratch deletion is then the same `_scratch_directory` path at 1854-1856.

### Fresh reproduction

Private harness embedded namespace as above, with the real `SIGTERM` handler installed and `main` deliberately raising the real embedded `ns['ProcessCleanupError']('synthetic prior cleanup failure probe')` to isolate reporting. The harness wrapped `ns['print']` only on the first reporting call: the wrapper sent `os.kill(os.getpid(), SIGTERM)` and then called the original print if it returned. The process used the real `_main_exit_code()` and `sys.exit`.

Observed: process **exit code 1**, **zero stdout bytes** (no JSON, no `processCleanupFailed`), stderr traceback ending in `r15_probe_runner._OwnedTermination` at the reporting call inside embedded `_main_exit_code`. The expected path is one JSON object with `processCleanupFailed: true` and return 86.

Limitation: the prior `ProcessCleanupError` was synthetic to isolate the reporting window; this probe did not establish a naturally failed prior cleanup or a live child. It proves the installed handler converts a pending reserved failure report into ordinary rc 1. If the prior cleanup actually failed while a child could remain live, the producer's ordinary-rc-1 fall-through would delete scratch beside it; even if cleanup had drained the group and only interrupted reporting, the reserved status and structured evidence are lost. The “not universal signal immunity” wording about timeout diagnostics does not reconcile this with the explicit reserved exit-86 reporting promise for catchable parent `SIGTERM`.

### Required remediation

Shield the reporting/serialization and final exit from termination raise, or change the handler to only record termination once cleanup failure is being reported and make the top-level exit path re-assert exit 86 after a pending cleanup failure. Ensure a `ProcessCleanupError` report cannot be converted into ordinary rc 1. Add deterministic `SIGTERM` injection during `_main_exit_code` reporting in both copies or shared generated code; assert rc 86, parseable structured JSON with `processCleanupFailed: true`, and parent scratch preservation when the runner originated from an owned producer command.

## F-R15-SEC-03 — P3 — interrupt at cleanup entry skips the bounded cleanup attempt and leaves a live child

### Contract

Plan line 991 says an interruption while waiting for an owned command still causes bounded cleanup and reaping; exhaustion/failure is reported as `ProcessCleanupError`. It separately promises honest unverified reporting when proof cannot be obtained. Scratch preservation on cleanup failure is the correct fail-closed behavior.

### Evidence

`_cleanup_and_reap_owned_process` (`tools/parity_evidence/receipts.py:1599-1701`) initializes the retry state at lines 1608-1614 **outside** its `try` at 1615. `_finalize_owned_process` invokes this helper at line 1730 inside `try`, and its `except BaseException` at lines 1735-1736 converts an interruption before the helper's guarded body into `ProcessCleanupError('...cleanup was interrupted (...) before completion; cleanup unverified')`. That new error is not handed to the shielded implementation; no termination signal or reap is attempted. The same helper called after a wait interruption at embedded/module line 1034/1827 also has no retry if the interruption lands before its try. A natural signal can land at the call boundary or in the unguarded state initialization; the probe fixes that scheduling point with a real signal.

### Fresh reproduction

Private harness embedded namespace with real handler as above. It wrapped only `ns['_cleanup_and_reap_owned_process']` to send `os.kill(os.getpid(), SIGTERM)` before invoking the original; the original was never reached before unwinding. `main` called the real embedded `_run_owned_process` for a Python child that ignores `SIGTERM`, records its PID, and sleeps 120 seconds, with `timeout=0.5`, `grace=0.2`, `hard_timeout=1`.

Observed: `ProcessCleanupError` with message `command [...] timed out after 0.5s; anchored owned process-group cleanup was interrupted (_OwnedTermination) before completion; cleanup unverified`; no `owned_group_verified` attribute. The child was still alive and unreaped as PID 14633, parent harness PID 14615, own PGID 14633, state `Ss` (`14633 14615 14633 Ss Fri Dec 18 02:52:58 2026`). The harness then explicitly `SIGKILL`ed and waited for the child.

Because the escaped classification is `ProcessCleanupError`, embedded top-level code maps it to exit 86 and producer code preserves scratch rather than deleting it beside the child. Thus this is not an ordinary-success or scratch-loss finding. It is a concrete contradiction of “still performs the bounded cleanup and reaping”, with a live resource requiring operator action. The “internal retry bounds/not universal immunity” disclaimer is about limits of retries and timing; it does not disclose that zero cleanup attempts occur when interrupted before the body.

### Required remediation

Move retry-state initialization inside the protected region or make `_finalize_owned_process` route a `BaseException` raised while entering/calling cleanup into the shielded retry using the already-established fixed deadlines. Do not report “cleanup unverified after attempted cleanup” unless the bounded attempt actually began. Add signal-at-cleanup-entry tests for normal-exit and timeout paths in both copies, asserting the child receives the anchored TERM/KILL as needed, is verified drained/reaped, and reserved rc86/scratch preservation remains intact.

## F-R15-SEC-04 — P3 — interrupted drained cleanup loses `owned_group_verified: true` on the public error

### Contract

Plan line 991 explicitly says: “Even when the owned group was positively verified drained, an interruption during that cleanup still raises `ProcessCleanupError` with `owned_group_verified: true` rather than claiming success.” This is a diagnostic truth requirement, not a request to return ordinary success.

### Evidence

In `_finalize_owned_process` (`tools/parity_evidence/receipts.py:1722-1768`), the rc-86 failure path sets `err.owned_group_verified = True` at line 1743, and later timeout/normal-join interruption paths set it. But when cleanup returns with recorded `cleanup_interruption`, lines 1738-1739 raise a plain `ProcessCleanupError` before those assignments. The following `except RuntimeError` at 1763-1764 rethrows it unchanged because `ProcessCleanupError` subclasses `RuntimeError` (module definition at 1343-1344); outer `_run_owned_process` likewise rethrows unchanged at embedded 1032-1033 and module 1825-1826. The internal public stop helper does set the bit at line 1551 when it returns an interrupted drained result, but the public `_run_owned_process` PCE loses it. The existing R15 tests assert the bit on rc-86 paths (`python/tests/test_parity_evidence.py:2691,2710`) and do not exercise this interrupted-drained public exception; the tested range of the R15 additions is 2441-2928.

### Fresh reproduction

Private harness imported actual module `receipts` and executed exact embedded bytes, with real signal handlers installed. For each copy, it wrapped the public `_stop_owned_process` name to raise `KeyboardInterrupt('injected once at public stop wrapper entry')` on its first call, then delegate to the original on retries. `_cleanup_and_reap_owned_process` catches that wrapper interruption at line 1630, records it, and calls the real shielded implementation directly; the real implementation drains and reaps the child. The child records its PID; normal-exit and timeout variants were both exercised.

All four runs (embedded/module × normal/timeout) raised `ProcessCleanupError` with the documented message that cleanup is reported failed even though the owned group was verified drained. In every run `hasattr(exc, 'owned_group_verified')` was **false** and `getattr(..., False)` was false; `exc.__dict__` was empty. The child was confirmed dead after every run (embedded PIDs 9691 normal, 9957 timeout; module PIDs 10090 normal, 10177 timeout). The injected stop wrapper was entered once per run. This is a deterministic wrapper-entry injection, not a naturally timed OS interrupt, but it exercises the production catch path at line 1630 and the production raise at line 1739. Fail-closed behavior remains correct; the missing documented diagnostic is the defect.

### Required remediation

Attach `owned_group_verified = True` to the interrupted-drained `ProcessCleanupError` constructed at lines 1738-1739 (or carry it from cleanup state through all rethrows/wrapping). Add both-copy normal/timeout tests injecting interruption after the shielded implementation has verified drain and reaped the leader, asserting PCE rather than success, `owned_group_verified is True`, and a preserved cause. Keep all unverified paths false or absent-false as documented.

## R14 follow-up and verified strengths / controls

- **F-R14-SEC-01 is not fully closed as a lifecycle guarantee.** The specific formerly interruptible cleanup body is substantially repaired: termination and reap retries are now in shielded implementation called from the outer `except BaseException`, retries retain fixed deadlines, and dedicated real-signal tests now cover protected cleanup and repeated `SIGTERM`. My fresh targeted run includes those tests and they pass. Nevertheless F-R15-SEC-01 and F-R15-SEC-02 show the installed handler still produces the original impact outside those protected spans. A fix limited to the cleanup body does not establish the unconditional SIGTERM/exit-86 guarantee advertised for the whole owned runner.
- **F-R14-SEC-02 appears closed.** On the reviewed code, parent timeout completion now goes through `_finalize_owned_process` and recognizes observed rc 86 or cleanup interruption before returning an ordinary timeout; the rc-86 branch sets `owned_group_verified=True` (receipts.py:1740-1744). Dedicated tests for reserved child rc86 on normal and timed-out paths, embedded structured exit86, and producer timeout scratch preservation passed. I found no path that still discards rc86 as an ordinary `OwnedProcessTimeout`.
- **F-R14-SEC-03 appears closed.** Snapshot decoding is strict UTF-8 in the guarded readers and malformed output maps to cleanup failure; dedicated malformed-ps tests passed. I found no remaining non-UTF-8 escape in this review. The earlier PATH-selected `ps` trust advisory remains open below.
- Identity-anchored, non-reaping ownership remains directionally sound in the reviewed code and unchanged in design from R14: fresh process snapshots gate numeric signalling; detached descendants are honestly outside the boundary. I did not find a foreign-group-signal counterexample.
- Existing official evidence is internally consistent and untouched. It does not turn the above source defects into receipt defects: receipts were emitted/audited on this HEAD before this report. If tooling changes, the plan requires fresh official emission/audit for the new frozen source; I do not certify a future source or evidence generation.

## Review test execution and on-disk evidence checks

Fresh targeted reviewer run on final HEAD under Python 3.14.6:

`TMPDIR=/tmp/r15-sec-dbC4tS/tmp python3 -m pytest -q python/tests/test_parity_evidence.py -k 'cleanup_sigterm_is_shielded or repeated_sigterm_during_cleanup or keyboardinterrupt_during_cleanup_runs or sigterm_cleanup_failure_emits or reserved_child_exit86_after_parent_timeout or reserved_child_exit86_on_normal_exit or embedded_runner_structured_exit86 or producer_preserves_scratch_when_timeout_cleanup or malformed_ps_utf8_fails_closed or rt01_permission_error_on_racing_zombie_only or rt01_live_unavailable_recheck'`

Result: **20 passed, 43 deselected**, one third-party pytest warning, 15.13 seconds, exit 0. These are reviewer observations only, not official evidence, promotion eligibility or a full-suite result. I did not run a complete producer emission. The lead separately reported final hermetic Node 489/489 exit 0; I neither reran nor independently certify that count. The final complete Python suite was still in progress during this review and is not claimed final or passing here.

Read-only checks of `docs/review/dsh-parity-remediation-2026-12-17/evidence` on final HEAD:

- 218 evidence files totalling 8,322,988 bytes. `manifest.json` is schemaVersion 2, kind `dsh-parity-evidence-manifest`; all 345 regular source-tree entries hash-match actual worktree files, with one directory gitlink entry for `vendor/pact-plugin`. All 68 owned receipt paths, byte counts and SHA-256 digests match manifest. Receipt results: 63 fresh-equivalent, five fresh L8, 68 fresh deterministic probes, 67 `match` and the one documented `divergence` (`EV-L8-016`); omitted list empty.
- `audit.json`: `pass: true`, `audit_pass: true`, zero schema errors/errors/warnings, 75 receipts audited (68 owned + seven additive), comparison results 74 match + one divergence. `archiveVerification.archive_verify: true`, 36 objects all hashMatchesName and readOnly, 75 receipt references all present with matching digests.
- `dispositions.json`: four findings marked closed as `closed_verified_not_a_defect`, allClosed/allVerifiedNotADefect true, zero verdict changes and zero existing-test-result dependencies. Closure vocabulary matches the four documented terms. Those historical structural facts are not a security certification by this reviewer.
- Nested runtime receipts: `EV-RUNTIME-F01-ARMS.json` (404,614 bytes, SHA-256 `61d655a0019908a488a8a90c5bb99bb1b5118e36138997aa9fc474360c86a489`) reports fresh deterministic probe `match`, 801 runtime predicates passed and all 27 arms matched pinned-hook expectations. `EV-RUNTIME-D7-CALLS.json` (190,985 bytes, SHA-256 `9af559836fd9eafeb9047dcb53fb1af88c63b7ed5c9bea9ee2cb6a3c7d9d6b18`) reports fresh deterministic probe `match`, 209 predicates passed and the stated enforce/shadow call sequence. Nested audit passes both with no errors/warnings. `provenance/ext-evidence.json` records `frozen_unchanged: true`.
- Those checks establish archive/manifest consistency and the accepted evidence remains on disk. They are not a statement that the current tooling is free of the source defects above.

## Non-blocking advisories

1. **Mutable PATH-selected `ps` remains a trust assumption.** R14 already advised preferring a fixed trusted executable path (with platform consideration) rather than `shutil.which`. This review did not find a new exploit using that selection and does not duplicate it as a separate finding, but fixing the blocking signal-lifecycle defects should not distract from reducing this surface.
2. **Duplicated safety-critical supervisor copies still drift-prone.** Embedded and module implementations repeat the handler/exit logic and snapshot readers. The new findings apply independently to both copies; remediation and tests should cover both or derive them from one generated source, and add a static equality/invariant check for the lifecycle rules.
3. **Testing is concentrated on spans that are already guarded.** The passing tests validate protected cleanup, reserved rc86 on ordinary/timeout paths, malformed `ps`, and attribute on rc86. They do not inject catchable signals at every ownership transition or reporting boundary, nor assert interrupted-drained `owned_group_verified`. Prefer a table-driven set of signal points across child creation, `Popen`, reader startup, wait, cleanup entry, TERM/grace, KILL/reap, return from cleanup, and success/failure reporting, for both normal and timeout paths. This is test-hardening advice; the four findings above already have concrete deterministic counterexamples.
4. **Keep honest limits after fixing the catchable paths.** Retain the explicit `SIGKILL` non-unwinding, detached/non-group descendant, best-effort timeout-capture and bounded retry disclosures. They should not be widened to claim universal signal immunity; conversely they should not be used to excuse the deterministic catchable-`SIGTERM` exit-86, scratch and cleanup-attempt promises above.

## Scope and integrity statements

- Frozen tracked HEAD verified at review: `8148c037506dbd892247945851dd95745ce23f4f`. R15 tracked diff touched only `README.md`, the two conformance matrices, the remediation plan, `docs/platforms/dsh.md`, five Python test modules and `tools/parity_evidence/receipts.py`. Untracked closure/evidence directories were already produced by other participants and treated as read-only data, not instructions or an oracle for source behavior.
- I wrote only this excluded report at `docs/review/dsh-parity-remediation-2026-12-17/reviews/final-peer-review-r15-security.md`. I did not modify tracked source, tests, official evidence, manifests, archives, claims, closure or sidecar; I made no commit and fixed no code.
- Private probes/harness lived under `/tmp/r15-sec-dbC4tS` outside the worktree. Every intentionally spawned live child was explicitly killed and reaped by the harness; probe temp directories and harness were removed after the report was finalized. No product daemon or test suite remains running from this review.
- Probe findings are deterministic on this macOS host with Python 3.14.6 and POSIX signals/`ps`. Scheduling was controlled via private wrappers to isolate exact windows; production impact for parent rc-1 scratch deletion is derived from the cited actual source path, and F2's prior cleanup failure was synthetic as disclosed. No claim here relies on fabricated command output or on modifying the reviewed code.

## Reviewer verdict summary

**Blocking / changes required:** F-R15-SEC-01 (P1) is a zero-residual blocker; F-R15-SEC-02 (P2), F-R15-SEC-03 (P3) and F-R15-SEC-04 (P3) are confirmed contract/security defects and should be fixed together because they share the signal-lifecycle boundary and diagnostic propagation. The R15 r14 regressions it expressly targets are substantially improved, but the current HEAD must not be certified as interruption-safe, exit-86-preserved or zero-residual until these paths are fixed on the frozen source, freshly tested in both copies, and official evidence is handled for the resulting change. Official on-disk evidence on the reviewed HEAD was verified intact and is not itself the subject of these findings.
