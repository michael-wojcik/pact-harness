# Round-15 independent test peer review — r15-test-reviewer

- **Date (UTC):** 2026-12-18
- **Reviewer:** `r15-test-reviewer` (fresh independent read-only test reviewer; no part in R15 implementation)
- **Task:** `task-238`
- **Frozen tracked HEAD:** `8148c037506dbd892247945851dd95745ce23f4f` (`fix: harden receipt cleanup interruption and failure handling`)
- **Frozen canonical source fingerprint:** `4560e2739564042ee4397e1620d114bd6dd1842eaccb4811512d665f3e91dd99` / 345 files
- **Verdict: NOT READY** — one deterministic, reproducible **P2 blocking** defect contradicts the Round-15 interruption-bounded cleanup guarantee and its closure documentation. The prior Round-14 implementation defects I was asked to recheck are otherwise closed, and the official evidence on disk is internally fresh and hash-consistent.

## 1. Blocking finding

### F-R15-T-01 — P2 (blocking): interruption bound is bypassed in the post-SIGTERM / pre-SIGKILL-delivery phase

**Claim under review.** Round 15 states that cleanup termination and reaping are "shielded, retry interruption-bounded and fail closed". More specifically:

- `docs/plans/dsh-behavioral-parity-remediation.md:991`: "Repeated interruption that exhausts the bound before termination is delivered or before reaping is verified fails closed with `ProcessCleanupError` and `owned_group_verified: false`, chained from the first interruption"; the text also says retries use fixed absolute deadlines and are interruption-bounded internal limits.
- `README.md:437-439` and `docs/platforms/dsh.md:583-585`: cleanup is "retry interruption-bounded and fail closed with `ProcessCleanupError` and an unverified status if the fixed deadline expires or interruption prevents proof".

**Observed behavior.** In both copies of the owned-process supervisor, repeated `BaseException` interruptions arriving after SIGTERM was sent and its grace period expired, but while SIGKILL delivery is repeatedly failing to get through, are **not counted against any bound**. The supervisor retries SIGKILL delivery indefinitely, continues past its grace/hard-timeout values, and keeps the owned child alive for as long as the interruption storm lasts. If the storm stops, it returns eventually with `ProcessCleanupError` whose `owned_group_verified` is **true** (drained after retries), not the documented bounded fail-closed **false** result. It never reports ordinary success, and the child is eventually reaped after release, so this is a liveness/bound and truth-of-guarantee defect rather than false success or data loss.

**Exact sites.**

- Module implementation `tools/parity_evidence/receipts.py:1483-1523`: after TERM, SIGKILL delivery and `kill_deadline` setup are at `:1486-1490`; the `except BaseException` handler at `:1507-1523` increments `state['interruptions']` at `:1510`, but its only deadline branch is `kill_deadline is not None and now >= kill_deadline` at `:1512-1517`. Before SIGKILL delivery has ever completed `state['kill_deadline']` is `None`. The only explicit retry bound is at `:1518-1522`: `state.get('term_deadline') is None and not state['term_sent'] and state.get('interruptions', 0) >= 8`; by the probed phase both `term_sent` is true and `term_deadline` is set, so this branch is skipped too. The unconditional `continue` at `:1523` retries the SIGKILL delivery forever.
- Embedded runner copy, inside `PROBE_RUNNER` (`tools/parity_evidence/receipts.py:526` start), has the identical logic at `tools/parity_evidence/receipts.py:696-733`: `except BaseException` at `:717`, interruption counter increment at `:720`, `kill_deadline` check at `:722-727`, pre-TERM-only bound at `:728-732`, retry `continue` at `:733`.

**Deterministic independent reproduction (private scratch only).** I ran a probe against the frozen worktree with `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python3 -B /tmp/r15rev.tpgDp3/kill_phase_probe.py`. It spawns a real child in a fresh session that ignores SIGTERM (`signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)`), captures the real anchor with `_capture_leader_anchor`, and temporarily wraps `receipts._signal_anchored_group`. For SIGTERM the wrapper delegates to the real implementation once (`term_deliveries=1`). For every SIGKILL attempt while a scratch `release` event is unset, it raises a custom `InjectedInterrupt(BaseException)` **before** delegating to the real SIGKILL sender. `receipts._stop_owned_process(p, anchor, grace=0.05, hard_timeout=0.05)` runs in a daemon thread while the main thread samples after 3.5 s. The wrapper and event are then restored/released, the thread joined, and the child reaped.

Control in the same run (interrupt every signal including TERM): `ProcessCleanupError`, `owned_group_verified=false`, `__cause__=InjectedInterrupt`, `calls=8`, elapsed 0.2878 s, message "...cleanup was repeatedly interrupted (InjectedInterrupt) before a verified termination signal could be delivered; cleanup unverified". That confirms the first phase's bound works.

