# Round-10 independent test, coverage, hermeticity and claim-truth review — r10-test-reviewer

**Status:** complete review of frozen tracked HEAD 73550b88ec8c3159dad24bbbf8be8fb656fcdc0a; owner-handoff writeup, not self-completed.
**Report written:** 2026-12-17T22:36Z (excluded from the tracked source fingerprint).
**Scope:** independent read-only review for Round 10 of tests, coverage, hermeticity and documentation truthfulness. The only worktree file written is this excluded report. No tracked source, test, docs, official evidence, sidecar or closure file was edited, staged or committed.

## 1. Verdict

**NOT READY for zero-residual closure of frozen HEAD 73550b88.** No P0 or P1 defect was found in the reviewed Round-10 additions. One actionable P2 safety and truthfulness defect is confirmed by direct, independent function-level probes: **F-R10T-01 — bare numeric PGID ownership in runtime_witness_runner.py can target an unrelated process after OS PID/PGID reuse, and the new safety claim expressly denies that possibility.**

The owned suites for the new nested-consent and process-supervision behavior are substantively stronger and pass: the full JS suite has 489/489 passing tests, receipts.py tests 39/39, and runtime_witness_runner tests 32/32. The green tests do not witness the unsafe transition. The one runtime test about stale PID targeting seeds identities but never engages a group or calls the function under review. Direct probes of the production targeting function show that a numerically reused PGID is selected for SIGTERM and SIGKILL with no error. This is a narrow race requiring process exit and numeric reuse in an unsampled interval, hence P2 rather than P0/P1; it is nevertheless a destructive false-positive path and directly falsifies a stated safety guarantee, so it must be fixed or explicitly disclosed before a READY/closed verdict.

| Class | Count | Disposition |
|---|---:|---|
| P0 | 0 | none found |
| P1 | 0 | none found |
| P2 | 1 | F-R10T-01: numeric PGID reuse across samples selects unrelated live processes for termination; root-group path has the same weakness |

The independent Round-10 architect report found READY. That conclusion is respected as that reviewer's verdict, not treated as an oracle; this fresh probe identifies a path its report did not cover.

## 2. Baseline, official evidence and disk reconciliation

- Worktree: /Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16. git rev-parse HEAD returned 73550b88ec8c3159dad24bbbf8be8fb656fcdc0a before and after the executed suite phase. Parent is e6ca96a9701d8df6b51b1e23f300234e403c8419. The tracked Round-10 diff is 15 files, 1680 insertions and 823 deletions. git status showed no modified tracked paths, only untracked excluded review/closure artifacts.
- Official Round-10 emission was in progress concurrently. It is excluded, untracked and NOT accepted as an oracle by this review. No official receipt was generated or edited here, and no conclusion below relies on a Round-10 closure claim.
- At 2026-12-17T22:35:56Z the excluded claims sidecar docs/review/dsh-parity-remediation-2026-12-17/claims/claim-corrections.json was still the Round-9 artifact: mtime 2026-12-17T16:42:55Z local, generatedAtUtc 2026-12-17T21:42:55.671Z, plan Revision 11, bound to HEAD e6ca96a9… and sourceTreeSha256 987cdd6f…/345, audit run final-round9-987cdd6f. The official manifest/audit were being rewritten during this interval. That explains the two matrix-test failures below as stale excluded evidence relative to the frozen Round-10 commit, not as a tracked Round-10 product defect. The failures must not be reported as an all-green matrix run.

## 3. F-R10T-01 — P2: numeric PGID reuse selects unrelated processes for termination

**Severity: P2.** Exploitation or accidental impact requires an OS numeric PID/PGID reuse within the interval between process samples (the default sampling interval is documented as 100 ms). It is not ordinary installed-model input and is not a deterministic ordinary successful run. It is still a concrete destructive false-positive path: cleanup may signal a process the witness does not own. The explicit promise that stale/mismatched identity prevents this is false. The severity is comparable to prior hardening/documentation P2 findings, not the reachable ordinary-input P1 class.

### 3.1 New engaged-group branch: recorded identity discarded when selecting targets

Location: tools/parity_witnesses/runtime_witness_runner.py, _live_owned_targets and _signal_targets.

