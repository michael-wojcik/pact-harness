# Round-11 independent adversarial security and process-supervision review

**Verdict: READY WITH P3 — no P0, P1 or P2 security blocker found; two low-severity, non-blocking findings.** Round 11 closes the Round-10 numeric-PGID retargeting defect for the reviewed paths: root-group membership is now gated by a root PID+`ps`-start identity captured while the original Popen child was live, detached groups are gated by an observed leader identity, and every snapshot revalidates or revokes/clears those anchors. The live-root fallback sends only an individual signal to the supervisor's own unreaped live child. Two truthfulness gaps remain: (1) the code also applies that fallback on forced `output_limit` termination although the documentation says “Timeout cleanup only”; (2) same-group cleanup of a fresh root is conditional on capturing the root anchor, so a root that exits before the first successful sample can leave a same-group child unobserved while normal exit reports `ok`, contrary to an unqualified docs sentence. Neither creates an unrelated-process signal or a containment/immunity overclaim beyond the explicitly disclosed residuals. No product/adapters code changed in Round 11.

| Field | Value |
| --- | --- |
| Reviewer | `r11-security-reviewer` (fresh independent Round-11 security peer review) |
| Work task | Task #236; TEACHBACK gate Task #235 accepted by lead |
| Candidate | `9fdb95fdf3a213f32fd10f421e2bc0fb8f2d2ec2` |
| Parent | `73550b88ec8c3159dad24bbbf8be8fb656fcdc0a` |
| Worktree | `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16` |
| Reviewed-file SHA-256 | `tools/parity_witnesses/runtime_witness_runner.py` `9c133047aa8d232d61c0a587a0cbe473325eee2c8d9dcede552fbc24cba5b121`; unchanged product `adapters/dsh/lib/tools.js` `657e1f08a8b1d488ccb5a085fe033e91d3849a13c2d8db27352db3c1c7426e49`; unchanged product `adapters/dsh/lib/events.js` `3a7be7c754585397f755155ecd6ec0931aa5ade62a0ea36226629593a9b9b513` |
| Reviewer edits | None to tracked product, tests, docs, evidence, sidecar or closure. Only this excluded report and private `/tmp/r11s/` scratch probes were authored by the reviewer. No live GitHub action and no real-process signal from the state-machine probes; the output-limit probe signalled only the reviewer-spawned child it owned and reaped. |
| Tracked worktree state | `HEAD` is the candidate; `git diff --name-only HEAD` was empty throughout the review. Untracked/excluded evidence and review outputs were not treated as proof or as an oracle. |
| Installed host | Externally supplied DSH `0.3.0-rc.4` was not re-extracted or patched; this review covers the tracked candidate and owner tests, not a live host model run. |

## Scope and method

- Inspected the complete Round-11 delta `73550b88..9fdb95df`: 11 tracked files. Only `tools/parity_witnesses/runtime_witness_runner.py`, `python/tests/test_parity_runtime_witnesses.py`, docs/matrices and their tests changed. `git diff HEAD~1 HEAD -- adapters` is empty; both product file hashes are identical to those in the Round-10 security report. No product regression can originate in this delta; the Round-10 consent/descriptor/raw-ID/pwsh/worker-preflight fixes are unchanged by content.
- Read the full changed supervisor logic in `_ObservedDescendantTracker` (`tools/parity_witnesses/runtime_witness_runner.py:939-1055`), `_live_owned_targets` (`:1058-1145`), `_signal_owned_targets` and `_signal_targets` (`:1148-1207`), `_wait_until_gone` (`:1210-1221`) and `supervise_process` (`:1224-1434`), plus all seven new Round-11 tests in `python/tests/test_parity_runtime_witnesses.py`.
- Read the controlling Round-11 claims at `docs/platforms/dsh.md:581`, `docs/plans/dsh-behavioral-parity-remediation.md:852-864` (Revision 13), and `README.md:188,272,316-318,450-472`; checked every “only/never” scope sentence against the code paths.
- Ran the owned runtime-witness module and author-independent focused Python probes under a short private `TMPDIR=/tmp/r11s`. Probe sources are `/tmp/r11s/probe_output_limit.py` and `/tmp/r11s/probe_root_anchor.py`; they make no repository writes.

