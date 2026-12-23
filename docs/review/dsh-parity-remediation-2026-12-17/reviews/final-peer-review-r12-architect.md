# Round-12 Independent Architecture, Contract and Truth Review

**Reviewer:** `r12-architect-reviewer` (fresh independent Round-12 peer reviewer)  
**Date:** 2026-12-17  
**Worktree:** `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16`  
**Branch:** `fix/dsh-parity-remediation-2026-12-16`  
**Frozen tracked HEAD:** `44939602ba77926e36e40c41cbca3a297f8a9c55`  
**Frozen fingerprint:** `34aeb6d069362e12e6bfba75d1bd734da13bd357da686bb0ad8e2bb1705d5fa8` (345 files)

## Verdict

**No blocking findings in the assigned Round-12 scope.** The frozen tracked source implements the documented root-verification state machine and forced live-root fallback; reports honest non-ok outcomes; scopes receipt cleanup to the owned process group rather than observing a process tree; and describes governance eligibility as a static human-maintained declaration. The controlling documentation and matrices agree on those points and disclose the remaining limits. I found one non-blocking P3 wording-precision issue in the description of the diagnostic candidate inventory.

This is a report on frozen tracked source plus my own hermetic probes. The official Round-12 evidence emission was still in progress during this review. I did not treat its outputs, excluded reports, the closure sidecar, or any Round-11 material as an oracle, and this report does not certify final official receipts, audit status, sidecar binding, or remediation closure.

## Findings

### R12-ARCH-P3-01 — `treeSnapshot.groups` wording is narrower than the accumulated candidate inventory (P3, non-blocking)

**Where:** `tools/parity_witnesses/runtime_witness_runner.py:1045-1052` (`observed_groups`) and `:1410` (`tracked_groups = set(tracker.observed_groups())`); documentation at `README.md:461-463`, `docs/platforms/dsh.md:581`, and `docs/plans/dsh-behavioral-parity-remediation.md:908-910`.

**Observed:** The documentation calls `termination.treeSnapshot.groups` a candidate inventory of numeric groups "from the pre-signal snapshot". The implementation seeds `tracked_groups` from `observed_groups()`, which returns the root PID plus every PGID ever recorded in `tracker.identities`, then adds current pre-signal live targets. Cleared anchors do not erase historical identities. My probe `candidate_inventory_historical` recorded root 970200 and detached leader 970300, let the live-target view clear the vanished leader anchor, and then found live targets only for 970200 while `observed_groups()` still returned `[970200, 970300]`. Thus the diagnostic is a cumulative set of observed candidate groups frozen at pre-signal time, not strictly rows present in the single pre-signal `ps` snapshot.

**Why P3:** The same documentation explicitly says this field is only a candidate inventory, not a list of verified anchors and not proof that every entry was signalled. Actual signals come from the separate verified target set/fallback, and a vanished or unverified PGID is not made a target by appearing in this diagnostic. The naming/invariant is net safe and fail-closed. This is a precision correction, not a cleanup or eligibility defect.

**Suggestion:** Describe the field as the accumulated observed candidate groups frozen at pre-signal time (including prior observations retained as candidates), or optionally seed the diagnostic strictly from the current snapshot. No Round-12 blocking change is required.

## What I verified

### 1. Root verification state machine and invariants

Inspection of `Tracker.observe`, `_live_owned_targets`, `_record_root_verification`, `_wait_until_gone`, and `supervise_process` (`tools/parity_witnesses/runtime_witness_runner.py:871-1530`) confirms:

- Root identity starts with `rootAnchorCaptured=False` and `rootAnchorState="never_verified"`. It is captured only while the supervisor's own original `Popen` reports live (`proc.poll() is None`) and a same-sample live row positively matches `pid == pgid == root_pid` with its `ps` start. A failed or non-live poll does not discover new root/descendant identities or anchors.
- A captured root anchor is cleared to `verified_empty` only when the complete live-target view has no members and the original child has exited. Anchor expansion is gated on identity match; a visible leader mismatch revokes it. After verified-empty clearing, later numeric-PGID reuse is not targeted by the cleared anchor.
- `_record_root_verification` sets `rootIdentityVerified = bool(captured and not revoked)`. It also emits `rootAnchorCaptured`, `rootAnchorState`, and either `rootUnverifiedReason="transientSnapshotOrFastExit"` or `"rootIdentityMismatchRevoked"`, preserving an earlier `observationError`. `rootIdentityVerified: true` means identity was established and not revoked; it is not a synonym for cleanup success, and it can coexist with a `termination_failed` diagnostic while `groupGone` remains false.
- A normal exit whose root was never verified or was revoked is not allowed to claim verified group cleanup. If residual cleanup occurred but the root stayed unverified, `verifiedResidualTargetsGone` can record that narrower fact while the outcome remains `root_group_unverified` and `groupGone: false`.
- The owned test module exercises these rules, including a verified-empty cleared anchor not revoking on old transient error, a real first-sample transient failure leaving a survivor, and real worker-handshake outcomes.

My probes drove both the tracker helpers and real `supervise_process` workers:

| Probe | Independent observation |
| --- | --- |
| `tracker_transitions` | Live root capture gave `captured=true`, `state=anchored`, `rootIdentityVerified=true`; exit/clear gave `verified_empty` with verification retained. |
| `revoked_root` | Mismatched visible root identity gave `captured=true`, `state=revoked`, `rootIdentityVerified=false`, `rootIdentityMismatchRevoked`, dispatched no signals. |
| `detached_anchor` | An observed detached leader's anchor targeted its numeric PGID and an unsampled same-group survivor after the leader exited; the survivor was not mislabeled as an exact observed PID identity. |
| `anchored_normal_ok` | Real anchored normal exit produced `status=ok`, `groupGone=true`, `reaped=true`, captured true, final state `verified_empty`. |
| `anchored_forced_timeout` | Real anchored inactivity timeout produced `status=timeout`, `timedOut=true`, `groupGone=true`, `reaped=true`, final state `verified_empty`. |

### 2. Forced fallback is confined to the supervisor's own unreaped live `Popen` root

`_signal_owned_targets` (`tools/parity_witnesses/runtime_witness_runner.py:1188-1250`) takes `fallback_root=True` only in the forced-termination branch at `:1415` and `:1418`, reached for `inactivity`, `hard_ceiling`, or `output_limit`. Before any direct root signal it rechecks the original `Popen` (`proc.poll() is None`), refuses a visibly revoked root, and avoids duplicate signalling when verified targets already include `root_pid`. It issues `os.kill(root_pid, sig)` for the individual PID, never adds `root_pid` to a numeric PGID expansion, and refuses unsuitable PIDs. Normal-exit residual cleanup passes no fallback; a normal unverified/revoked exit cannot use this path.

Independent real-process observations:

- With every process-table probe injected as unavailable, forced inactivity and hard-ceiling workers were still terminated directly by the individual-root fallback (`termSent=true`, reaped returncode `-15`) without ever claiming verified group cleanup. Hard-ceiling worker made captured progress every 25 ms with a 220 ms ceiling and still hit `reason=hard_ceiling`, `timedOut=true`.
- With probes unavailable and a root that ignored SIGTERM while writing beyond the capture cap, `output_limit` escalated to direct-root SIGKILL (`killSent=true`, `forcedKill=true`, returncode `-9`, partial stdout retained with truncation), reported `timedOut=false`, and stayed non-ok with `groupGone=false`.
- In `forced_unverified_then_recovered`, snapshots failed until the first signalling attempt and recovered before escalation. The direct TERM/KILL fallback still reaped the root, yet because root capture had never succeeded the final result remained `root_group_unverified`, `groupGone=false`, `reaped=true`, `rootIdentityVerified=false`, `rootAnchorState=never_verified`. The implementation does not upgrade an unverified root to success merely because its own fallback worked.
- When snapshots could never confirm disappearance/reaping, the outcome was `termination_failed`, not `root_group_unverified` or success.

### 3. Non-ok statuses are honest and diagnostically distinguishable

| Real-worker probe | Final status and key fields |
| --- | --- |
| Normal exit; root spawns same-group survivor; first snapshot fails transiently | `root_group_unverified`, `reaped=true`, `groupGone=false`, `captured=false`, `never_verified`, `transientSnapshotOrFastExit`, term/kill/residual flags false; survivor was independently confirmed alive after the outcome, then cleaned by the probe. |
| Normal exit; anchor captured then visible root row mismatches | `root_group_unverified`, `reaped=true`, `groupGone=false`, `captured=true`, `revoked`, `rootIdentityMismatchRevoked`, no signal attempted. |
| Forced inactivity, probes never succeed, root reaped by fallback | `termination_failed`, `groupGone=false`, `reaped=true`, `timedOut=true`, `never_verified`, `transientSnapshotOrFastExit`, original `observationError` preserved. |
| Forced hard ceiling, probes never succeed, root reaped by fallback | `termination_failed`, `groupGone=false`, `reaped=true`, `timedOut=true`, `reason=hard_ceiling`, same honest never-verified diagnosis. |
| Forced output limit, probes never succeed, root ignores TERM then killed | `termination_failed`, `groupGone=false`, `reaped=true`, `timedOut=false`, `reason=output_limit`, truncated stdout retained. |
| Forced output limit, probes fail then recover, root reaped by fallback | `root_group_unverified`, `groupGone=false`, `reaped=true`, `timedOut=false`, never captured, `observationError` preserved. |

So `rootIdentityVerified`, `rootAnchorCaptured`, `rootAnchorState`, `groupGone`, `reaped`, `timedOut`, and `observationError` each answer their documented question. The doc's disclosed fail-closed early-exit limitation is real and accurately reported: the non-ok status is not proof of cleanup.

### 4. Receipt group-only scope versus runtime observed supervision and residual limits

