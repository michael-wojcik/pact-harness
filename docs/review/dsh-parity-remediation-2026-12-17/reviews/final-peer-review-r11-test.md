# Round-11 Independent Test and Truth Review

- **Status:** COMPLETE — READY from the test/truth perspective, with no P0/P1/P2 finding.
- **Reviewer:** r11-test-reviewer (pact-test-engineer), independent of the Round-11 implementer.
- **Written:** 2026-12-17 (America/New_York).
- **Target:** frozen worktree `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16`, branch `fix/dsh-parity-remediation-2026-12-16`, HEAD `9fdb95fdf3a213f32fd10f421e2bc0fb8f2d2ec2`, parent `73550b88`. Lead-supplied fingerprint binding: `ac8cb03963bc5b44f6a296af3665d741a064d8c70ca339361d8fea715fb60035` / fileCount 345 (not restated as my own fingerprint measurement).
- **Mode:** read-only verification. I wrote only this excluded report; I made no tracked edit or commit and emitted no official receipt. Concurrently owned excluded files under `docs/review/` and a staging directory were present in the worktree and are not mine.

## Verdict

| Severity | Count | Blocking? | Disposition |
| --- | ---: | --- | --- |
| P0 | 0 | — | None found. |
| P1 | 0 | — | None found. |
| P2 | 0 | — | None found. |
| P3 | 3 | No | Wording clarity, truth-test precision, and one diagnostic-label observation. |

The seven new Round-11 tests exercise distinct ownership-supervision claims; the full runtime-witness module passes independently; and the current documentation states the principal external limits rather than claiming universal containment. I found no blocking test or truth defect at this frozen HEAD. The P3 items below are advisory and do not invalidate the implemented ownership checks.

## P3 findings and observations

### P3-TR-R11-01 — Qualify the blanket “never signals a numeric PGID” wording

**Locations:** `README.md:450–454`, `docs/platforms/dsh.md:581`, `docs/plans/dsh-behavioral-parity-remediation.md:858`; emitted policy text at `tools/parity_witnesses/runtime_witness_runner.py:1701–1702`.

The direct-PID fallback never adds the root PID to the group targets and never signals a numeric PGID. Timeout cleanup *overall* can still signal the root's observed numeric PGID when a verified root anchor authorizes it. The human-facing sentences saying timeout cleanup “never signals a numeric PGID” are therefore broader than the implementation, even though the emitted `timeoutLiveRootFallback` field itself correctly limits that promise to the fallback and the code comments/tests describe the direct fallback only.

I verified the distinction without delivering any real signal. I imported the frozen runner, constructed the real `_ObservedDescendantTracker(999999, proc=fakeProcReturningNone)`, and replaced only `_read_process_snapshot`, `os.killpg`, and `os.kill`:

- With a successful observed root row `pid=pgid=999999`, `state=S`, `start=ROOT-START`, `tracker.observe()` captured `root_start`. Calling `_signal_owned_targets(..., SIGTERM, fallback_root=True)` returned `True`; mocked calls were `killpg(999999, SIGTERM)` **and** `kill(999999, SIGTERM)`. The verified root group was authorized at `runtime_witness_runner.py:1100–1105`; `_signal_targets` dispatches `os.killpg` at `:1187–1207`.
- With a fresh tracker and `_read_process_snapshot()` returning `(None, 'synthetic snapshot failure')`, the same SIGKILL call returned `True`; mocked calls were only `kill(999999, SIGKILL)`, with no `killpg`. That is the intended individual live-child fallback at `:1170–1183`.

**Why only P3:** the behavior is the intended anchored-root supervision design; the emitted policy and tests correctly attribute the no-PGID guarantee to the fallback. The risk is that operators or receipt readers over-read the summary wording as a universal timeout guarantee. Suggested clarification: “The direct-PID fallback never signals a numeric PGID; separately, timeout cleanup may signal the observed root PGID only while the verified root anchor authorizes it.”

### P3-TR-R11-02 — Round-11 truth-test rewrite makes several retained assertions coarser

**Locations:** `python/tests/test_docs_claims.py` (relative to `73550b88`: +136/-122 lines, +41/-28 assert/`pytest.raises` statements, no test function added/removed), with smaller additive edits in `test_claim_matrix.py` and `test_gate_matrix.py`.

The tests are green at the current frozen source and I found no currently stale claim. However, the docs-claims rewrite removed specific old controls: the prior controlling `plan rev12` checks and slice, exact phrase assertions for prior snapshot wording, and the `plan-current` member of the `record_array_rule` input loop. Some new Round-11 assertions are shorter fragments. The retained Round-10 truth still actually appears in the plan at `docs/plans/dsh-behavioral-parity-remediation.md:862`, so this is a future-regression coverage risk, not a present doc falsehood. Restoring high-signal exact assertions or a table-driven required/excluded phrase set would make accidental loss of retained Round-10 truth fail loudly again.

### P3-TR-R11-03 — `termination.treeSnapshot.groups` is a candidate inventory, not proof of an observed group

