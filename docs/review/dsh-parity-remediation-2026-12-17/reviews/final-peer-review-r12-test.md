# Round-12 Independent Test and Truth Review

- **Status:** COMPLETE — READY from the test/truth perspective, with no P0/P1/P2 finding.
- **Reviewer:** r12-test-reviewer (pact-test-engineer), fresh independent Round-12 peer reviewer (task-238).
- **Written:** 2026-12-17 (America/New_York).
- **Target:** frozen worktree `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16`, branch `fix/dsh-parity-remediation-2026-12-16`, tracked HEAD `44939602ba77926e36e40c41cbca3a297f8a9c55`.
- **Source binding:** lead-supplied fingerprint `34aeb6d069362e12e6bfba75d1bd734da13bd357da686bb0ad8e2bb1705d5fa8` / 345 files. I also ran `tools.parity_evidence.receipts.source_tree_fingerprint` independently on the frozen worktree and obtained the same sha256, fileCount 345, over the canonical `trackedAndUntrackedNonIgnoredPaths` scope (346 paths before exclusion of the untracked review tree and the two excluded closure files).
- **Mode:** read-only verification. I made no tracked/product/evidence/closure edit and no commit, and emitted no official receipt. I wrote only this excluded report; exploratory scripts and logs stayed under `/tmp/r12-test-reviewer/`. Concurrent excluded emissions belong to their owners and were not treated as oracle.

## Verdict

| Severity | Count | Blocking? | Disposition |
| --- | ---: | --- | --- |
| P0 | 0 | — | None found. |
| P1 | 0 | — | None found. |
| P2 | 0 | — | None found. |
| P3 / advisory | 2 | No | Regression-test coverage gaps only; both observed supervisory behaviors work under independent probes. |

The four Round-12 runtime tests are genuine tests of the corrected contract and pass independently; the full runtime-witness module's 43-test census is intact. Truth-test changes preserve the prior controls and add Round-12 negative controls rather than weakening assertions. README, DSH platform documentation and matrices now describe verified-anchor group targeting, unverified-root fail-closed status, candidate-inventory semantics and explicit residual limits accurately. The three truth-suite failures seen before official Round-12 emission are the expected strict freshness guards on stale Round-11 bindings, not defects.

## Nonblocking test-coverage notes (P3 advisory)

### P3-TR-R12-01 — Healthy verified-anchor `output_limit` outcome is not pinned by an in-tree test

**Location:** `python/tests/test_parity_runtime_witnesses.py:1540` (`test_round12_real_output_limit_snapshot_unavailable_direct_pid_fallback_reaps_root`).

The new real `output_limit` test deliberately makes process snapshots unavailable (`:1541`, `:1572`), so it drives the never-verified/group-absence-unconfirmed branch (`termination_failed`). I found no in-tree Round-12 test that keeps a healthy verified anchor and asserts that the output cap still reports `status=output_limit`, `timeoutReason=output_limit`, `timedOut=false` while cleanup uses the verified anchor. This is a regression-coverage gap, not a behavioral defect.

I independently exercised the happy anchored branch through the public `supervise_process` with a real Python root that ignores `SIGTERM`, writes 8192 bytes with `max_capture_bytes=128`, and sleeps (`/tmp/r12-test-reviewer/probe_output_limit_anchor.py`). Observed: `status=output_limit`, `timeoutReason=output_limit`, `timedOut=false`, `returncode=-9`, `stdoutTruncated=true`, `rootAnchorCaptured=true`, `rootAnchorState=verified_empty`, `rootIdentityVerified=true`, `groupGone=true`, `reaped=true`, `termSent=true`, `killSent=true`, `forcedKill=true`, `durationMs=1692`. `treeSnapshot.groups=[root_pid]` was only the candidate inventory. The run left no worker behind. A small deterministic or real test pinning these healthy-anchor fields would protect the branch; its absence does not invalidate Round-12 claims.

