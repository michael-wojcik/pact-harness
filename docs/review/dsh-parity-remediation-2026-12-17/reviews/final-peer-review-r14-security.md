# Round-14 independent warm peer review — security and fail-closed cleanup

Reviewer: `r14-security-reviewer` (fresh Round-14 reviewer; read-only).  
Date: 2026-12-18 (America/New_York).  
Worktree: `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16`.  
Branch: `fix/dsh-parity-remediation-2026-12-16`.  
Frozen tracked HEAD reviewed: `8aba5de7330a26607017346f39d33af32fac4cf5` (`fix: anchor evidence cleanup to unreaped leader identity`; verified parent abbreviated as `ea5596d`).  
Scope: cumulative diff `origin/main..HEAD`, focused on Round-14 identity-anchored process-group supervision in `tools/parity_evidence/receipts.py`, its tests, and Revision-16 documentation claims.

## Verdict

**NOT READY / changes required.** The new identity-anchored, non-reaping design is a material improvement over numeric group-liveness probing, and I found no counterexample to its ordinary-path foreign-signal protection. However, three deterministic defects contradict the new fail-closed cleanup contract. Two leave an owned child or descendant alive after supervision returns, and all three can lead to producer scratch removal without the documented cleanup-failure classification. The current docs say malformed `ps` output and `SIGTERM` unwinding preserve cleanup authority and scratch; those claims are not true in the implemented paths below.

| ID | Severity | Status | Finding |
|---|---|---|---|
| F-R14-SEC-01 | **P1** | Confirmed by fresh private probe | `SIGTERM` arriving during embedded-runner cleanup escapes as `_OwnedTermination` (a `BaseException`), bypasses exit 86, and leaves owned descendants live while the producer treats rc 1 as an ordinary result. |
| F-R14-SEC-02 | **P2** | Confirmed by fresh private probe | The parent timeout branch unconditionally discards an owned runner's cleanup-failure exit 86 and raises `OwnedProcessTimeout`; non-L8 scratch preservation is therefore not tied to observed cleanup-failure status. |
| F-R14-SEC-03 | **P2** | Confirmed by fresh private probe | Non-UTF-8 `ps` output raises `UnicodeDecodeError` outside the snapshot error handler. In the module timeout path this leaves the owned target alive and deletes scratch; in the embedded runner it is classified by generic `Exception` as exit 0, not exit 86. |

All three are blocking for a zero-residual closure: they are reproducible against the reviewed HEAD without modifying tracked files, and the documented invariants explicitly cover these cases. F-R14-SEC-01 and F-R14-SEC-02 exercise failure paths that existed in an earlier supervisor in some form; Round 14 nevertheless newly advertises the unconditional `SIGTERM`/exit-86 preservation and scratch-retention guarantees, and F-R14-SEC-03 is a concrete gap in the newly written fail-closed snapshot readers. That history affects attribution, not whether the present contract is true.

## F-R14-SEC-01 — P1 — cleanup is interruptible by a second `SIGTERM`; exit 86 and scratch preservation are bypassed

### Contract

Revision 16 / `docs/platforms/dsh.md:579-582`, `docs/plans/dsh-behavioral-parity-remediation.md:973-985`, `README.md:435-437`, and the receipt disclosure say that missing/malformed/unverifiable state fails closed, that cleanup-failure exit 86 is preserved, and that the embedded runner unwinds `SIGTERM` so it can clean its inner owned group before exiting.

### Evidence

- `tools/parity_evidence/receipts.py:1075-1082`: the embedded `__main__` installs `_on_owned_termination`, which raises `_OwnedTermination()` on `SIGTERM`. `_OwnedTermination` is a `BaseException`, not an `Exception`/`RuntimeError`.
- `tools/parity_evidence/receipts.py:764-773` protects only the wait-loop's first signal: an interruption there enters an `except BaseException` block that calls cleanup and re-raises afterwards.
- The cleanup inside that handler is itself interruptible. In the timeout branch `tools/parity_evidence/receipts.py:776-786`, the calls at line 778 (`_stop_owned_process`) and line 782 (`p.wait`) are guarded only for `ProcessCleanupError` / `TimeoutExpired`. The normal branch at lines 788-795 has the same gap at line 789 (`_stop_owned_process`). `_stop_owned_process` (`tools/parity_evidence/receipts.py:673-679`) performs repeated snapshots and sleeps between `SIGTERM` and `SIGKILL`; a signal during any of those operations raises out of cleanup.
- `run()` at `tools/parity_evidence/receipts.py:804-814` catches only `OwnedProcessTimeout`. `_main_exit_code()` at lines 1055-1073 catches `ProcessCleanupError` (maps to exit 86) and `Exception` (maps to exit 0); it does not catch `_OwnedTermination`. A second `SIGTERM` during cleanup therefore escapes the Python stack, prints a traceback, exits rc 1, and skips the rest of `_stop_owned_process` (including the later `SIGKILL`/verification/reap stages).
- Producer consequence: `_run_non_l8` at `tools/parity_evidence/receipts.py:1599-1604` preserves scratch only for `ProcessCleanupError`; lines 1607-1612 explicitly recognize only embedded rc 86. An rc-1 runner return falls through to ordinary processing, then `_scratch_directory` (`tools/parity_evidence/receipts.py:1351-1367`) removes scratch because `preserve[0]` is still false. This consequence is established from the producer code; the private probe establishes the runner exit and surviving processes themselves.