## SEC-R11-01 (P3, low, non-blocking) — Forced output-limit termination also uses the live-root individual fallback; the docs and helper docstring say “Timeout cleanup only”

### Summary

The fallback *mechanism* is safe: it signals only `root_pid` with `os.kill`, only after rechecking `proc.poll() is None`, never adds a group, and is skipped on revocation or after exit/reap. The *scope* claim is inaccurate. `supervise_process` sets `reason = "output_limit"` on capture overflow (`tools/parity_witnesses/runtime_witness_runner.py:1343-1345`), then enters the same `if reason is not None:` termination block used for `hard_ceiling` and `inactivity` (`:1350`). Both TERM and KILL calls inside that block pass `fallback_root=True` (`:1362,1365`). An output-limit forced termination therefore can directly signal the live root even though it is neither a timeout nor `timedOut` (`timedOut` is true only for `inactivity`/`hard_ceiling`, `:1422`).

### Contradicted text

- `tools/parity_witnesses/runtime_witness_runner.py:1151` — “`fallback_root` is passed only by the timeout wedge termination path”; docstring header `:1149` says “timeout-only live-root liveness fallback.”
- `docs/platforms/dsh.md:581` — “Timeout cleanup only, with `proc.poll()` still `None` … directly signals the live owned root's individual PID when verified targets are unavailable or omit it.”
- `README.md:450` — “Timeout cleanup only, with `proc.poll()` still `None` …”.
- `docs/plans/dsh-behavioral-parity-remediation.md:858` — “Timeout cleanup only may directly signal …”; the paragraph then describes timeout statuses only.
- No Round-11 test exercises `output_limit` with the fallback; the new tests cover the inactivity wedge and helper-level `fallback_root=True` controls.

### Independent reproduction

`/tmp/r11s/probe_output_limit.py` imported the frozen candidate read-only, replaced only `_read_process_snapshot` with `(None, 'review-private simulated ps unavailable')`, and called the real `supervise_process` on a private Python child that ignores SIGTERM, writes more than the configured `max_capture_bytes=64`, and sleeps. Parameters: `inactivity_s=10`, `hard_ceiling_s=10`, `grace_s=0.3`, `kill_reap_s=1.0`, `descendant_poll_s=0.05`. Exit 0. Observed:

```text
OUTPUT_LIMIT_PROBE {'status': 'termination_failed', 'timeoutReason': 'output_limit', 'timedOut': False, 'returncode': -9, 'stdoutTruncated': True}
TERMINATION {'termSent': True, 'killSent': True, 'forcedKill': True, 'reaped': True, 'groupGone': False, 'treeSnapshot': {'groups': [52392], 'pids': [52392]}}
OBS {'attempts': 2, 'successes': 0, 'errors': 2, 'probeErrors': 60, 'lastError': 'review-private simulated ps unavailable'}
```

With every snapshot failing, `_live_owned_targets` always returned `None`, so `_signal_targets` dispatched nothing. The only remaining signal path was the `fallback_root` branch. The child ignored TERM, the branch's direct `os.kill(root_pid, SIGTERM)` set `termSent`, and its direct `os.kill(root_pid, SIGKILL)` at KILL set `killSent`/`forcedKill`; the child was reaped with return code `-9` and `timedOut:false`. `groupGone:false`/`termination_failed` honestly reflect that observations never confirmed the group empty.

### Impact and recommended disposition