Probe output for the SIGKILL-delivery phase (later, longer run; a prior 1.2 s run showed the same behavior with 47 interrupted attempts):

```json
{
  "still_looping_after_3.5s": true,
  "interrupted_kill_delivery_attempts": 111,
  "child_still_alive_during_loop": true,
  "elapsed_since_first_interrupt": 3.3706,
  "term_deliveries": 1,
  "result_after_release": {
    "outcome": "raised",
    "type": "ProcessCleanupError",
    "owned_group_verified": true,
    "cause": "InjectedInterrupt",
    "elapsed": 3.565420291997725,
    "msg": "anchored owned process group 37576 was verified drained after cleanup was interrupted (InjectedInterrupt); cleanup is still reported as failed"
  },
  "joined_after_release": true,
  "kill_delivery_attempts_total": 111,
  "child_returncode_after_release": -9
}
```

Interpretation: 111 interrupted SIGKILL attempts is beyond both the implemented inner bound of 8 and the outer supervisor's 64-attempt cap, yet neither bound fired. Sampling lasted 3.3706 s, roughly 67× the 0.05 s `hard_timeout`, with the child still alive. After release the real SIGKILL was delivered on the next retry and the child died; the result was `ProcessCleanupError` with `owned_group_verified=true`, not a bounded `owned_group_verified=false` cleanup failure. Had the signal storm continued, cleanup would not terminate. This is an external real-OS child and real TERM delivery; only the SIGKILL-delivery interruption is injected, deterministically and conservatively before any real kill is attempted.

**Why the R15 suite does not catch it.** `python/tests/test_parity_evidence.py:2546-2577` (`test_repeated_sigterm_during_cleanup_records_first_cause_and_still_reaps_both_copies`) uses `burst=4`, `interval=0.05` around the child's TERM marker. Those signals arrive during the grace window while TERM handling/retries are active; no test targets repeated interruption during SIGKILL delivery or exercises the exhaustion bound. `python/tests/test_parity_evidence.py:2444-2928` contains no assertion for the documented `owned_group_verified: false` exhaustion outcome. The new R15 docs-claims tests in `python/tests/test_docs_claims.py` only pin the exact prose substrings (including the `:991` sentence quoted above); they stay green while the implementation contradicts that prose.