### Fresh reproduction

Private harness `/tmp/r14_security_cleanup_probe.py` (not committed, excluded scratch only) executes the exact embedded namespace from `receipts.RUNNER_BYTES` in a fresh private runner process, installs the exact handler from embedded `__main__`, and substitutes only a small `main` adapter that calls the embedded `run()` and feeds its outcome to the embedded `_main_exit_code()`. No product source was patched. Its inner command creates a real owned child group member (normal case: child leader spawns a same-group descendant then exits; timeout case: child stays alive) and marks when cleanup has actually delivered the inner `SIGTERM`. The harness then sends one `SIGTERM` to the runner PID.

Results on both the normal-exit cleanup path and timeout cleanup path:

- Runner exit status: **1**, with the traceback ending in `_OwnedTermination`, raised through embedded `_run_owned_process` → `_stop_owned_process` → `drained` → process snapshot → `subprocess.communicate` → signal handler.
- Normal case: group descendant observed live with `ps` as `ppid=1`, same `pgid` as the dead leader, state `S`.
- Timeout case: owned child observed live with `ps` as `ppid=1`, `pgid` equal to its own PID (the inner group), state `Ss`.
- The owned processes had to be explicitly killed and reaped by the private harness after the probe. The probe's printed `scratch_preserved` was only harness-local metadata and is **not** evidence of producer scratch behavior; scratch deletion relies on the producer source path cited above.

### Required remediation

Make cleanup non-reentrant with respect to termination handling: once cleanup begins, either mask/block/defer further termination delivery until verified group-empty + reap, or record a cancellation flag in the handler and let the outer `BaseException` handler complete cleanup before unwinding. Both the normal-exit cleanup and the timeout cleanup must be covered, and an escaping `BaseException` must never be classified as ordinary rc 1 or 0 while the inner owned group's death is unconfirmed. Add deterministic regression tests for a `SIGTERM` arriving while cleanup is waiting/draining, asserting verified inner-group death, preserved cleanup-failure classification (exit 86 or equivalent explicit failure), and scratch retention. `SIGKILL` cannot be unwound and the documentation should retain that honest limit; this finding concerns the documented catchable `SIGTERM` path.

## F-R14-SEC-02 — P2 — parent timeout path swallows cleanup-failure exit 86

### Evidence

- `tools/parity_evidence/receipts.py:1321-1332`: when `timed_out` is true, the module `_run_owned_process` calls `_stop_owned_process`, calls `p.wait(...)` at line 1328 **without recording its return code**, and unconditionally raises `OwnedProcessTimeout(...) from None` at line 1332. A child that performed its own cleanup and deliberately exited 86 is reported only as an ordinary timeout.
- `_run_non_l8` only catches `ProcessCleanupError` at `tools/parity_evidence/receipts.py:1599-1604`; its rc-86 preservation check at lines 1607-1612 runs only on a returned `CompletedProcess`, never when `OwnedProcessTimeout` is raised. Therefore parent timeout + inner cleanup failure cannot reach the documented preservation path: `OwnedProcessTimeout` propagates, `preserve[0]` remains false, and `_scratch_directory` finally removes scratch.
- The comment in embedded `_main_exit_code` at `tools/parity_evidence/receipts.py:1056-1059` explicitly says exit 86 exists so the producer preserves scratch beside a possibly live inner-group member. That mechanism is defeated when the producer's own timeout branch fires.

### Fresh reproduction

Fresh direct invocation of the reviewed module function (`tools.parity_evidence.receipts._run_owned_process` at HEAD, Python 3.14.6) with a private child that prints readiness, handles `SIGTERM` by exiting 86, and otherwise sleeps, using `timeout=0.25`: the function raises `OwnedProcessTimeout` with message `command [...] timed out after 0.25s` and `stdout='child-ready\n'`; it does not return rc 86 nor raise `ProcessCleanupError`. This uses the actual module function, not a copy. The child exited during the parent's timeout cleanup, so the probe itself left no child behind.

