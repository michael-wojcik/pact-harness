# Round-14 independent warm peer review — test and documentation-truth lane

| Field | Value |
| --- | --- |
| Reviewer | `r14-test-reviewer` (independent Round-14 warm peer reviewer) |
| Date | 2026-12-18 (America/New_York) |
| Worktree | `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16` |
| Branch | `fix/dsh-parity-remediation-2026-12-16` |
| Frozen tracked HEAD reviewed | `8aba5de7330a26607017346f39d33af32fac4cf5` |
| Frozen tree fingerprint (independently recomputed) | `9aba2857d883e38b07f7b733023a551aed61fed2bb770d78ddc3dca40aff5a58/345` |
| Tracked worktree status | clean (`git status --porcelain --untracked-files=no` empty) |
| Access | read-only for all tracked source, tests, evidence, sidecar, closure and commits |
| Report visibility | excluded reviewer report only |

## Verdict

**READY — no P0, P1 or P2 blocking findings in the Round-14 test/truth lane.**

| Severity | Count |
| --- | --- |
| P0 / P1 / P2 blockers | 0 |
| P3 non-blocking advisories | 4 |

The Round-14 changes are confined to the evidence-supervision tooling and its tests/documentation. The new process-group ownership tests exercise the safety properties with real child processes, fail-closed branches, and real timeout/exit cleanup; no assertion was weakened. The prior P1 revision-binding defect is fixed and its negative controls are effective. Documentation/census claims match freshly measured results. The four advisories below are coverage/maintainability/precision improvements, not grounds to withhold acceptance.

## Scope reviewed

Round-14 tracked diff (`HEAD^..HEAD`) touches only:

- `tools/parity_evidence/receipts.py` — anchored, non-reaping process-group supervision in the main receipt runner and mirrored in the embedded `PROBE_RUNNER`;
- `python/tests/test_parity_evidence.py` — supervision, readiness, fail-closed, foreign-group and embedded-variant tests;
- `python/tests/test_claim_matrix.py`, `test_docs_claims.py`, `test_docs_evidence_ledger.py`, `test_gate_matrix.py`;
- `README.md`, `docs/platforms/dsh.md`, `docs/plans/dsh-behavioral-parity-remediation.md`, `docs/conformance/claim-matrix.json`, `docs/conformance/gate-matrix.json`.

No installed-host adapter, runtime/product implementation, or other tracked file changed in this delta. The official Round-14 emission in progress and excluded closure/sidecar/evidence outputs were not treated as oracle or as review evidence.

## Independent fresh evidence

All test executions below used a fresh private short `TMPDIR` (mode 0700), `env -u CLAUDE_CONFIG_DIR`, `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`, `PYTHONDONTWRITEBYTECODE=1`, explicit `PYTHONPATH=<WT>/python/src:<WT>:<WT>/tools`, and `-p no:cacheprovider` where applicable.

| Check | Result |
| --- | --- |
| Fresh isolated `python/tests/test_parity_evidence.py` | **43 passed**, 1 warning, exit 0, 150.79s |
| Fresh focused truth modules (`test_docs_claims.py`, `test_gate_matrix.py`, `test_claim_matrix.py`, `test_docs_evidence_ledger.py`) on the live worktree | **115 passed, 2 failed** in 5.38s; both failures are the excluded-state transition described below, not tracked defects |
| Full fresh collection census (`pytest --collect-only -q`) | **1363 tests collected** in 0.25s |
| Focused five-module collection census | **160 tests collected** in 0.07s (43 evidence + 34 claim + docs-claims + gate-matrix + evidence-ledger) |
| Truth test `test_t07_measured_counts_match_fresh_isolated_doctor_and_are_dated` and census/doctor assertions inside the focused run | passed |

The single warning is the pre-existing third-party `pytest-asyncio` fixture-loop-scope deprecation notice; it is not a product/tooling failure. The independently measured 43-test module runtime (150.79s on this run) naturally differs from the dated owner observation (121.80s), and the truth test treats the owner timing observation as dated rather than as an invariant.

### Excluded-state observation (not a finding)

On the live worktree, two tests in `python/tests/test_claim_matrix.py` fail while the excluded sidecar is still pending final rebind: `test_claim_matrix.py:1107` and `test_claim_matrix.py:1316`, both on `assert actual_pin != current` in the superseded-pin branch. The on-disk official F01 receipt now reflects the frozen canonical source, while the excluded `claims/claim-corrections.json` still carries the prior Round-9/revision-11 historical pin (`codeBinding` source `987cdd6f...`, receipts sha `a5b63d49...`, `finalEvidenceAudit.run` = `final-round9-987cdd6f`). The tests are behaving as designed: a superseded historical pin must not also equal current source truth. Rebinding the excluded sidecar is the final-evidence owner's step, not a tracked test or code change, so this is recorded only as a live-worktree transitional state.