- Lines 1031–1040 do check exact identity while discovering groups: tracker.engaged_groups is updated only when both PID and start identity match an already owned record.
- Lines 1041–1047 then select targets by numeric group alone. For each pg in list(tracker.engaged_groups), the function looks up live_by_pgid.get(pg, []); if there are no members it discards pg and continues, otherwise it adds pg to groups and adds every current member's PID to pids. It never compares those members' start identities with the recorded owned identities.
- The discard is therefore only observable if a sample captures the interval while the group is empty. If the owned process dies and the OS reuses that numeric PGID for an unrelated process entirely between samples, the next sample finds nonempty membership and keeps the stale numeric PGID. A mismatched start identity on the newcomer cannot help because that branch no longer consults identities.
- Lines 1060–1080: _signal_targets issues os.killpg(pg, sig) for the selected numeric groups and then os.kill(pid, sig) for selected PIDs. Both timeout cleanup (around lines 1213–1230) and normal-exit residual-member cleanup (around lines 1240–1265) use this targeting path.
- The new docstring around lines 1008–1010 says an empty group is discarded so later group-id reuse is never treated as ours. That is true only when an observed sample sees the empty interval. It is not a guarantee against reuse between samples.

### 3.2 Independent executable probe — new branch

An inline Python probe imported the pinned production module with bytecode writing disabled and called its real tracker.observe, _live_owned_targets and _signal_owned_targets. Only the process snapshot was injected, to model two legal states without depending on real OS timing. It used numeric root PID 999999 and detached child PID/PGID 555555.

1. First snapshot: root {pid:999999, ppid:1, pgid:999999, state:S, start:T0} and owned detached child {pid:555555, ppid:999999, pgid:555555, state:S, start:T1}. The live root poll returned None. tracker.observe() observed both.
2. First _live_owned_targets returned groups [555555, 999999], pids [555555, 999999], error None; engaged_groups was [555555]. This correctly identifies the two observed owned groups.
3. Between snapshots both owned processes vanish without an empty observation. The second snapshot contains only an unrelated new-session process {pid:555555, ppid:1, pgid:555555, state:S, start:T2}. The root poll now returns 0, standing for the exited owner.
4. Second _live_owned_targets returned groups [555555] and pids [555555], error None, with engaged_groups still [555555]. The tracker still held the original identity start T1 while the observed group member's start was T2. The mismatch did not filter it out.
5. Only _signal_targets was replaced with a recorder (no real signals were sent). Calling the production _signal_owned_targets for SIGTERM and SIGKILL returned True for both. Captured invocations were:

    [[[555555], [555555], "SIGTERM"], [[555555], [555555], "SIGKILL"]]

This establishes that production cleanup would direct both killpg(555555) and kill(555555) at the unrelated reused process. The recorder intentionally prevented harm. The target selection itself, the identity mismatch in state, and the return value are from unmodified production functions.

### 3.3 Root-group path has the same numeric reuse defect

A second probe exercised the earlier root-group branch in the same functions, without any prior observed identities. The tracker was fresh. Root PID was 999999. Its poll already returned 0 (exited/reaped), and the only snapshot row was an unrelated new-session process {pid:999999, ppid:1, pgid:999999, state:S, start:T2}. The production _live_owned_targets returned groups {999999}, pids empty, error None. It does not require an identity match against the root's recorded start. Replacing only _signal_targets with a recorder, production _signal_owned_targets for SIGTERM returned True and captured [[[999999], [], "SIGTERM"]]. An empty PID set does not protect the unrelated group because killpg is called for each selected group.

The root branch precedes the new engaged_groups logic, but it is the same unsafe ownership model and the new Round-10 documentation repeats the root-group safety promise. Treat these as two paths of one finding, not two inflated findings.

### 3.4 Why the green tests do not cover this