**Locations:** `tools/parity_witnesses/runtime_witness_runner.py:1030–1037` (`observed_groups()` always includes `self.root_pid`), `:1354–1361` (populates `treeSnapshot` before timeout signalling), and `python/tests/test_parity_runtime_witnesses.py:1113`.

In the real timeout-wedge test every process snapshot fails, yet the test pins `term['treeSnapshot'] == {'groups': [root_pid], 'pids': [root_pid]}`. That is not evidence that `ps` observed a root group: the tracker seeds it. Signalling is still separately authorized and fail-closed, the outcome is honestly `termination_failed` with `groupGone:false`, and the sibling probe-error counters are populated. This is therefore only a naming/documentation observation about diagnostic receipts, not a signal-safety defect. A short schema note or a less observation-like name would prevent a receipt reader from treating this field as positive process-table evidence.

## Round-11 runtime test adequacy

All seven added tests are collected in `python/tests/test_parity_runtime_witnesses.py`; the module passes independently (command and count below).

| Test (start line) | Claim / method | Independence limit |
| --- | --- | --- |
| `test_round11_observed_detached_leader_anchors_unsampled_group_survivor_and_revokes_reuse` (`:958`) | Deterministic fake `Proc`/snapshot rows: observed detached leader anchors PGID; after leader exits a never-observed same-group survivor is returned as target while absent from `identities`; a differing leader start revokes ownership and mocked signals record zero calls. | Unit-level; synthetic rows and mocked signals. |
| `test_round11_live_owned_root_direct_pid_fallback_and_reused_root_zero_signals` (`:1008`) | Covers unverified root grants nothing; live timeout fallback gives only individual `kill`; snapshot failure still only individual `kill`; normal-exit cleanup sends nothing; mismatched start revokes; reaped/zombie root and raising `poll()` send nothing. | Unit-level; fake `Proc`, injected snapshots, mocked signals. |
| `test_round11_timeout_wedge_with_snapshot_failure_kills_and_reaps_live_owned_root` (`:1085`) | Real Python worker ignores SIGTERM and sleeps; only the snapshot is stubbed unavailable. Asserts inactivity timeout, `termination_failed`, return code `-9`, direct TERM/KILL, `groupGone:false`, `reaped:true`, probe errors retained, elapsed under 5 s, and root gone. | Real worker and real signals; process-table failure injected, so it does not prove group discovery in this case (individual PID path is the point). |
| `test_round11_reaped_or_unconfirmed_root_observation_never_attributes_reused_pid_descendants` (`:1124`) | Earlier verified root/leader anchors retained when `poll()` returns a status or raises; reused-PID new rows are not learned; later validation revokes mismatches and sends zero mocked signals. | Unit-level; synthetic rows and mocked signals. |
| `test_round11_verified_empty_group_is_cleared_but_unsampled_recycle_window_is_explicit_limit` (`:1200`) | Pins both the documented recycle residual (only unrelated same-PGID member visible can remain attributed to an anchored group) and clearing after a successful verified-empty snapshot, after which reuse is not targeted. | Synthetic tracker state; no kernel-level PGID recycling forced. Correctly encodes a limitation, not a claim of absolute immunity. |
| `test_round11_root_anchor_has_same_unsampled_recycle_bound_and_clears_when_verified_empty` (`:1242`) | Pins the same residual for the root group and clearing after verified empty. | Synthetic tracker state. |
| `test_round11_real_anchor_cleans_unsampled_same_group_survivor_after_normal_exit` (`:1269`) | Real root → detached leader D → same-group member E. A handshake releases D only after D is observed; D starts E (which ignores SIGTERM) and exits normally; root exits 0. Asserts E was never observed as a descendant, `residual_children` outcome, anchored group + E targets, forced TERM/KILL, group gone and reaped, and both real PIDs absent. | Real processes and real signals; in-process observation hook orchestrates the handshake. Repetition found no flake. |

The suite addresses every Round-11 behavior named in the assignment: unsampled same-group cleanup, reaped-root attribution resistance, poll/snapshot failure handling with diagnostics retained, honest timeout result, and revocation/no-signal on reuse. Real-process coverage is strongest for the two end-to-end claims (live timeout fallback and real unsampled survivor cleanup); the other paths are deterministic unit tests. No test forces an actual kernel PGID recycle, so the explicit TOCTOU/external limits remain reasoned kernel-behavior arguments plus mocked/synthetic witnesses, appropriately documented as bounded rather than proven impossible.

## Independent execution evidence

Environment: `/Users/mj/.pyenv/shims/python3` (Python 3.14.6), pytest 9.2.0, macOS. CWD for pytest was the frozen worktree's `python/`; `PYTHONPATH` was pinned explicitly to the worktree's `python/src`. I did not promote the lead's precommit log or any existing official receipt to oracle status.

