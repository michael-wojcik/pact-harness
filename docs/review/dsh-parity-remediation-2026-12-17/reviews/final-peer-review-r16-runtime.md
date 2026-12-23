# Round-16 Final Peer Review — Runtime and Tooling

- **Reviewer:** `r16-runtime-reviewer` (independent, read-only review)
- **Date:** 2026-12-18
- **Frozen worktree:** `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16`
- **Tracked HEAD:** `c185e35a3bde3b0bc6e2dcfc924dc01d2829b6e1`
- **Verdict: NOT READY — one reproducible P2 defect remains in the Round-16 reporting contract; one P3 diagnostic observation.**

## Scope and reviewed snapshot

Reviewed the Round-16 receipt interruption lifecycle and reporting wrapper in both forms of `tools/parity_evidence/receipts.py`, its tests in `python/tests/test_parity_evidence.py`, and the adapter-support changes in `adapters/dsh/lib/forge_readiness.js` and `adapters/dsh/lib/tasks.js` with their added tests. Frozen file SHA-256 observed:

| File | SHA-256 |
|---|---|
| `tools/parity_evidence/receipts.py` | `4bb0dc83bd6fdde7eaf13e02aadfb95a73daf35afe639771ce8c76a6339b284a` |
| `python/tests/test_parity_evidence.py` | `146d84b8682f3648927f5ee5469aa43c78b6405df7a19ea4e076b2977a83df75` |
| `adapters/dsh/lib/forge_readiness.js` | `c753508ce9cd9356a9bbcf64629e534aa606621b0ebc78fc52749bd83aa6b15c` |
| `adapters/dsh/lib/tasks.js` | `0ac72555edc62ec347c2347f162cd9d5dcae61cf7f2cea53e37894bd9f2555f5` |

The only pre-existing untracked paths were the lead's excluded closure artifacts and the excluded `docs/review/dsh-parity-remediation-2026-12-17/` directory. I changed no tracked test, product, evidence, aggregate, or sidecar file. This report is written only to the excluded review directory; probe source lived in private `/tmp` scratch.

## F-R16-RT-01 — P2 — Handled SIGTERM during ordinary reporting still bypasses the reserved cleanup status or emits a success envelope first

### Contract

The controlling Round-16 claims are explicit and unconditional for reporting:

- `docs/platforms/dsh.md:583`: “A handled interruption during setup, wait, cleanup, finalization or reporting becomes a structured `ProcessCleanupError` cleanup failure in the embedded runner with reserved exit 86 and is never downgraded to ordinary success or timeout. … Embedded failure reporting is robust to catchable SIGTERM.”
- `docs/platforms/dsh.md:589-590`: the embedded runner “reports cleanup failure as structured JSON with reserved exit 86, including handled catchable interruption”.
- `docs/plans/dsh-behavioral-parity-remediation.md:1009` (Revision 18): “A handled interruption during setup, waiting, cleanup, finalization or reporting becomes a structured `ProcessCleanupError` embedded JSON failure with reserved exit code 86 … Reporting is robust to catchable `SIGTERM`.”
- The Round-15 reporting finding was graded P2 (`docs/review/dsh-parity-remediation-2026-12-17/reviews/final-independent-verification-r15.md:66-70`, `final-peer-review-r15-security.md:54-70`). Its required remediation included the whole interval “while a success/failure result is being reported” and said “No catchable termination may leave the managed lifecycle as ordinary rc 1/0 while an owned group exists or cleanup status is being emitted” (`final-peer-review-r15-security.md:50-52`). It expected one JSON object with `processCleanupFailed: true` and return 86.

### Source mechanism

The Round-16 handler is genuinely record-only, but pending state is not consulted across ordinary reporting paths. In `tools/parity_evidence/receipts.py` (and identically in the embedded `_PROBE_RUNNER` string):

- Normal `main()` serializes and prints the ordinary success/failure envelope directly at lines **1410-1413**, before control returns to the wrapper.
- `_main_exit_code()` checks `_OWNED_TERMINATION_DEFERRED` / `_OWNED_TERMINATION_PENDING` only once after `main()` returns, at lines **1431-1434**. A pending signal observed there constructs `ProcessCleanupError`, which the first handler reports with `processCleanupFailed: true` and returns 86 at lines **1435-1441**.
- The ordinary `except Exception` branch at lines **1451-1456** builds a `runnerError` payload, calls `_emit_runner_payload`, and returns **0** without ever checking pending/deferred state. Nothing checks pending after ordinary reporting either.
- `_emit_runner_payload()` at lines **1415-1422** is not the gap by itself: the record-only handler returns normally, so `print(json.dumps(payload))` succeeds and no retry or status decision follows. The gap is that pending termination is not re-evaluated before/after that emission.
- `__main__` installs `_on_owned_termination` as the real SIGTERM handler at lines **1459-1463**. The fresh module import leaves SIGTERM at `SIG_DFL`.