- **Impact:** documentation/claim precision and missing test coverage, not an unrelated-process signal. At the output-limit branch `proc.poll()` is still `None` (the loop checked it at `:1331`), so the target is the supervisor's own unreaped live child, whose PID cannot yet be reused. Only a direct PID signal is sent, never `root_pid` as a numeric PGID. The child's own excessive output triggers termination that the output-limit path already initiates by TERM to verified targets. No privilege escalation, consent bypass or cross-process signal is shown.
- **Why P3:** the safety invariants “live owned unreaped direct PID, never numeric group, no fallback after exit/reap” hold. The defect is that “timeout-only” is false on a deterministic, reachable forced-termination path, so the docs/docstring should not claim that scope.
- **Disposition:** non-blocking. Either (a) pass `fallback_root=True` only for `reason in ('inactivity','hard_ceiling')` if timeout-only is the intended policy, or (b) update the docs, README, Revision 13, helper docstring and comment to say forced termination on live-root inactivity/hard-ceiling/output-limit overflow, and add an `output_limit` snapshot-failure witness. Reviewer made no edits.

## SEC-R11-02 (P3, low, non-blocking) — Root-group cleanup requires a captured root anchor; an uncaptured fast-exit root can leak same-group survivors despite the unconditional docs sentence

### Summary

`_ObservedDescendantTracker.observe()` records `root_start` only when its own `proc.poll()` returned `None` and a snapshot row shows `pid == pgid == root_pid` with a start value (`tools/parity_witnesses/runtime_witness_runner.py:990-1012`). If the root has already exited and `poll()` returns a status at the first sample, `observe()` returns without recording any root identity (`:1002-1007`). `_live_owned_targets` then refuses the root path whenever `tracker.root_start` is false (`:1092`); live rows that merely share numeric `pgid == root_pid` do not enter `groups` through the root path, and numeric membership alone is intentionally not ownership. Normal-exit cleanup finds no targets and reports success.

### Text and behavior

- `docs/platforms/dsh.md:581`: “The root fresh owned group remains cleaned while live members have `pgid` equal to the root PID.”
- `docs/plans/dsh-behavioral-parity-remediation.md:860`: “The fresh owned root group is still cleaned while its live members retain `pgid=root PID`.”
- Those sentences are true when `root_start` was captured and remains valid (the new real-process anchor-cleaning witness proves the ordinary sampled case), but are unqualified here. The surrounding text says the anchor is captured only while `poll() is None`, and the explicit-limits paragraph names only an unobserved detached-and-orphaned descendant. It does not disclose that a *same-root-group* survivor can escape if the root exits before the first successful identity capture.
- The owned test `test_round11_live_owned_root_direct_pid_fallback_and_reused_root_zero_signals` correctly requires zero group targets when the root anchor is absent. The fail-closed choice is appropriate; the docs sentence needs the same qualification.

### Independent deterministic state-machine probe

`/tmp/r11s/probe_root_anchor.py` imported the candidate read-only, substituted mocked snapshot rows (no real signals) and an exited/reaped process stub whose `poll()` returns `0`. With root PID `830001`, no captured root anchor, and one visible live survivor with `ppid=1`, `pgid=830001`, the real functions returned:

```text
MISSING_ROOT_ANCHOR_TARGETS ({'groups': set(), 'pids': set()}, None) root_start None
ANCHORED_ROOT_GROUP_TARGETS ({'groups': {830001}, 'pids': set()}, None) root_start root-observed-start
NORMAL_FALLBACK_NO_SIGNAL_RETURN False
```

The first line shows the same-group survivor is not attributed to us, so normal-exit cleanup would find no residual target and could return `ok` with it alive. The second control shows the survivor is covered when the verified root anchor exists; the third confirms normal cleanup does not use the direct fallback.

### Impact, limits and recommended disposition

- **Impact:** fail-closed under-cleaning: a same-group descendant can escape normal-exit cleanup and the clean status is overconfident in this narrow race. There is no unrelated-process signal, privilege issue or consent effect. Round-10's numeric-membership path would have attempted cleanup here, but that is exactly the numeric trust Round 11 deliberately removed; the safe behavior is not to restore it without an identity.
- **Why P3:** deterministic at the state-machine level, but the real race requires the freshly spawned root to spawn a same-group child and exit before the supervisor's first identity sample (`observe()` is called at the top of the first loop turn; default interval 100 ms does not delay that first call, but `Popen` returns as soon as the child exists). No real-process reproduction of this ordering was staged. It is under-cleanup in a tight startup window, not a demonstrated unrelated termination.
- **Disposition:** non-blocking. Qualify both docs sentences with “when the root's PID+`ps`-start identity was captured before it exited” and mention this residual beside the existing unobserved-detach limit. Do not infer ownership from numeric membership alone. Reviewer made no edits.