- Receipt producers disclose `processGroupSupervised: true` and `processGroupScope` for the fresh owned process group (`tools/parity_evidence/receipts.py:1538`). Neither that metadata nor the controlling docs claim a broader process-tree guarantee; `README.md:429-430` and `docs/platforms/dsh.md:574-575` expressly disclaim `processTreeSupervised`.
- The runtime supervisor is a separate observed-descendant mechanism. Its default 100 ms sampling, identity anchoring, detached-leader handling, verified-empty clearing, forced live-root fallback, and explicit portable `ps`/`killpg` limits are stated at `README.md:424-503`, `docs/platforms/dsh.md:570-581`, and plan Revision 14 §23 at `docs/plans/dsh-behavioral-parity-remediation.md:865-953`. Inspection and probes found no wording that turns sampling into universal containment.
- The docs explicitly preserve all three material residuals: a descendant detached and orphaned wholly between samples can survive under `ok`; an early exit or transient first-sample failure can leave a quiet same-root-group survivor under non-ok `root_group_unverified`; and a verified-empty numeric PGID recycled to an unrelated group whose new visible leader also exits between snapshots can be indistinguishable under portable `ps`/`killpg`, with bounded kernel TOCTOU exposure. `ps lstart` is described as a textual portable marker, not a `pidfd`/`cgroup` ownership handle.
- The candidate diagnostic's accumulation wording is the only precision gap I found (R12-ARCH-P3-01 above); it does not broaden any cleanup claim.

### 5. Governance static eligibility, F-TR-01 truth, and matrix/docs coherence

- `python/src/pact_harness/conformance/gates.py` parses and statically validates the declared matrix; `evaluate_matrix` checks parity/blocker relations (including `promoted_without_parity` and `ineligible_without_blocker`) and reports the declared eligibility. It does not read receipt coverage or compute eligibility from the runtime inventory. Consistent with F-TR-01, audit success does not justify `eligible: true`; stale evidence does not rewrite live gate behavior.
- `docs/conformance/gate-matrix.json` retains the actual static states: `merge_guard_pre` is `enforce`/`proven` with `eligible: true`, while `acceptance_stall_launcher`, `validate_handoff`, `worktree_guard`, and `pin_caps_gate` remain shadow/blocked-or-absent and ineligible. Their witness text scopes deterministic evidence to exactly what was exercised and states that matching receipts cannot establish live installed-host graceful steering, SubagentStop inputs, or unproven hook-host facts. Promotion of `merge_guard_pre` does not rewrite those limits.
- The controlling wording in `README.md:424-503`, `docs/platforms/dsh.md:472-514` and `:570-581`, and plan Revision 14 §23 is coherent: eligibility of `merge_guard_pre` is justified only by the final official emitted-and-audited Round-12 runtime receipt matching all 801 predicates across the full 27 unique arms on the exact frozen source; D7's 209 predicates and F05's deterministic boundary likewise cannot prove installed live host graceful end or steering. Earlier plan addenda are explicitly marked historical and superseded by Revision 14 §23, including the older apparent "current Round-8/9/10/11" eligibility sentences; they are not the controlling contract.
- The docs do not claim a fresh complete Round-12 passing count: `docs/platforms/dsh.md:508` describes Round-12 additions to the owned runtime module and calls older test totals dated development observations only. My fresh runs below are review evidence, not official receipt counts or a promotion oracle.

## Commands and observations

- `python3 -m pytest python/tests/test_parity_runtime_witnesses.py -q --disable-warnings` from the frozen worktree: **43 passed, 1 warning in 141.97s**. Warning was the third-party `pytest_asyncio` deprecation notice.
- `PYTHONPATH="$PWD/python/src:$PWD" python3 -m pytest python/tests/test_gate_matrix.py python/tests/test_claim_matrix.py python/tests/test_docs_claims.py python/tests/test_docs_evidence_ledger.py -q --disable-warnings --tb=line`:
  - First observation during official emission: 111 passed, 5 failed (three fresh-receipt binding mismatches, two excluded-sidecar/fingerprint pin alerts).
  - Later observation as evidence files advanced: **114 passed, 2 failed in 35.71s**. The only remaining failures were `test_claim_matrix.py::test_claim_corrections_sidecar_binds_frozen_truth_and_final_receipts` and `::test_stale_receipt_or_code_hash_cannot_keep_eligibility`, both reaching the transitional stale-sidecar branch while the excluded closure snapshot still held an older freeze. The tracked source fingerprint matched the current frozen fingerprint at both checks.
  - These transient failures are recorded as an observed mid-emission state, not as a Round-12 product defect or as a successful sidecar certification. I did not modify tests, evidence, closure files, or any tracked file.
- Independent probe harness: `/tmp/r12-arch-probes.py` (outside the repository), executed with worktree `PYTHONPATH`; all eleven probes completed and their controlled mocks were restored. Probe children were killed/reaped and temporary directories removed. Post-probe checks: `git rev-parse HEAD` unchanged; `git status --short --untracked-files=no` and `git diff --stat` empty; no probe process or temp directory remained.

## Residuals and boundaries

- Only the assigned excluded report was written by this reviewer. Tracked source, tests, evidence, E files, and closure artifacts were not edited and no commit was made.
- Official Round-12 receipts, final audit outcome, sidecar binding, and zero-residual closure remain the lead's / evidence owners' to establish from the completed emission. This review does not certify them.
- The implementation remains bounded observed supervision, not universal containment or PID/PGID-reuse immunity, as its docs already disclose.