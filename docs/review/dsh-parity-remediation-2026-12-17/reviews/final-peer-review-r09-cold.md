# Round-9 cold review — residual-process supervision and detached descendants

Reviewer: anonymous non-PACT cold reviewer (r09-cold-reviewer), diff-only cumulative origin/main..e6ca96a.
Archived by lead from the reviewer's closing message. This excluded report is historical candidate evidence; a Round-10 source freeze and fresh reviews are required.

## P2-01 — Residual-process detection misses descendants that leave the root process group

### Locations

- tools/parity_witnesses/runtime_witness_runner.py:1062-1108 — supervise_process normal-exit branch
- tools/parity_evidence/receipts.py:917-1008 — _stop_owned_process / _run_owned_process; same group-only logic is embedded in PROBE_RUNNER at :560-592

### Expected

The new supervisor refuses ok when the driver leaves residual work. The receipts runner confirms its "complete tree" is dead before returning or removing scratch (receipts.py:973-979, docs/plans/dsh-behavioral-parity-remediation.md:784). The runtime runner only snapshots descendants before signalling on the timeout branch (:1066-1073); normal exit checks only tracked_groups={root_pid} and tracked_pids={root_pid} (:1062-1063, :1090). The receipts implementation likewise only signals and polls killpg(p.pid, …).

### Concrete repro

1. supervise_process ran a child that started a sleeping grandchild with start_new_session=True and stdio redirected to /dev/null, then exited normally. It returned {"status": "ok", "groupGone": true, "residualGroupFound": false} while the detached grandchild remained alive. Repro: /tmp/r09-cold-review/repro_detach.py.
2. _stop_owned_process received an already-exited leader with the same detached-grandchild setup. It returned True while the grandchild remained alive in its own process group. Repro: /tmp/r09-cold-review/repro_receipts_detach.py.

Both repro grandchildren were killed after observation.

### Actual impact

A process that calls setsid/start_new_session is no longer in the checked group or descendant snapshot. On normal exit the supervisor falsely reports clean completion; receipts cleanup can confirm success and permit scratch removal while a detached writer still lives. Timeout cleanup catches an already-detached descendant in supervise_process, but not one whose intermediate parent exited first; receipts' group-only cleanup does not catch detached descendants at all. Severity P2: the demonstrated gap is in evidence-harness cleanup guarantees rather than live hook parity or user-data handling.

## Otherwise

No P0 or P1 findings confirmed. The Round-9 AskUserQuestion whole-bundle identity, recommended-suffix handling, collision-safe tagging, TaskCreate projection, and SendMessage/stop_agent argument projections checked out against installed rc.4 code without a confirmed defect. The full hermetic adapters/dsh suite passed 482/482 with zero skips; targeted normalization/worker tests passed 63/63. No tracked files or official artifacts were modified. Note: python/tests/test_gate_matrix.py was already modified in the shared worktree during review; that change was not made by this reviewer.