### Required remediation

Preserve runner cleanup-failure status in the parent timeout branch: after waiting for the runner, inspect its observed return code (86) and/or its structured `processCleanupFailed` runner-error envelope. If cleanup failed, raise `ProcessCleanupError` carrying runner output so `_run_non_l8` preserves scratch; only raise plain `OwnedProcessTimeout` when runner completion and cleanup success are confirmed. Cover with a test where the embedded/owned runner fails cleanup in response to the parent's timeout termination.

## F-R14-SEC-03 — P2 — non-UTF-8 malformed `ps` output escapes fail-closed classification; embedded result is exit 0 with live child

### Evidence

- `tools/parity_evidence/receipts.py:1102-1112` (module) and `tools/parity_evidence/receipts.py:557-567` (embedded duplicate) execute `subprocess.run(..., capture_output=True, text=True, timeout=5.0, env=child_env)` in a `try` whose `except` catches only `(OSError, subprocess.SubprocessError)`. With `text=True`, Python decodes the child's stdout strictly; malformed byte sequences raise `UnicodeDecodeError`, which is a `UnicodeError`/`ValueError`, not an `OSError` or `SubprocessError`.
- Consequently `_read_process_snapshot` does not return its promised `(None, error)` for this malformed output. The decode exception escapes through `_owned_group_snapshot`, `_signal_anchored_group`, and `_stop_owned_process`. In the module timeout branch (`tools/parity_evidence/receipts.py:1321-1332`) the cleanup handler catches only `ProcessCleanupError`, so `UnicodeDecodeError` escapes `_run_owned_process` past `_run_non_l8`'s `ProcessCleanupError` catch; scratch is removed by `_scratch_directory` with no confirmation the owned group is dead.
- In the embedded runner, the timeout branch at `tools/parity_evidence/receipts.py:776-786` likewise lets it escape `run()`; it reaches `_main_exit_code`'s generic `except Exception` (`tools/parity_evidence/receipts.py:1055-1073`), which prints JSON `runnerError` and returns **0**. The module parent therefore sees a normal rc-0 return from a timed-out supervised command whose owned child is still alive, and removes scratch at line 1607's negative rc-86 condition falling through.
- Real `/usr/bin/ps` under `LC_ALL=C` normally emits ASCII, so a stock well-behaved host is unlikely to trigger this by accident. The finding is nevertheless a real fail-closed boundary gap: the docs promise *any* malformed `ps` raises `ProcessCleanupError` without numeric signalling, and `shutil.which('ps')` makes the executable selectable through PATH. It also gives a deterministic proof that malformed-output exceptions are not consistently classified as cleanup failure.

### Fresh reproduction