### Final-bound branch proven green in an isolated throwaway copy

To separate the transitional excluded sidecar from the tracked final-bound logic, a throwaway clone under `/private/tmp/r14sim.SOVlSc/review-copy` (never the review worktree) was created from the frozen HEAD, with canonical modes, vendor setup, and copied excluded review/closure inputs. After minimally updating only scratch sidecar bindings to the actual on-disk receipts/artifacts and canonical fingerprint (plan revision 16, audit `final-round14-9aba2857`, frozen HEAD, actual receipt hashes), `tests/test_claim_matrix.py` returned **34 passed, 1 warning in 2.05s, exit 0**. This is a reviewer simulation for exercising the final-bound branch, not an official sidecar or oracle.

## Assessment by review obligation

### 1. Process-group ownership and confinement — pass

Inspected both the main runner and the byte-mirrored embedded runner (`tools/parity_evidence/receipts.py`; main helpers around lines 1102–1348, embedded counterpart around 526–1083).

- Ownership identity is anchored to an unreaped session leader: `pid == pgid`, `start_new_session=True`, a C-locale `ps` start token captured before supervision, and only `waitid(..., WNOWAIT)` exit observation. The implementation never calls `p.poll()`/`p.wait()` before cleanup.
- Every snapshot used for liveness or signalling revalidates the anchor (leader still unreaped, pgid > 1, distinct from the caller's own group, same leader pgid and start identity); mismatch, absent/ambiguous leader, or snapshot error raises `ProcessCleanupError` without sending a numeric group signal. Numeric pgid alone is never treated as ownership.
- Cleanup sends TERM then KILL only through the anchored group after fresh verification, and drains by fresh snapshots until confirmed dead; it does not block on the leader while a stubborn member or pipe holder keeps state. A foreign/unrelated live victim group is tested as never signalled. The test-only helper that disposes a disposable stub group on readiness failure is explicitly confined to that disposable test group; production paths fail closed.
- `_run_owned_process` uses a dedicated process-group anchor, bounded polling, output-reader threads with deadlines, error propagation and partial-output capture. Embedded and main copies preserve matching anchoring logic; the embedded `run()` maps timeouts to rc 124 and cleanup failures through exit 86 as expected.

### 2. Test adequacy and safety of the delta — pass with advisories

Reviewed the new real-process fixtures and assertions in `python/tests/test_parity_evidence.py`, including stubborn child/pipe-holder cleanup on timeout and normal exit, zombie/leader anchoring, detached new-session writers, verified snapshot failure, foreign victim group non-signalling, readiness-failure cleanup, large/binary/unicode output and partial timeout output. The updated tests are stronger than what they replaced, not weaker. A fresh run of the whole evidence module passed all 43 tests. Advisories R14-T-OBS-01 through 04 below identify residual coverage or precision opportunities only.

### 3. Prior P1 revision-binding fix — verified

`python/tests/test_claim_matrix.py:992–1019` adds `_assert_final_sidecar_binding(...)` with explicit `plan_revision`/`audit_round` arguments. It asserts the final sidecar's receipt id and actual receipt sha, exact plan path and revision, `verifiedAgainstCurrentFingerprint`, the `final-<round>-<sha8>` audit run name, current source fingerprint/file count, and strict receipt-bound fields. The live test at line 1038 checks the plan heading `Revision 16`; the current branch uses revision 16/round 14 while the historical mappings keep prior rounds (including rev15/round13 for the prior P1 snapshot). The new test `test_final_sidecar_rev15_metadata_is_accepted_in_memory_with_strict_bindings` (lines 1364–1448) accepts explicit rev15/round13 historical metadata and current rev16/round14 metadata, and rejects stale defaults, wrong revision/path/run/digest/verified flag/file count, stale baseline hash, and wrong source. The isolated final-bound simulation above exercises the end-to-end current branch with a real recomputed fingerprint.

### 4. Documentation and count truth — pass

`test_docs_claims.py` now checks Revision 16 current claims and retains Revision 15/Round-13 history explicitly without the former inaccurate claim about no assertion weakening. It checks the receipts metadata vocabulary `processGroupSupervised: true`, `processGroupAnchoring: identity_anchored_non_reaping_unreaped_leader` and scope disclaimers across README and `docs/platforms/dsh.md`, invalidation wording in all six matrix fields, absence of `processTreeSupervised: true`, static/human-maintained eligibility separation, F-TR-01 audit limits, and that the dated owner observation is not presented as official. The evidence-ledger pin in `test_docs_evidence_ledger.py:103` is 1363, matching the fresh full collection census independently measured here (Round 13 measured 1358; five new collected tests). `test_gate_matrix.py` expected strings are updated consistently to Round 14. The new negative controls are in-memory textual flips, not independent validator invocations; this is consistent with the suite's existing style and supplementary to the behavioral tests, not a blocker.

## Non-blocking advisories (P3)

### R14-T-OBS-01 — P3: embedded runner SIGTERM unwinding is not covered by an automated tracked test

The embedded runner has a `SIGTERM` handler raising `_OwnedTermination(BaseException)` so an outer producer shutdown unwinds and cleans the inner anchored group; the handler predates Round-14 but the new plan truth text mentions preserving SIGTERM unwinding. Existing tracked tests cover cleanup-failure exit 86 by monkeypatching/wrapping the cleanup path and include stubbed SIGTERM-ignoring children, but no tracked test actually delivers SIGTERM to an archived runner and asserts both inner members die and the runner exits through the unwinding path. I empirically checked this using a throwaway copy of `PROBE_RUNNER` under `/private/tmp/r14sig.TR9EJG` with only a controlled main tail: parent and child ignored SIGTERM and slept; after sending SIGTERM to the runner it exited rc 1 with traceback ending in `_OwnedTermination`, and both inner pids were gone (`remaining live inner pids []`). Behavior is correct; recommendation is to add a hermetic regression for this safety path when the receipts module is next changed, without making Round-14 acceptance depend on it.

### R14-T-OBS-02 — P3: parser/capture-anchor failure branches lack direct unit coverage

`_read_process_snapshot` returns `None` for missing `ps`, nonzero exit, malformed/wrong-column/non-numeric/incomplete/duplicate output, and `_capture_leader_anchor` refuses a reaped leader, non-unique leader row, or mismatched pgid/start. Tests cover snapshot unavailable via monkeypatch, missing/wrong anchor start, foreign group and already-reaped refusal, but do not individually drive malformed `ps` rows or capture failure. Source inspection shows these branches fail closed and emit no numeric signal; no defect observed, only a coverage opportunity.

### R14-T-OBS-03 — P3: revision/round literals are duplicated across tests and docs

Final-binding defaults (`plan_revision=16`, `audit_round='round14'`) and the heading assertion are hardcoded literals rather than derived from a single source; the same literal appears in docs-truth tests and plan heading. The negative test proves the explicit historical values differ, and current truth is verified, but the next plan revision must update several coordinated literals. Not a present defect.

### R14-T-OBS-04 — P3: two truth sentences are slightly broader than runtime behavior

The plan/README wording about receipt commands running in fresh owned sessions describes the probe/receipt commands, while several metadata helpers still call `subprocess.run` directly (e.g. `ps`, `git`, `node --version`, `dsh --version`) and are not run through `_run_owned_process`; the safety-sensitive probe/lane commands are owned. Likewise, timeout partial-output preservation is exact at the helper level (`OwnedProcessTimeout` retains both output streams), while the embedded `run()` wrapper overwrites partial stderr with its timeout message but preserves partial stdout. These do not falsify any closure claim or observed behavior and can be tightened to 'probe commands' / 'partial stdout' in a later wording pass.

## HANDOFF

- **produced**: this independent excluded report; fresh isolated evidence-module run, focused truth run, census, anchored-code inspection, final-bound simulation, and embedded-SIGTERM empirical probe.
- **decisions**: READY for the test/truth lane with zero P0–P2 findings; two live-worktree failures classified excluded-state transitional pending owner sidecar rebind, not a tracked defect; four P3 advisories only.
- **reasoning_chain**: Round-14 tests and code implement identity-anchored non-reaping cleanup and fail-closed ownership; fresh tests/census and empirical checks confirm behavior; final-bound claim-matrix logic passes against truthful rebind in isolation; docs/count truth assertions match measurement.
- **uncertainty**: official Round-14 evidence emission and final sidecar rebind are outside this read-only review and were not used as oracle; full suite beyond focused collection and relevant modules was not executed; live two-test transitional failure should disappear after owner rebind.
- **integration**: no tracked files, evidence, sidecar, closure or commits modified by this reviewer; only `docs/review/dsh-parity-remediation-2026-12-17/reviews/final-peer-review-r14-test.md` written (excluded).
- **open_questions**: none blocking. Optional later work: automated SIGTERM regression, malformed-`ps`/capture tests, single-source revision constants, wording precision.