Thus the previous PCE-reporting crash is fixed, but a handled SIGTERM during normal reporting can still produce an ordinary success envelope as its first complete JSON document, and a handled SIGTERM during ordinary-exception reporting is silently discarded with rc 0. Neither is the single structured cleanup-failure result promised by the frozen documentation.

### Fresh independent reproduction

1. Extracted the exact `PROBE_RUNNER` string literal from `receipts.py` with `ast.parse`/`ast.literal_eval` into private scratch. It is **57,310 UTF-8 bytes**, SHA-256 `e4f205a28a1f4f38e0717182f542b3a83ed7efbc1470278563ee9d4bfc36a291`, identical to `receipts.RUNNER_BYTES` and its declared `RUNNER_SHA256`.
2. Loaded that unmodified extracted source through `runpy.run_path` under a non-`__main__` run name, installed its actual `_on_owned_termination` function with `signal.signal(SIGTERM, …)`, and replaced only `main` with a small synthetic stub to isolate each real reporting boundary. A proxy for the module's `json` object sent the process a real OS SIGTERM via `os.kill(os.getpid(), SIGTERM)` on the first `dumps` call, slept 30 ms so the real handler ran, then delegated to the original `json.dumps`. The real `_main_exit_code()` performed the reporting and determined the process exit. No exception type was fabricated.

| Synthetic entry point | What the real SIGTERM interrupts | Observed exit / state | Observed stdout |
|---|---|---|---|
| `normal_report`: stub calls the real `json.dumps` path for an ordinary envelope `{lane: synthetic-normal-report, passed: true, checks: {synthetic: true}}`, then returns 0. | Serialization inside normal success reporting at lines 1410-1412, before `main` returns. | **rc 86**, `pending=1`, `deferred=False`, handler fired. | **Two complete JSON documents/lines.** First: the ordinary success envelope with `"passed": true`. Second: `runnerError` = `runner observed a deferred SIGTERM after command execution; reporting cleanup failure`, `processCleanupFailed: true`, traceback ending at line 1432/embedded line 907, `commands: []`, `results: {}`. |
| `ordinary_error_report`: stub raises `ValueError('synthetic ordinary probe exception')`. | Serialization inside `_emit_runner_payload` while the ordinary `except Exception` branch reports that exception (lines 1451-1456). | **rc 0**, `pending=1`, `deferred=False`, handler fired. | **One JSON report with no `processCleanupFailed`**: `runnerError` = `synthetic ordinary probe exception`, traceback containing `ValueError: synthetic ordinary probe exception`, `commands: []`, `results: {}`. No cleanup-failure classification or exit 86 follows. |

For `normal_report`, `json.loads(stdout)` is not a single valid JSON document (extra data). Even a tolerant last-document consumer sees inconsistent status: the first line advertises ordinary success and only the second, with rc86, reports cleanup failure.

### Impact and severity

P2. This is a deterministic violation of the frozen handled-interruption reporting contract and an incomplete remediation of the prior P2 reporting finding. The ordinary-exception case is an actual handled SIGTERM with pending state recorded, yet it exits rc 0 as an ordinary report with no cleanup-failure flag. The success case returns rc86 but emits an ordinary passing JSON line first; direct runner callers parsing stdout as the documented single structured result can be misled or fail to parse it.

Impact is bounded and I do **not** claim false-green official evidence: the producer `_run_non_l8` checks `proc.returncode == RUNNER_CLEANUP_FAILURE_EXIT` at `receipts.py:2356` before JSON parsing at line 2366, so the observed rc86 normal-report case would still take the producer's fail-closed preserve-scratch path. An ordinary-error rc0 report already has `runnerError` rather than `passed: true`; it is misclassified/lost interruption status, not an accepted passing receipt. No naturally live owned group was established by this reporting-only probe.

### Required remediation