## Areas verified with no P0/P1/P2 finding

### Identity anchoring, revocation and clearing — accepted

- Root ownership requires `root_start` captured from a snapshot only when `proc.poll() is None` positively identifies the unreaped Popen child (`:990-1012`). A poll status or raised exception skips all new discovery; previously verified identities/anchors are retained. A reaped numeric PID is never accepted as new ownership evidence.
- Detached groups anchor only on an observed live descendant with `pid == pgid`, excluding our own PID/group and the root group (`:1021-1027`, `:1120-1122`). An observed non-leader contributes its exact `pid+start` identity only.
- Each `_live_owned_targets` snapshot checks `reused_root_pid` for any row with root PID and a differing start and revokes permanently (`:1094-1096`); I found no path that resets `root_revoked` to false. For detached anchors, a visible row with leader PID and a differing start discards the group and removes its anchor (`:1131-1134`). A successful snapshot with no live members clears the root anchor when the root has exited (`:1104-1110`) or the detached anchor (`:1135-1139`).
- PGID expansion occurs only under an anchor that passed revalidation; `groups.add(pg)` and member `pids.update(...)` occur only after that check (`:1135-1144`). A fresh tracker with numeric membership alone produces no targets. Synthetic controls with reaped/reused roots and poll exceptions passed in the owned suite.

### Direct fallback targets only the owned unreaped child — safe

- `_signal_owned_targets(..., fallback_root=False)` first tries fresh verified targets and dispatches only their groups/PIDs (`:1162-1166`). With `fallback_root` true it additionally requires `not tracker.root_revoked`, rechecks `proc.poll() is None` inside a guarded call, refuses an already-signalled root PID, and excludes PID 1 and self (`:1167-1175`). It sends exactly `os.kill(root_pid, sig)` with no `killpg` and does not add `root_pid` to target groups (`:1176-1182`).
- The fallback is reached only at the two forced-termination call sites (`:1362,1365`); both only after the loop checked the root was not exited (`:1331`). If the root exited or was reaped before the fallback's poll, no signal is sent. If it exits between the poll and `os.kill`, it is still the unreaped child/zombie and its PID cannot have been reused. Visible mismatch sets `root_revoked` during target computation before the fallback guard, so the fallback is skipped.
- The scope defect for `output_limit` is SEC-R11-01 above; the direct-PID-only and liveness properties themselves held in code reading, the passing helper tests and the independent probe.

### Normal-exit cleanup has no direct fallback and fails closed on probe failure — closed

- The normal-exit branch calls `_signal_owned_targets` at `:1389` and `:1392` with no `fallback_root`, so the default false remains and only freshly identity-verified targets can be signalled. It never directly signals the numeric root PID.
- If the normal-exit snapshot returns `None`, `:1379-1383` sets `groupGone:false`, records `observationError`, sets status `observation_failed` and does not call either signal helper. If targets exist they are reported in `residualObservedTargets`; TERM/KILL only follow verified target sets. `_wait_until_gone` requires confirmed root reap and empty verified targets (`:1210-1221`), and snapshot failure cannot satisfy that predicate.
- Owned Round-11 tests cover normal-exit snapshot failure/no fallback, post-exit numeric reuse revocation, and the real detached-leader unsampled survivor; they passed in the full module run.

### Explicit residual bounds are honestly stated — accepted, with the two P3 qualifications above