### P3-TR-R12-02 — Revoked normal-exit public result and one forced never-anchored branch are covered at helper level, not end-to-end

**Location:** `python/tests/test_parity_runtime_witnesses.py:1087` (revoked diagnostic from `_record_root_verification`), `:1028` (parent/direct-PID unit test), and `:1397` (Round-12 deterministic helper-level state/clearing assertions).

The in-tree revoked-anchor assertions I found validate the helper's diagnostic dictionary rather than the public `supervise_process` result for a normal exit after a visible root mismatch. Likewise, I did not find a public-path test for a forced never-anchored run whose probes later confirm the root gone/reaped and therefore report `root_group_unverified` instead of `termination_failed`. The never-anchored normal fast-exit branch is exercised end-to-end at `:1465`, and the fail-closed forced `termination_failed` branch is present in earlier tests.

I independently probed the revoked normal-exit public path by wrapping snapshot rows to show a mismatched root-leader identity and running a real root to normal exit (`/tmp/r12-test-reviewer/probe_revoked_exit.py`; this is a synthetic visible-mismatch witness, not a forced kernel PID reuse). Observed: `status=root_group_unverified`, `returncode=0`, `timedOut=false`, `rootAnchorCaptured=true`, `rootAnchorState=revoked`, `rootIdentityVerified=false`, `rootUnverifiedReason=rootIdentityMismatchRevoked`, `groupGone=false`, `reaped=true`, `termSent=false`, `killSent=false`, `forcedKill=false`, with no residual signal targets. The behavior matches the documented fail-closed contract; adding a public-path regression test would make it harder to lose. I did not independently drive the second forced branch; this note rests on code/test inspection only.

## Round-12 runtime test adequacy

| Test (line) | What is exercised | Independence limit |
| --- | --- | --- |
| `test_round12_never_anchored_root_is_deterministically_distinct_and_cleared_anchor_stays_ok` (`:1397`) | Deterministic tracker/helper witness: never-anchored root diagnostics are distinct from verified-empty, a cleared anchor keeps truthful `rootIdentityVerified:true`/`verified_empty`, and revocation/clearing semantics remain explicit. | Synthetic processes/snapshots; not a real signal run. |
| `test_round12_real_controlled_transient_first_sample_failure_fast_exit_is_root_group_unverified` (`:1465`) | Real controlled transient first-sample probe failure with a fast normal exit; pins non-ok `root_group_unverified`, `rootAnchorState=never_verified`, return code 0, and that no cleanup fallback is promoted from a normal exit. | Observation failure is deliberately injected; proves honest fail-closed reporting, not containment of a quiet survivor. |
| `test_round12_real_output_limit_snapshot_unavailable_direct_pid_fallback_reaps_root` (`:1540`) | Real output-limit path with snapshots unavailable; asserts individual-PID fallback does not become numeric-PGID fallback, reports output-limit timeout semantics, and retains honest `termination_failed`/`never_verified` group diagnostics after root reaping. | Snapshot failure injected; does not exercise healthy anchored output-limit success (covered independently above). |
| `test_round12_anchored_root_normal_exit_cleans_unobserved_same_group_survivor_truthfully` (`:1585`) | Real owned root and same-group survivor that is not observed as a descendant before the anchored root exits normally; pins verified anchored-group cleanup, `residual_children`, reaping/group-gone reporting, and truthful anchored diagnostics. | Real processes and real signals; observation handshake is orchestrated in-process. Correctly limited to fresh owned group, not universal process-tree containment. |

The earlier Round-11 real-process tests for live-root direct fallback, snapshot-failure timeout, unsampled anchored survivor cleanup, and explicit recycle/between-sample limits remain collected and green. The new tests do not weaken or replace them. Tests that create `SIGTERM`-ignoring survivors reap/clean them in their controlled cases; repeated runs left no fixture process from this review.

## Independent execution evidence