- Decide pending/deferred cleanup status before emitting any normal success envelope; do not print the ordinary envelope at lines 1410-1412 until the single reporting authority has decided whether the outcome is ordinary or reserved cleanup failure.
- Route all reporting paths through one exactly-once decision, and re-check pending state after ordinary-exception emission (and at exit) so a catchable record-only SIGTERM observed during reporting cannot return ordinary rc 0. A single JSON object with `processCleanupFailed: true` and rc86 must be the result, never a passing envelope followed by a second object.
- Add fresh signal-injection regression coverage for a real record-only SIGTERM firing (a) during normal success serialization/emission and (b) during ordinary `except Exception` reporting. Assert exactly one parseable JSON object, `processCleanupFailed: true`, rc86, and preserved producer scratch. The current suite's reporting test exercises the reserved PCE path and does not close these two ordinary-reporting paths.

## F-R16-RT-02 — P3 non-blocking — Producer diagnostics assert unconfirmed group death even when verified cleanup proof exists

At `tools/parity_evidence/receipts.py:2351-2353`, any `ProcessCleanupError` from `_run_owned_process` is wrapped as a new `ProcessCleanupError` whose message always says “scratch preserved … because death of the owned process group was not confirmed”. The emitted rc86 branch at lines **2356-2361** likewise always says death was not confirmed. Round-16 explicitly supports `owned_group_verified: true` for a handled interruption where drain/reap proof exists and reports cleanup failure anyway; the new wrapped producer error takes the class default `owned_group_verified = False` and does not surface that proof. `python/tests/test_parity_evidence.py:3319-3351` intentionally requires scratch preservation even when the retry has verified the group dead and reaped the leader.

I agree with retaining scratch conservatively; I do not classify that retention as a defect. The observation is only that the blanket operator diagnostic is inaccurate for the `owned_group_verified: true` case, and the accurate proof attribute is not carried on the producer-level exception. If producer reporting is intended to propagate the proof attribute promised by the docs, preserve it (and qualify the message); otherwise document that producer-level wrap deliberately resets it. This is P3 diagnostics/proof-visibility and is not the reason for NOT READY.

## Fresh tests and positive observations

| Check | Result |
|---|---|
| Full owned Python receipt suite freshly executed from frozen WT: `PYTHONDONTWRITEBYTECODE=1 python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_evidence.py` | **97 passed, 1 warning in 164.87s, exit 0.** |
| Fresh product JS tests: `node --test adapters/dsh/test/forge_readiness.test.js adapters/dsh/test/tasks.test.js` | **45 passed, 0 failed/skipped, 2500.82 ms, exit 0.** |
| Embedded runner copy | `RUNNER_BYTES` length 57,310 and SHA-256 `e4f205a28a1f4f38e0717182f542b3a83ed7efbc1470278563ee9d4bfc36a291` match between extracted source and module declaration; importing the module leaves SIGTERM disposition unchanged. |
| Adapter support review | Forge readiness validates/repairs the private directory before stale-cleanup, uses `lstat` and rejects symlinks/non-regular/foreign entries before age-based unlink, and writes via the confined unpredictable atomic helper. Task mirror normalizes real string ids once at public entry points and canonicalizes filename/payload id; invalid ids fail closed at writes/claims and quietly at reads/removal as documented. No product JS defect identified in reviewed changes. |

The passing suite demonstrates substantial positive coverage of R16: organic signals, stage/lifecycle interruptions, deadline budgets, verified/unverified ownership attribution, strict UTF-8 snapshots, racing EPERM proof, reserved child exit86, producer scratch behavior, and adapter hardening. Green tests are not an oracle for the two untested reporting windows reproduced above.

## Limits and integrity

- Findings apply to the frozen tracked HEAD and exact embedded copy above; no installed-host patch or hosted service is in scope.
- Both reporting probes replaced `main` with a synthetic stub solely to isolate reporting; each delivered a real OS SIGTERM to the actual installed handler and used the real reporting wrapper and exit determination. They establish deterministic classification/output defects at that boundary, not a naturally failed prior cleanup, a live child at reporting time, or a false-pass producer receipt.
- The full Python suite was run in place read-only with bytecode and pytest cache disabled; Node tests were also read-only. I did not rerun the project's full evidence-emission pipeline or other test modules outside the owned receipt suite and the two adapter test files.
- No tracked file was edited. Only private `/tmp` scratch and this excluded report were created; the report does not alter the frozen source review object.