- `docs/platforms/dsh.md:581`, plan Revision 13 at `:860`, and README `:450-472` explicitly disclaim universal containment and absolute PGID-reuse immunity. They describe the empty-verified-group → PGID recycled to unrelated group → new visible leader also exits before next snapshot window, state that unrelated surviving members may be attributed or signalled until a snapshot observes empty/different leader, and apply it to both root and detached anchors. The code's `any(row['pid'] == pg ...)` checks over all rows (including zombies) and clear-on-no-live-member behavior match that description.
- `ps` `lstart` is a portable wall-clock start marker, not a kernel ownership handle. A hypothetical same-second `lstart` collision on PID reuse (or an ambiguous repeated local wall-clock timestamp) falls under the express `not pidfd or cgroup ownership` caveat; it is theoretical and not a separate blocker. The reviewer did not stage any PID/PGID reuse race against real unrelated processes.
- Unobserved detach-and-orphan survival is clearly disclosed as `ok` residual. The Round-11 anchor logic now actually prevents the observed-leader regression it claims to close; the real handshake test exercises that path.

### Round-10 accepted product fixes — unchanged

- Round 11 has no diff under `adapters/`; `adapters/dsh/lib/tools.js` and `events.js` SHA-256 values equal the Round-10 reviewed values. The docs retain the Round-10 descriptor-only nested snapshot, strict raw-answer-ID and collision-safe consent wording. No regression introduced by Round 11. This review did not rerun the Node adapter suite and does not substitute for the Round-10 product evidence.

## Executed checks and limitations

| Check | Result |
| --- | --- |
| `python3 -m pytest -q python/tests/test_parity_runtime_witnesses.py -k round11` (private short `TMPDIR`, worktree test module) | **7 passed**, 32 deselected, 1.81 s; one third-party pytest-asyncio deprecation warning. |
| Full `python/tests/test_parity_runtime_witnesses.py` | **39 passed**, 40.64 s, same third-party warning. Includes the real SIGTERM-ignoring wedge with snapshot unavailable/reaped root and the real detached-leader handshake cleanup. |
| `test_claim_matrix.py`, `test_docs_claims.py`, `test_docs_evidence_ledger.py`, `test_gate_matrix.py` with `PYTHONPATH=<WT>/python/src` | **111 passed, 5 failed**. The five are excluded evidence-binding checks (`test_claim_matrix.py::test_claim_corrections_sidecar_binds_frozen_truth_and_final_receipts`, `::test_stale_receipt_or_code_hash_cannot_keep_eligibility`; `test_gate_matrix.py::test_d8_validate_handoff_matches_the_fresh_boundary_receipt_and_product_scope`, `::test_d2_merge_guard_rows_match_the_fresh_final_runtime_receipt`, `::test_d7_acceptance_stall_launcher_matches_fresh_runtime_and_ext_f05_receipts`), reflecting stale/missing receipts or sidecar at review time (e.g. manifest vs raw receipt SHA mismatch), not the Round-11 supervisor security properties. Excluded evidence was not used as an oracle; final official evidence must be emitted/audited on the frozen source by its owners. Without the worktree `PYTHONPATH`, installed editable `pact_harness.paths` resolves the main checkout and produces unrelated docs-test failures; those runs were discarded as environmental. |
| `/tmp/r11s/probe_output_limit.py` | Exit 0; real owned child with snapshots unavailable forced by output overflow, `timedOut:false`, direct TERM/KILL fallback reaped it `-9`, status honestly `termination_failed`/`groupGone:false`. Supports SEC-R11-01. |
| `/tmp/r11s/probe_root_anchor.py` | Exit 0; deterministic mocked rows/exited proc only, no signals. Missing root anchor yields no group target; verified anchor yields root group; normal fallback false. Supports SEC-R11-02. |
| `git rev-parse HEAD`, `git diff --name-only HEAD`, `git diff HEAD~1 HEAD -- adapters`, `shasum -a 256` | HEAD `9fdb95df…`; parent `73550b88…`; no tracked worktree diff; no adapter diff; hashes above. |

**Live limitations:** no real unrelated-process signal or PID-wrap race was staged; both new findings are deterministic code/state-machine/document checks. No installed-host extraction, live UI, Telegram/GitHub operation or Node adapter suite rerun was performed. The candidate's owned tests are supporting evidence, not an independent oracle; the two focused probes and line-by-line code inspection are the reviewer's independent evidence. No tracked edits or commits were made.