Environment: `/Users/mj/.pyenv/shims/python3` (Python 3.14.6), pytest 9.2.0, macOS. Pytest CWD was the frozen worktree's `python/`; `PYTHONPATH` was pinned explicitly to `<WT>/python/src` and `PYTHONDONTWRITEBYTECODE=1` avoided worktree bytecode writes.

| Run | Observed result |
| --- | --- |
| Full runtime-witness module: `python3 -m pytest tests/test_parity_runtime_witnesses.py -q --tb=short --durations=12` | **exit 0 — 43 passed, 1 warning in 121.64s.** Saved log: `/tmp/r12-test-reviewer/runtime-witness.log`. Slowest were the pre-existing archive/audit end-to-end call (61.46s) and F-01 real-bridge setup (43.98s). One warning was third-party `pytest_asyncio` loop-scope deprecation. |
| Focused Round-12 rerun: same file, `-q --tb=short -k round12 --durations=8 -p no:cacheprovider` | **exit 0 — 4 passed, 39 deselected, 1 warning in 3.91s.** Calls: anchored survivor 2.21s; output-limit snapshot-unavailable 0.87s; real transient first-sample fast-exit 0.65s; deterministic helper test 0.02s setup. Together with the full run, the four new tests passed twice with no observed flake. |
| Healthy-anchor output-limit independent public-API probe | **exit 0 — `HEALTHY_ANCHOR_OUTPUT_LIMIT_OK`**, fields recorded under P3-TR-R12-01. |
| Revoked normal-exit independent public-API probe | **exit 0 — `REVOKED_NORMAL_EXIT_BEHAVIOR_OK`**, fields recorded under P3-TR-R12-02. |
| Truth suite before official Round-12 emission: `test_docs_claims.py`, `test_claim_matrix.py`, `test_gate_matrix.py`, `test_docs_evidence_ledger.py` | **exit 1 — 113 passed, 3 failed in 8.11s.** All three failures were the strict freshness-bound checks comparing the old official Round-11 baseline `ac8cb03963bc5b44f6a296af3665d741a064d8c70ca339361d8fea715fb60035` / a stale excluded claims sidecar against the live Round-12 candidate fingerprint `34aeb6d069362e12e6bfba75d1bd734da13bd357da686bb0ad8e2bb1705d5fa8`. Expected pre-emission refusal; I make no claim about final signed receipts or sidecar truth from this run. |
| Census / ledger pin | Collected suite count **1358**, matching `python/tests/test_docs_evidence_ledger.py:103` (`P8_COLLECTED = 1358`, Round-11 1354 + 4). Only that delivered-test delta pin changed in the ledger test; `P8_SKIP_INVENTORY` (`:223`) is unchanged because the skip census did not change. Runtime-witness module contributes 43 collected tests. |

The scratch probes were revised during development after harness mistakes (a wrapper initially intercepted the `ps` subprocess instead of the root, and a synthetic row initially vanished at exit). Those were reviewer-script bugs, corrected before the final green outcomes above; they are not product or test failures and are not findings.

## Truth-test and documentation audit

Diff against Round-11 baseline `9fdb95fdf3a213f32fd10f421e2bc0fb8f2d2ec2` covered 11 changed files: `README.md`, `docs/conformance/claim-matrix.json`, `docs/conformance/gate-matrix.json`, `docs/plans/dsh-behavioral-parity-remediation.md`, `docs/platforms/dsh.md`, `python/tests/test_claim_matrix.py`, `python/tests/test_docs_claims.py`, `python/tests/test_docs_evidence_ledger.py`, `python/tests/test_gate_matrix.py`, `python/tests/test_parity_runtime_witnesses.py`, and `tools/parity_witnesses/runtime_witness_runner.py`. Saved diff snapshots are under `/tmp/r12-test-reviewer/`.

