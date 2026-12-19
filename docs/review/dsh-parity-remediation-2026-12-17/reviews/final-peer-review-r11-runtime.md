# Round-11 Independent Runtime Peer Review

| Field | Value |
| --- | --- |
| Reviewer | `r11-runtime-reviewer` (fresh independent peer reviewer; gate Task #233 accepted before work, work Task #234) |
| Report time | 2026-12-17 23:19 UTC |
| Worktree | `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16` |
| Branch | `fix/dsh-parity-remediation-2026-12-16` |
| Frozen HEAD | `9fdb95fdf3a213f32fd10f421e2bc0fb8f2d2ec2` |
| Parent reviewed against | `73550b88ec8c3159dad24bbbf8be8fb656fcdc0a` |
| Target runtime | `tools/parity_witnesses/runtime_witness_runner.py` — SHA-256 `9c133047aa8d232d61c0a587a0cbe473325eee2c8d9dcede552fbc24cba5b121` |
| Target tests | `python/tests/test_parity_runtime_witnesses.py` — SHA-256 `fc66becd397fa5a1005dfa18b45b5e128cff4182454462ddd475089f39cc4304` |
| Write boundary | Read-only review of tracked files. Only this excluded review report was written in the worktree; probes and compiled scratch fixtures were confined to `/tmp/r11*`. No tracked source, test, official evidence, sidecar, or closure artifact was edited; no commit was made. |

## Verdict

**PASS within the reviewed runtime-witness supervisor scope.** No P0, P1, or P2 finding was identified. The previously reproduced live F-R10-RT-01 survivor is fixed, identity-anchored ownership behaves fail-closed in the tested reuse/revalidation paths, and timeout fallback is restricted to the live, unreaped, individually signalled root PID. Two non-blocking P3 hardening/precision notes are recorded below; neither contradicts the bounded design claim or blocks this remediation.

- **F-R10-RT-01 — closed by fresh live execution.** The unchanged Round-10 reproduction now returns `status: residual_children`, cleans the detached leader group and its never-sampled survivor, reports `residualObservedTargets.groups: [26944]`, `pids: [26964]`, and leaves neither process alive.
- **Kernel-reserved PGID reasoning — verified.** Only a positively live-sampled root or a live-sampled detached leader with `pid == pgid` anchors its numeric PGID. A later complete snapshot clears the anchor on emptiness; a differing leader start revokes it even when the reused leader is already a zombie. Numeric same-group membership by itself produces no target.
- **Positive liveness gate — verified.** A poll exit status or poll exception prevents all root, descendant, and anchor discovery while retaining earlier evidence and accounting. Only timeout cleanup with a still-live unreaped root may directly signal the individual root PID; normal exit, snapshot failure, poll status/exception, and revoked root do not fall back to a numeric PGID.
- **Explicit bounds — truthful for the reviewed paths.** The docs disclose wholly unsampled orphans, recycled-PGID attribution retained until emptiness/mismatch is observed, portable `ps` `lstart` limits, wedge status truthfulness, and no universal containment claim. The first P3 below is an additional first-sample boundary worth naming explicitly; it is not a claim of natural unassisted failure on this host.
- **Not reviewed / not certified here:** official receipt re-emission, final-binding verifier, test-ledger pin or sidecar, closure report, installed-host runtime beyond the fresh owned supervisor probes, and unrelated remediation tracks.

## Independence and Scope

I was spawned as a fresh Round-11 reviewer after the target commit was frozen. I inspected Task #234, the parent-to-HEAD diff, the current runtime authority/cleanup code, the Round-11 tests, and the relevant plan/platform claims. I did not author this remediation or reuse an earlier reviewer identity. My conclusions rest on direct source reading plus fresh executions at the frozen snapshot, not on earlier reports or receipts.

The parent-to-HEAD runtime diff changes the observed-descendant tracker, ownership projection, target signalling, supervisor instantiation, and docstrings/limits. The seven Round-11 tests are at `python/tests/test_parity_runtime_witnesses.py:958,1008,1085,1124,1200,1242,1269`; all were read. They exercise detached-leader anchoring and reuse revocation, direct root fallback and negative fallback cases, a real timeout wedge with probe failure, reaped/raising observation, verified-empty recycling limits for both anchor types, and a real worker handshake survivor. The owned tests are relevant evidence, but the independent probes below are the basis of this review.

Worktree status before this report contained only the pre-existing untracked closure/review artifacts. All probe runs used `PYTHONDONTWRITEBYTECODE=1`; the pytest run used its own private `/tmp` TMPDIR and disabled the cache provider.

## Fresh Executable Evidence

### 1. Owned runtime-supervisor module — PASS

Command shape: `TMPDIR=/tmp/r11rt.4wkVKT PYTHONDONTWRITEBYTECODE=1 python3 -m pytest python/tests/test_parity_runtime_witnesses.py -q -p no:cacheprovider` in the frozen worktree.

Result: **`39 passed, 1 warning in 33.88s`**, exit code 0. The warning was an `anyio` `PytestRemovedIn10Warning`; stderr also showed the unrelated `pytest_asyncio` unset-loop-scope deprecation. No test failed or skipped in this owned module.

### 2. Original live F-R10-RT-01 reproduction, unchanged — PASS

`/tmp/r10_sup_probe_group_survivor.py` was rerun unchanged against frozen HEAD and exited 0. In the fresh run the root was PID 26941, the observed detached leader D was PID 26944, and its never-sampled same-group survivor E was PID 26964.

- Outcome: `status: residual_children`, `returncode: 0`.
- Cleanup: `termSent`, `killSent`, `forcedKill`, `residualGroupFound`, `residualGroupCleaned`, `groupGone`, and `reaped` all true.
- Targets: `residualObservedTargets: {groups: [26944], pids: [26964]}`; `observedDescendantPids: [26944]`, `observedDescendantGroups: [26944]`, `observedUniquePids: 1`.
- Observation: interval 50 ms, 16 attempts, 16 successes, 0 errors, 0 probe errors, 1 unique observed process.
- Liveness after return: `eAliveAfterReturn: false`, `dAliveAfterReturn: false`, `cleaned_e: true`.

This is the original failure shape: leader D had exited after spawning E, E was never sampled, and E ignored SIGTERM. The repaired supervisor now retains D's verified group anchor and cleans E rather than returning clean success while E lives.

### 3. Earlier internal ownership witness, unchanged — PASS

`/tmp/r10_sup_internal_witness.py` was rerun unchanged and exited 0. After observation, only detached leader D was in `identities`; observed groups were `[900001, 900002]`, engaged groups `[900002]`. During cleanup with an exited root and E still live in group D, targets were `groups: [900002]`, `pids: [900003]`, `error: null`, and engaged groups remained `[900002]`. This confirms root-group numerics are not automatically engaged merely because they appear in a snapshot.

### 4. Independent deterministic ownership/fallback probe — PASS

`/tmp/r11_runtime_adversarial_probe.py` (written by this reviewer, exit 0) drove `_ObservedDescendantTracker` and `_live_owned_targets`/`_signal_owned_targets` through synthetic process rows with patched snapshot and signal syscalls. Synthetic PIDs were in an unused high range; no such live processes were signalled.

| Case | Fresh result |
| --- | --- |
| Discovery after poll status `0` with a snapshot showing reused root/D/E rows | Seeded `root_start=root-old`, D identity `d-old`, anchor `d-old` retained unchanged; observation attempts/successes 1/1. No new discovery. |
| Discovery after poll raises, same reused snapshot | Same retained seeded evidence; attempts/successes 1/1. No new discovery. |
| Observed root+D, then normal root exit and snapshot has only E with `pgid=D` | Targets `groups:[D], pids:[E]`; root anchor cleared; D anchor `d-1` retained. |
| D visible again with a different start plus a member | Targets empty; detached anchors `{}`; engaged groups `[]`. |
| Fresh tracker sees only numeric membership in a previously unseen group | Targets empty. Observation alone does not establish ownership. |
| Observed root+D, then normal exit with a complete empty snapshot; later recycled E appears | Root and detached anchors cleared; later E ignored; fallback call returns false with no signals. |
| Snapshot failure during timeout cleanup with live unreaped root | Returned true; only `kill(root, SIGTERM)` was emitted; root anchor cleared; root not revoked. |
| Snapshot failure on normal root exit | No fallback, returned false, signals `[]`. |
| Poll raises | No fallback, returned false, signals `[]`. |
| Seeded root revoked plus raising poll | No fallback, signals `[]`. |
| Fresh tracker, unverified numeric detached D/E group, live root, fallback enabled | Only `kill(root, SIGTERM)`; no numeric group signal. |
| Verified root group with fallback enabled | `killpg(root, SIGTERM)` and `kill(root, SIGTERM)` once each; no duplicate root direct signal. |
| Verified detached D/E group plus live root, fallback enabled | `killpg(D)`, `kill(D)`, `kill(E)`, then `kill(root)` only; no numeric fallback to root PGID. |

These are control-flow witnesses, not claims about a live kernel schedule. The real-process checks are items 2 and 6.

## Source-to-Contract Assessment

Line anchors below refer to frozen `tools/parity_witnesses/runtime_witness_runner.py` unless another path is named.

- **Tracker and positive liveness.** `_ObservedDescendantTracker` starts at line 939; `observe` is line 979. Root identity is accepted only when the unreaped Popen root polls as live and the root start is still known and unrevoked. A differently started row at the root PID marks the root revoked. Poll status or exception skips discovery rather than treating a numeric PID as evidence. This matches the assignment's positive-gate requirement.
- **Root anchoring.** A live root contributes its PGID only when it is the observed live root and still unrevoked. Successful complete emptiness clears `root_start`; a later recycled root PID is then not re-anchored from history alone. The fallback timeout path can still directly signal a newly verified live root only if its own positive state permits it.
- **Detached leader anchoring.** In the identity iteration (around lines 1114–1122), an observed member contributes its exact PID/start identity; only a leader with `pid == pgid`, excluding the supervisor and root groups, adds an anchored numeric PGID. Membership expansion at lines 1140–1144 occurs only under such a verified group. A mismatched visible leader, including a zombie row, revokes the anchor; a successful complete snapshot with no members clears it.
- **Numeric membership is not ownership.** A fresh tracker fed only numeric rows for an unseen group produced no target. The old behavior of engaging an arbitrary observed same-group member is gone.
- **Bounded timeout fallback.** `_signal_owned_targets` line 1148 obtains ownership from `_live_owned_targets`; `_signal_targets` line 1187 sends `killpg` for verified groups and `os.kill` for exact or verified targets. Root individual fallback is permitted only with `fallback_root=True`, not revoked, `proc.poll()` returning `None`, root PID greater than 1 and not supervisor-owned, and root absent from already-signalled targets. It never adds numeric root PGID. Cleanup passes fallback only at the timeout TERM/KILL sites (lines 1362 and 1365); normal residual cleanup at lines 1389 and 1392 passes no fallback.
- **Truthful failure states.** Normal-exit cleanup with failed observation reports `observation_failed` rather than clean success. On a live timeout wedge, direct root TERM/KILL may reap the root while the failed probe is still reported as `termination_failed` with `groupGone: false`; the owned test uses a real timeout wedge and unavailable `ps`. I did not find a contradiction in these status claims.
- **Documentation truth.** `docs/platforms/dsh.md:581` and `docs/plans/dsh-behavioral-parity-remediation.md:848,856,858,860` state the positive poll gate, anchor revalidation and clearing, no numeric-membership ownership, individual-only timeout fallback, failure statuses, and residual limits. They explicitly disclaim cleaning wholly unobserved groups and universal containment. The precision recommendation in P3-02 concerns one sentence about fresh root groups; read with the surrounding anchor and wholly-unobserved exclusions it does not overstate the implemented mechanism.

## Non-Blocking P3 Hardening and Precision Notes

### P3-R11-RT-01 — Redundant individual re-signal of members already covered by an anchored group signal

**Evidence: deterministic control-flow witness, not a natural live repro.** `/tmp/r11_member_resignal_probe.py` (exit 0) primed an anchored detached leader D with a live member E. `_live_owned_targets` returned `groups:[D], pids:[D,E]`. With real signal syscalls patched, the call sequence was `killpg(D, SIGTERM)`, `kill(D, SIGTERM)`, `kill(E, SIGTERM)`. The probe marked E's numeric PID as reused after the group call and confirmed the later individual `os.kill(E, ...)` still fired.

**Why it matters.** Once `killpg(D, SIGTERM)` is sent, D and E are already covered through the kernel-reserved group. Sending individual signals to every observed group member afterward adds a very small numeric-PID-reuse window: if E exits due to the group signal and its numeric PID is recycled before the redundant `os.kill`, that direct call could reach an unrelated process. This does not invalidate the verified-anchor decision to signal D's group; it is about extra per-member calls after that decision.

**Recommendation (optional hardening).** Suppress individual PID signals for members covered by a group already being signalled in that pass, while retaining the observed member list for diagnostics and retaining direct exact-PID signals for identities outside an anchored group. If hosts later offer pid handles or equivalent, prefer them over portable numeric revalidation. Severity is P3 because the window is a tiny syscall gap, no natural live occurrence was shown, and the existing control only targets processes the ledger has just observed as members of the verified group.

### P3-R11-RT-02 — First-sample root-liveness race: a root that exits before any live observation is not anchored

**Observation.** Root anchors are deliberately conditional on a sample where `proc.poll()` is `None`. If the root exits after spawning a same-group child but before the supervisor successfully samples the root alive, no root `root_start` exists. On normal root exit there is then no owned target and, by design, no timeout direct fallback. The same-group child is not numeric-membership-owned. The plan explicitly says reconciliation does not claim cleaning wholly unobserved groups (`docs/plans/dsh-behavioral-parity-remediation.md:856`), and the broad residual covers wholly between-sample orphans (`:860`). The final sentence of `:860` nevertheless says unconditionally that the fresh owned root group is still cleaned while live members retain `pgid=root PID`; that sentence is accurate for a root positively anchored while live, not for this first-sample-missed case.

**Real-process boundary probe.** `/tmp/r11_unanchored_fast_root.c` was compiled to `/tmp/r11_unanchored_fast_root` with host `/usr/bin/clang`. Its real root forks one child, which ignores SIGTERM/SIGINT, closes stdin/stdout/stderr to `/dev/null`, records its actual PID in a scratch file, and pauses; the parent calls `_exit(0)`. `/tmp/r11_unanchored_fast_root_probe.py` ran this through unmodified `supervise_process` at a 50 ms poll interval.

- **Unassisted on this host:** final fixture, 12/12 trials returned `status: residual_children`, anchored the observed root group, cleaned the child, and ended with `childAliveAfterReturn: false`. No natural unassisted miss was observed. An earlier 12-trial run with the same parent/child behavior but inherited pipes also returned `residual_children` in 12/12; that variant is not counted in the final fixture result.
- **Controlled scheduling delay:** `/tmp/r11_delayed_first_observe_probe.py` monkeypatched the tracker's `observe` method to sleep 80 ms only on its first call, widening the scheduling race without changing ownership, cleanup, root, or child code. In 2 of 3 trials (root/child PIDs 59291/59292 and 59299/59300) the supervisor returned **`status: ok`, `returncode: 0`**, with `termSent/killSent/forcedKill/residualGroupFound` false, `readersJoined: true`, one successful observation, zero unique descendants observed, and **`childAliveAfterReturn: true`**. The third trial still caught the root and cleaned as `residual_children`. Each surviving scratch child was then SIGKILLed by the probe's cleanup guard and confirmed not alive; no probe process or PID file remained.

**Classification.** P3 non-blocking boundary/precision note. The behavior follows directly from the mandated positive poll gate, is limited to a root missed before its first live sample, and is not a regression: the parent implementation at HEAD^ also added root-group cleanup only when `proc.poll() is None` and the root appeared live by PGID (`HEAD^:tools/parity_witnesses/runtime_witness_runner.py:1024–1025`), so the same missed-root schedule already bypassed numeric root cleanup. The repaired code intentionally refuses unverified numeric PGIDs. The 80 ms delay is an explicit controlled instrumentation, not a claim of reproducible natural failure in the unassisted runs.

**Recommendation (optional).** Consider explicitly listing "root exits before the first positive live sample" alongside wholly unobserved groups and conditioning the fresh-root-group sentence on a positively anchored root. If practical later, retaining a verified root identity for an unreaped Popen child or another safe handle-based ownership mechanism could narrow this race without reintroducing numeric PGID trust; this is not required for the current bounded claim or F-R10 closure.

## Disposition

**PASS — Runtime Round-11 closure within reviewed scope.** F-R10-RT-01 is fixed by fresh live reproduction; the identity/revalidation/fallback implementation satisfies the assigned behavioral contract; the owned runtime-supervisor module passes 39/39. P3-R11-RT-01 and P3-R11-RT-02 are non-blocking hardening/precision observations and are not P0/P1/P2 defects. This review does not certify official receipts, final-binding evidence, sidecar/closure consistency, or areas outside the runtime-witness supervisor.