| Run | Command (environment pinned as above) | Observed result |
| --- | --- | --- |
| Full runtime-witness module | `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=<WT>/python/src python3 -m pytest tests/test_parity_runtime_witnesses.py -q --tb=short --durations=10` | **exit 0 — 39 passed, 1 warning in 36.38s.** Slowest: D7 fresh real bridge setup 15.02 s; archive/audit end-to-end 14.10 s; Round-11 real survivor test 0.78 s; Round-11 timeout wedge 0.94 s. |
| Repeat stress on real survivor cleanup | `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=<WT>/python/src python3 -m pytest tests/test_parity_runtime_witnesses.py::test_round11_real_anchor_cleans_unsampled_same_group_survivor_after_normal_exit -q`, looped 20 times | **20/20 passes**, each run about 0.78–0.85 s. No scheduling flake observed; this does not prove absence of timing sensitivity under arbitrary load. |
| Truth trio | `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=<WT>/python/src python3 -m pytest tests/test_docs_claims.py tests/test_claim_matrix.py tests/test_gate_matrix.py -q --durations=8` | **exit 1 — 89 passed, 2 failed in 1.23s.** `test_docs_claims.py` and all of `test_gate_matrix.py` passed. Both failures are in `test_claim_matrix.py`: `test_stale_receipt_or_code_hash_cannot_keep_eligibility` and `test_claim_corrections_sidecar_binds_frozen_truth_and_final_receipts`. |
| Evidence-ledger truth tests | `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=<WT>/python/src python3 -m pytest tests/test_docs_evidence_ledger.py -q --tb=short --durations=5` | **exit 0 — 25 passed, 1 warning in 1.28s.** |

### Interpretation of the two transitional reds

The first failure is at `test_claim_matrix.py:1077`: `assert actual_pin != (current['sha256'], current['fileCount'])` received the same pin on both sides, namely the Round-11 frozen baseline `('ac8cb03963bc5b44f6a296af3665d741a064d8c70ca339361d8fea715fb60035', 345)`. The excluded sidecar `docs/review/dsh-parity-remediation-2026-12-17/claims/claim-corrections.json` on disk was still a historical snapshot from the earlier generation (plan revision 11, audit run `final-round9-987cdd6f`, old code binding), while a freshly owned excluded F-01 receipt was already on disk against the Round-11 baseline. This is the freshness guard failing closed in the post-receipt/pre-rebind window the assignment described. It is neither a tracked Round-11 test defect nor valid official evidence yet. The lead must complete authoritative emission/audit and sidecar rebinding before treating closure as final.

**Reproduction hazard:** invoking pytest from the worktree without `PYTHONPATH=<WT>/python/src` resolved the editable `pact_harness` package to the **main checkout** `/Users/mj/Sites/pact-harness/python/src`, producing 17 misleading failures in the truth trio. That unpinned run is excluded from the findings; the counts above are the pinned-worktree results.

## Documentation truth check

- **Bounded claims:** `README.md:424–474` and `docs/platforms/dsh.md:581` describe the continuous observer, verified identities/anchors, fail-closed snapshot handling, timeout fallback, and honest `termination_failed` outcome. Both state the two relevant limits: a descendant that detaches and becomes orphaned wholly between samples may survive an `ok` run; and a verified numeric group can be confused with unrelated same-PGID survivors if recycling happens entirely between snapshots. They also acknowledge portable `ps` start tokens are not pidfds/cgroups. I found no present claim of absolute containment or absolute PGID-reuse immunity beyond the P3 wording above.
- **Evidence precedence:** `docs/platforms/dsh.md:508–514` and plan revision 13 at `docs/plans/dsh-behavioral-parity-remediation.md:852–864` reserve final truth to official evidence emitted and audited on the exact frozen Round-11 source, classify prior generations as superseded/historical, and call the sidecar supplementary. The plan's 68 owned + 7 additive = 75 receipts, 74 match + 1 bounded divergence EV-L8-016, are carried as stated evidence-contract counts; I did not re-emit or re-audit them and do not certify those totals from this focused review.
- **Supervisor corrections are not inflated into new arm claims:** the documentation assigns them unit + real-worker-handshake witnesses only and does not claim a new matrix arm. `merge_guard_pre` aggregate eligibility remains textually conditioned on a final Round-11 `EV-RUNTIME-F01-ARMS` receipt; that condition is not yet satisfied in the observed transitional state.

## Limits of this review

- Not a full-repository test run, official evidence emission, receipt audit, or security/architecture review; sibling reviewers cover those lanes.
- Fresh transient reds were interpreted against the explicit mid-emission boundary and persisted excluded files. If the frozen source or official receipt changes, the owning lead must supply fresh binding and rerun the closure gate.
- No production runtime was modified or real unrelated process targeted. Dynamic wording probe used mocked delivery; real-process tests signalled only children/groups spawned by those tests.
- Only proactive fix recommended is editorial tightening of P3-TR-R11-01 and optional restoration of precise truth-test assertions. None is a precondition to accepting this review's conclusion that no blocking test/truth defect exists.