- python/tests/test_parity_runtime_witnesses.py:766 cleans a really observed detached stubborn grandchild after that same parent's normal exit. This is useful real-process coverage of the positive path; it never transitions from an observed owned group to an unsampled reuse by an unrelated process.
- :806 deliberately models a detached orphan spawned between samples and left alive after the reported bound; the test expects ok and then kills the orphan in its own cleanup. It establishes an honest disclosure of a false-negative survivor, not safety from false-positive targeting.
- :845 test_live_owned_targets_never_targets_reused_pid_or_unrelated_group writes tracker.identities directly and never calls observe or _live_owned_targets to engage a group. Its stale PID 555555 belongs to a DIFFERENT numeric group 777777, while the live exact-owned PID 556556 remains. The expects-only-556556 assertion exercises exact identity filtering. It never puts an unrelated live process in a previously engaged numeric PGID, so the engaged_groups loop is not exercised in that state.
- :875 covers snapshot acquisition failure yielding observation_failed rather than a false clean result. The full 32-test runtime suite also checks other real behavior, but none refutes the direct function evidence above.

### 3.5 Contradicted documentation and scope

- docs/platforms/dsh.md:599–604 says the runtime witness continuously samples by default at 100 ms, records PID plus start identity, and that stale mismatched start identities and unrelated groups are not signalled. It also asserts root fresh owned group cleanup with live members sharing pgid equal to root PID. The probe falsifies the unqualified safety implication during unsampled reuse.
- README.md:431–440 repeats the same protection and root-group claim.
- docs/plans/dsh-behavioral-parity-remediation.md:784 (retained historical wording) and :848 in the Revision-12 section repeat it. Revision 12 controls.
- The nearby disclosure at docs/platforms/dsh.md:607–609 covers only a detached orphan that survives wholly between samples (a false negative, reported status ok). It does not disclose that numeric PGID reuse can produce a false positive against an unrelated process. The receipts.py documentation is narrower and honest about fresh-group-only containment, but the runtime witness/dsh/README/plan promises are not so scoped.
- Existing JS/evidence/runtime status being green is therefore not evidence for this property. The new runtime test should include the transition observed live → empty or reused unseen → next snapshot belongs to an unrelated process with same numeric PGID/root group, and assert no groups or PIDs are returned and neither killpg nor kill is called.

### 3.6 Remediation direction (not implemented by reviewer)

Ownership must follow exact recorded identities, not membership in a stale numeric group. For still-live recorded identities, map PID to its current snapshot row, verify PID plus start identity, and signal only exact verified targets. Do not add every member of an engaged numeric PGID by group id alone. For the root branch, require a positive identity observation and do not trust a numeric group after exit/reap. If portable group signalling cannot close the unsampled reuse window for descendant cleanup, either use a stronger lifecycle primitive where available (for example pidfd/cgroup/job-object style ownership, as supported by host) or truthfully narrow the guarantee to what the implementation can ensure. Add regression tests for both branches, plus docs/plan/README corrections. A docs-only disclosure could make the claim honest but leaves the destructive path; an ownership-bound fix is preferable.

## 4. Test adequacy of the remaining Round-10 changes

| Surface | Assessment |
|---|---|
| Nested AskUserQuestion accessor refusal | Substantively covered by seven new JS tests. They exercise getters at nested questions/options/answers/selected index slots, a selected-answer toggle between No/Yes that is never invoked and never mints, throwing nested getters never escaping normalizeArguments/pre or post, and proxy/custom-prototype/sparse/extra/symbol/accessor non-enumerable hostile shapes rejected with zero side effects. Plain frozen/null-prototype controls check truthful pinned mint/no-mint. |
| Raw answer ID integrity | Covered as whole-bundle fail-closed for empty, malformed, duplicate and unknown raw answer IDs, including both answer-order variants according to the test table; distinct known-ID controls still approve. New real pinned merge_guard_sequence tests check defective inputs mint or consume nothing and deny merge while distinct known IDs approve. Existing honest single-select/multi-select/Recommended/global offered-label collision tests remain. No new defect found in these additions. |
| Receipts-owned supervision | receipts.py adds explicit fresh-group scope and failure propagation; tests cover real stubborn in-group members on timeout and normal exit, in-group lingerer cleanup, and a detached new-session writer not being reaped. Cleanup death cannot be confirmed -> nonzero ProcessCleanupError, scratch preserved, and producer-owned group cleanup is separately witnessed. The comments/docs explicitly limit the portable guarantee to group members and exclude setsid/start_new_session descendants. All 39 evidence tests passed. Static reading and the green independent run do not purport to prove arbitrary process-tree containment. |
| Runtime witness observed cleanup vs unobserved survivor | Real test :766 meaningfully confirms cleanup of an observed detached stubborn grandchild. Test :806 documents the between-sample orphan's limits. These are good complementary tests, but their scope is false negatives and normal cleanup. The safety guarantee about unrelated live groups is not established; F-R10T-01 is the counterexample. |
| Revision-12 docs, matrices and census | Owned docs/claims tests pass 41/41 combined and the ledger census matches a fresh 1347-test collection. Claim/gate matrices were updated for Round 10. However these are textual/structural assertions, not semantic proof of the signal-safety prose; the confirmed contradiction above survives all green docs assertions. The matrix suite's two failures are confined to stale excluded sidecar/current receipt binding, explained in §2 and §5, not a claimed pass. |