Private scratch `/tmp/r14_security_malformed_ps_probe.py` placed a private fake `ps` first on this process's PATH (the module uses `shutil.which`, which reads current process `PATH`). The fake executable delegates normal snapshot calls to the system `ps`, but on later calls emits raw invalid UTF-8 bytes. A real private Python child ignores `SIGTERM`, records its PID, and sleeps. Calling the actual reviewed `receipts._run_owned_process([...], timeout=0.25)` produced `UnicodeDecodeError` (`'utf-8' codec can't decode byte 0xff in position 0: invalid start byte`), not `ProcessCleanupError`; the real owned child was still alive afterward (`ppid` = reviewer harness, `pgid` = child PID, state `Ss`), and the private harness had to `SIGKILL` and reap it.

A second private harness `/tmp/r14_security_embedded_malformed_probe.py`, executing the exact embedded namespace with the same malformed fake `ps`, observed the embedded runner return **exit 0**, stdout JSON with `runnerError` set to the same UTF-8 decode error, and the inner owned child still alive with `ppid=1`, `pgid` equal to its PID, state `Ss`; that child also required explicit external cleanup by the harness. Temporary scratch directories used by the probes were removed after verification; only private `/tmp` harness scripts remain. Earlier harness setup errors (KeyError/FileNotFound from fake executable setup) were harness defects and are not claimed as findings.

### Required remediation

Catch decoding errors (`UnicodeError`, or decode captured bytes explicitly with strict UTF-8 inside the guarded snapshot reader) in **both** snapshot implementations and return `(None, diagnostic)` so existing fail-closed paths run. Add tests for invalid UTF-8 from `ps` in both module and embedded paths, asserting no signal to an unverifiable group, `ProcessCleanupError`/exit 86, and preserved scratch. Keep the duplicate embedded and module code in sync; ideally add an equality test for the reader or generate both from one source. As a separate hardening improvement, consider resolving a fixed trusted `ps` path rather than the mutable PATH-resolved executable.

## Verified strengths / controls that held

- Identity anchoring is directionally correct. `_capture_leader_anchor` (`tools/parity_evidence/receipts.py:595-608` embedded; module counterpart near line 1140) requires the unreaped leader to be visible as the unique row for its PID with `pgid == pid` and a nonempty start token. `_owned_group_snapshot` (`tools/parity_evidence/receipts.py:611-629`) rejects a reaped `Popen` (`returncode is not None`), revoked/mismatched anchors, missing/ambiguous leader rows, and group 0/1 or the caller's own process group. `_signal_anchored_group` (`632-643`) takes a fresh snapshot before numeric `os.killpg`. Under the intended single-threaded producer design I found no route by which an already-reaped, reused-PID, missing, mismatched, or malformed-row leader reaches numeric signalling. The private probes only exercised missing/invalid-decode cleanup behavior; they did not find an outside-group signal.
- `_stop_owned_process` waits on observed leader exit plus absence of live non-zombie same-group members while retaining the leader as anchor; it avoids the old `killpg(pgid, 0)` liveness check and premature reaping problem. It sends `SIGTERM`, drains with fresh checks, escalates to `SIGKILL` only after fresh revalidation, and raises `ProcessCleanupError` if survivors remain.
- The module and embedded snapshot/cleanup copies are semantically aligned on the reviewed paths, including the same omissions reported above. The module is importable without host side effects for these targeted probes.
- Fresh review test run in this session: **10 targeted parity_evidence tests passed**, 1 warning, 25.95s, exit 0 under Python 3.14.6; collected count of `python/tests/test_parity_evidence.py` was **43** at the reviewed tree. These are reviewer observations, not official Round-14 evidence and not a certification of the in-progress official emission. I did not run the full suite, the heavyweight `fresh_root` scenario, or a full producer emission. The three findings were found with additional private adversarial probes beyond the existing test set; the current tests do not cover them.

## Non-blocking advisories

1. **PATH-selected `ps` identity.** As above, prefer a fixed platform executable path (`/bin/ps` or vetted absolute path) after the exception-classification fix, to reduce the trusted-tool surface. Not by itself a separate defect because `ps` is already an acknowledged external host dependency in docs.
2. **Documentation precision.** After fixing the paths, re-check the disclosure wording `missing or malformed ps raise ProcessCleanupError without numeric signalling`, `cleanup-failure exit 86`, and `embedded runner ... SIGTERM unwinding`. The current text is unconditional and therefore overstates implemented behavior; `SIGKILL` non-unwinding and non-ancestor/detached child limits should stay explicitly disclosed. The docs do not claim pidfd/cgroup process-tree containment, and I did not treat detached `setsid`/double-fork children outside the owned group as a defect.
3. **Duplicated safety-critical code.** The embedded runner retains an independently written duplicate of module helpers. The non-UTF-8 bug occurred identically in both copies, and fixes must touch both or derive one from the other. Static equality coverage would reduce drift risk; not a separate blocking finding.

## Scope and integrity statements

- Frozen tracked HEAD verified before review: `8aba5de7330a26607017346f39d33af32fac4cf5`. The tracked working tree was clean when checked; untracked closure/evidence emission files appeared during the review and were created by other participants. I did not treat any in-progress official Round-14 receipt, sidecar, archive, or closure file as an oracle, and did not certify them.
- I did not edit tracked source, product code, tests, evidence, claims, sidecar, closure, or archive files; I made no commit. The only worktree file written by this reviewer is this excluded report at `docs/review/dsh-parity-remediation-2026-12-17/reviews/final-peer-review-r14-security.md`. Private probe harnesses/scratch lived under `/tmp`; live processes used by the probes were explicitly killed and reaped, and probe temporary directories removed.
- Environment: macOS host, repository Python 3.14.6 for pytest and module probes. Probe results are deterministic on this host; the user-space `ps` snapshot and POSIX signalling behavior may vary on other platforms, which is an additional reason the fail-closed exception handling should be made total before closure.

## Reviewer verdict summary

**Blocking:** F-R14-SEC-01 (P1), F-R14-SEC-02 (P2), F-R14-SEC-03 (P2). A zero-residual closure claim should not be accepted until these paths are remediated, freshly tested with signal-during-cleanup and malformed-UTF-8 `ps` cases, and the evidence re-emitted/audited for the resulting frozen source. The identity-anchored normal path itself is a sound improvement and no foreign-group-signal defect was found in it.