**Required closure.** Enforce a real finite interruption bound in the post-TERM/pre-SIGKILL-delivery phase (and any repeated-interruption path where `kill_deadline`/`term_deadline` is still `None`), for both the module and embedded `PROBE_RUNNER` copies. On exhaustion raise `ProcessCleanupError` chained from the first interruption with `owned_group_verified: false`; retain the existing behavior that a verified drained group after an isolated interruption is still reported as `ProcessCleanupError` with verified status true. Add deterministic tests for both copies that interrupt SIGKILL delivery beyond the bound with a real child and assert bounded elapsed time, unverified failure, and eventual reaping after interruption stops (without leaving the test's child alive). If, alternatively, indefinite retry in that phase is intentional, the "retry interruption-bounded" and unverified-exhaustion statements in the plan, README, and DSH platform document must be narrowed and the limitation disclosed; the present zero-residual claim cannot stand as written. Any tooling-source change requires the normal fresh final evidence regeneration.

**Severity rationale.** P2: requires a sustained external interruption stream during cleanup to manifest; when the stream ends, a `ProcessCleanupError` is still raised (never ordinary success) and the real child is killed/reaped. It is blocking for this round because it deterministically falsifies the newly added bounded-fail-closed guarantee and its evidence-closure documentation, and the new tests do not cover the gap.

## 2. Prior Round-14 defects — recheck status

| R14 defect | Status from frozen code/tests and my runs | Evidence |
|---|---|---|
| SIGTERM during cleanup escaped as raw interruption | **Closed for the R14 scenario** (finite handler-raised interruptions during normal/timeout cleanup): handled as `BaseException`, preserved as first cause, converted to `ProcessCleanupError`; real-signal and monkeypatch tests pass. The narrower KILL-delivery bound gap above is new/distinct. | `tools/parity_evidence/receipts.py:1507-1523`; tests `:2512-2610` |
| Timeout discarded child's reserved exit 86 | **Closed:** reserved cleanup exit is always `ProcessCleanupError`, both normal and timeout paths, outer and embedded exit 86 JSON. | tests `:2676-2762` |
| Malformed UTF-8 `ps` output escaped | **Closed:** snapshots use strict UTF-8 decoding and fail closed without numeric signalling; maps to reserved exit 86; tests use invalid bytes `[255,254,128]`. | `tools/parity_evidence/receipts.py:1347-1391`; tests `:2765-2811` |
| Racing zombie-only `PermissionError` falsely reported cleanup failure | **Closed:** fresh anchored snapshot proof accepts already-drained zombie-only group and reaps leader; always-live case still fails closed. | tests `:2814-2859`, `:2862-2928` |
| Other `os.killpg` `OSError` unnormalized | **Closed:** wrapped in unverified `ProcessCleanupError`; EINVAL path tested both copies. | `tools/parity_evidence/receipts.py:1431-1458`; tests `:2862-2928` |

These closures do not cure F-R15-T-01.

## 3. Evidence, coverage truth, and freshness checks actually performed

- **Read-only frozen tree:** tracked tree was clean at HEAD `8148c037...`; only the two untracked closure docs and the excluded `docs/review/dsh-parity-remediation-2026-12-17/` were present. I modified no tracked source, test, doc, evidence, sidecar, closure, or other reviewer report. This excluded report is my only repository output.
- **Official evidence hashes independently recomputed on disk** and matched the accepted values: aggregate `manifest.json` sha256 `d28efa26...7f48c2`; `audit.json` `a16846ee...7678da6c`; `dispositions.json` `10dec603...9eead0`; `provenance/ext-evidence.json` `db492fd0...c5ca98`; sidecar `claims/claim-corrections.json` `3ddb2c55...1e0af`. Sidecar is supplementary provenance only, not substituted for official evidence.
- **Manifest inventory:** independently verified source-tree entries (345 files all hashes match, fingerprint `4560e273...f3e91dd99`), all 75 receipt files' bytes/hashes against `receiptInventory`, and all 10 nested runtime-witness files including the nested inventory digest `9af1c84e...c7d3ff`. Zero bad/missing/mismatched entries in my checks. Main archive verification showed 36 objects/75 refs all hash, size, read-only match; nested 3 objects all match. Raw artifact references resolved on disk.
- **Audit/dispositions:** `audit.json` reports pass true, 75 audited, zero warnings/errors/schema errors, 74 match + one documented divergence `EV-L8-016` (honest exit 1, failed aliases checks retained in raw). Nested audit pass true on F01 and D7. Dispositions show four findings AF-03..AF-06 all `closed_verified_not_a_defect`, zero verdict changes, frozen verdict counts unchanged (88 equivalent, 9 equivalent-by-different-mechanism, 7 different-actionable, 44 unknown). I did not re-adjudicate the underlying frozen behavioral-parity archive; I checked the presented receipts/audit/dispositions consistency and hashes.
- **Freshness:** HEAD committed 2026-12-18T07:11:28Z. Official R15 receipts were started/ended after it (about 07:18:54Z–07:23:52Z; F01 07:22:57Z–07:23:11Z, D7 07:23:11Z–07:23:12Z), before manifest/audit/dispositions at ~07:19Z–07:31Z. F01 27 arms / 801 predicates all true/pass, match; D7 209 predicates all true/pass, match. Both bind runner sha256 `9fc3f40b908c36e9ac5c96942fa3251cc94e649bd1b54aa2a6d5937571165901`, frozen tree `4560...`, HEAD `8148...`, installed host `0.3.0-rc.4`. R15 receipts are fresh for the frozen source, not stale R14 output. I did not rerun the installed-host E2E myself; R15's delta is receipt cleanup tooling and the earlier runtime evidence is hash/freshness-consistent.
- **Tests actually run (hermetic scratch, no repository edits):** the owned evidence suite completed **63 passed** in 100.90 s with one third-party warning; the targeted R15 cleanup/decoding/exit-86 selection completed **19 passed, 44 deselected** in 14.81 s with one third-party warning. Both pass counts agree with the dated owner observations; timing differs with machine load and is not a defect. Passing tests do not cover F-R15-T-01.
- **Limits:** I did not perform an exhaustive signal-race proof for every instruction boundary, did not rerun independent installed-host F01/D7 runtime witnesses, and did not edit or regenerate evidence. F-R15-T-01 was reproduced against the module copy; static line-by-line comparison confirms the identical handler and guards in the embedded copy, which the tests also execute for normal cases.

## 4. Nonblocking advisories

1. The R15 docs-claims tests are textual pins, not executable verification of cleanup semantics; F-R15-T-01 shows why implementation tests must target each phase of the guarantee (pre-TERM, grace, KILL delivery, post-KILL death/reap proof).
2. Keep the documented scope boundary explicit: owned session/process group only; detached descendants remain outside observation/cleanup, and timeout diagnostics stay best-effort pre-cleanup snapshots. The new docs already say this and I found no contradiction there.

## 5. Bottom line

R15's strict decoding, reserved exit-86 unification, shielded drain and evidence refresh are substantive and generally correct. The round is nevertheless **NOT READY** because its headline retry-interruption bound is absent in a reachable cleanup phase: deterministic evidence shows 111 consecutive SIGKILL-delivery interruptions, well past both configured retry limits and 67× hard_timeout, still looping with the child alive, then `ProcessCleanupError(owned_group_verified=true)` rather than the documented bounded unverified failure. Fix F-R15-T-01 and pin it with real-process tests before claiming zero residual R15 closure.