## 5. Tests actually executed, with results

| Scope / command | Result and interpretation |
|---|---|
| Full JS suite: cd adapters/dsh && node --test test/*.test.js, with short isolated scratch HOME/TMPDIR/XDG/Git config under /tmp/r10t and Node v26.13.1 | Exit 0. tests 489, suites 0, pass 489, fail 0, cancelled 0, skipped 0, todo 0, duration_ms 29287.617291. Includes Round-10 tools.js normalization tests and real pinned hook/worker tests. Full test output log /tmp/r10t/logs/node-full.log. |
| python/tests/test_parity_evidence.py (targeted pytest, clean PYTHONPATH to worktree python/src and worktree root) | Exit 0, 39 passed, 1 warning in 91.82s. Covers the revised receipts supervision tests. |
| python/tests/test_parity_runtime_witnesses.py (targeted pytest, same import path) | Exit 0, 32 passed, 1 warning in 66.85s. Covers real detached/ignored cleanup and disclosed unobserved orphan; does not cover F-R10T-01. |
| python/tests/test_docs_claims.py plus python/tests/test_docs_evidence_ledger.py | Exit 0, 41 passed in 3.83s. |
| python/tests/test_claim_matrix.py | Exit 1, 73 passed, 2 failed in 1.11s at the recorded snapshot. Both failures are stale excluded Round-9 sidecar/evidence bindings: test_claim_corrections_sidecar_binds_frozen_truth_and_final_receipts expected receiptSha256 a5b63d… versus current 69b5f4f0…; test_stale_receipt_or_code_hash_cannot_keep_eligibility found baseline sourceTreeSha256 8b331963… differs from stale sidecar 987cdd6f… and current. Not a green matrix result; attributed to ongoing official emission, not charged as a tracked product defect. |
| PYTHONPATH=$PWD/python/src:$PWD python3 -m pytest python/tests --collect-only -q, clean environment | Exit 0, 1347 tests collected in 0.48s. Matches P8_COLLECTED=1347 at python/tests/test_docs_evidence_ledger.py:103 and the single documented skip at lines 1390–1396, implying 1346 passed when the ledger suite is green. No full 1347-test Python execution is claimed. |

Hermeticity: Node ran under the short isolated scratch described above (an earlier longer scratch hit the documented worker socket path limit, so the suite was rerun with the short path and passed all 489). Python probes ran with PYTHONDONTWRITEBYTECODE=1 / -B to avoid writing bytecode into the frozen tree. The reviewer did not write official evidence, host configuration, credentials, tracked tests, or commits. Concurrent untracked evidence emission was outside this reviewer's actions. No full installed-model live run or real destructive signal experiment was performed.

## 6. Limitations

- F-R10T-01 is proved by the real production targeting functions on injected legal process snapshots, with signalling captured rather than delivered. The race itself was not left to wall-clock chance; no real process was intentionally signalled. This proves the function's output and intended signal calls; it does not claim a measured field occurrence or ordinary-input reachability.
- Coverage review combined direct source/test inspection with the listed executions. It did not rerun Round-10 official runtime-witness emission, validate closure claims, or treat another reviewer's READY as proof. Full Python suite, Windows pwsh execution, and official receipt generation remain outside this run.
- The report and handoff are the deliverable. No remediation was attempted; the lead/owner should assign a fix or explicit claim narrowing and then require a fresh candidate with focused regression tests and updated evidence.