- **Precise process-scope claim:** README and `docs/platforms/dsh.md` scope cleanup to the supervisor-created owned process group (`processGroupSupervised:true`, explicit `processGroupScope`), without claiming universal process-tree supervision; a descendant that calls `setsid`/`start_new_session` is not guaranteed covered.
- **Verified versus unverified targeting:** docs explicitly authorize `killpg` against numeric PGID only for a freshly verified anchored group (including unsampled same-group survivors), while the direct forced fallback targets only the live unreaped owned root's individual PID. Wording that the fallback “never signals a numeric PGID” is now explicitly limited to the fallback/unverified targets, not timeout cleanup overall.
- **Truthful root-anchor reporting:** documentation matches the exercised diagnostics for `never_verified`, `anchored`, `verified_empty`, and `revoked`; normal exit after never-verified/revoked root is non-ok `root_group_unverified` with `groupGone:false`, even if observed targets vanish; final snapshot failure reports `observation_failed`; forced never-verified root remains non-ok even when the individual PID was killed/reaped.
- **Candidate inventory wording:** `termination.treeSnapshot.groups` is described as pre-signal candidate inventory seeded with the root/observed groups, not positive `ps` evidence or saved verified anchors. This directly addresses Round-11 P3-TR-R11-03 without changing emitted data shape.
- **Residual limits are explicit and not overclaimed:** docs state (a) a detached orphan wholly between samples may survive an anchored `ok`; (b) early exit or transient first-sample failure can leave a quiet same-root-group survivor, reported non-ok `root_group_unverified` as fail-closed reporting—not containment proof; (c) verified-empty PGID recycle by an unrelated same-PGID survivor wholly between snapshots is indistinguishable; and (d) portable `ps lstart` is a one-second textual start marker, not pidfd/cgroup identity. The embedded `runtimeWatchdogPolicy` keys (`rootVerification`, `residualNormalExit`, `forcedTerminationLiveRootFallback`, `rootUnverifiedStatus`, `rootIdentityMarker`, `explicitResidualLimits`) and renamed `timeoutLiveRootFallback` are consistent with those claims.
- **Truth tests not weakened:** `test_docs_claims.py` was reorganized around consolidated required/excluded phrase templates for retained prior truth, with new Round-12 phrases and negative-control mutations (through `:898–902`, including removal/mutation of `root_group_unverified`, verified-anchor wording, and candidate-inventory qualifiers). Prior F-TR-01 static-eligibility, consent descriptor-only/raw-answer, and process-group-scope controls remain present. Across truth tests the diff had +88/−85 assertion-bearing lines and removed no test function. Exact golden witness assertions in `test_gate_matrix.py` still require bit-exact `row.witness` equality; the update from parenthesized multi-line to single-line expected strings was formatting only plus the new required Round-12 text.
- **Current versus superseded truth:** the plan's current slice is the revision-14 Round-12 addendum; Round-13/older official generations are explicitly historical and superseded. Main matrix rows and document assertions bind static `merge_guard_pre` eligibility to fresh matching Round-12 `EV-RUNTIME-F01-ARMS` (27 arms / 801 predicates), and shadow-blocked `acceptance_stall_launcher` / `validate_handoff` rows to fresh Round-12 receipts; older official receipts cannot retain eligibility. I did not re-audit those receipts in this test/truth lane.
- **No inflated fresh-pass claim:** docs truthfully describe the Round-12 candidate as adding four runtime tests collected as 43 and do not assert a new official pass result before emission. My independent passes above are review evidence only, not official receipts.

## Limits of this review

- Focused on the Round-12 test/truth lane: owned runtime-witness module, truth suite, related docs/matrix diffs, and independent probes. Not a full-repository run, fresh receipt emission/audit, closure-gate certification, or security/architecture review.
- The truth-suite result was captured against the pre-emission candidate state and intentionally is not green on stale official/sidecar bindings. Final closure truth depends on the owning lead's authoritative emission/audit and rebinding on this frozen source; if HEAD or the fingerprint changes, fresh binding and rerun are required.
- The revoked normal-exit probe uses synthetic mismatched visible identity, not actual forced late PID reuse; documentation already states the unsampled duplicate-PID residual limit honestly.
