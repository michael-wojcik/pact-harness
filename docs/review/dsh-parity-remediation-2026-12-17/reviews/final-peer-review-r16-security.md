# Round-16 independent warm peer review — security, process cleanup and fail-closed state handling

## Review identity and scope

- **Role:** r16-security-reviewer (pact-security-engineer), adversarial find-only peer review.
- **Source under review:** frozen tracked worktree `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16`, HEAD `c185e35a3bde3b0bc6e2dcfc924dc01d2829b6e1` (parent `8148c037506dbd892247945851dd95745ce23f4f`). The dispatch-supplied canonical fingerprint `8558e920249b4500a4362514f929df1a0881a2250dd9099c5f93b1dc5d1f8991/345` was not independently recomputed by me.
- **Delta inspected:** `git diff HEAD^ HEAD` for `tools/parity_evidence/receipts.py`, `adapters/dsh/lib/forge_readiness.js`, `adapters/dsh/lib/tasks.js` and their tests, plus cumulative dependencies they rely on (`adapters/dsh/lib/state_paths.js`, non-test `index.js` call sites). Plan Revision 18 §27 and `docs/platforms/dsh.md` Round-16 paragraphs were checked against code and probes.
- **Read-only discipline:** no tracked file was edited and no commit was made. The only file I wrote in the worktree is this excluded review report. Live PACT/DSH state was not touched. Hermetic Node and in-process Python probes used private temporary directories and were cleaned up afterwards.
- **Not done:** I did not audit official Round-16 receipts, the excluded claims sidecar, closure JSON/Markdown, archives or the canonical fingerprint, and did not use them as proof. I did not run the full Python or full Node suites myself. Foreign-UID ownership attacks were not executable in this single-UID environment; that portion is source review only.

## Verdict

**NOT READY / changes required.** R16 materially fixes the R15 interruption escapes in the ordinary supervisor paths: the SIGTERM handler is now record-only, cleanup at entry is actually attempted, TERM/KILL retry is bounded by fixed absolute deadlines and per-stage budgets, verified-drain/reap attribution is substantially repaired, and reserved exit 86 is enforced in the module finalizer. The adapter changes also close the planted-temp/symlink and unnormalized-ID defects for the tested shapes; their own Node tests pass.

One confirmed **P2** reporting-classification defect remains in the embedded runner: a handled/recorded SIGTERM is silently discarded on ordinary-exception paths and during ordinary-error reporting, producing rc 0, a payload without `processCleanupFailed: true`, and unlike a cleanup failure no producer scratch preservation. That contradicts the unconditional "never downgraded to ordinary success or timeout / becomes structured ProcessCleanupError with reserved exit 86" claim. Two P3 contract-precision defects were also reproduced.

| ID | Severity | Status | Summary |
|---|---|---|---|
| F-R16-SEC-01 | **P2** | Confirmed by fresh private probes against the embedded runner source | Recorded SIGTERM is lost when `main()` raises an ordinary `Exception`, and when SIGTERM arrives during ordinary-error reporting or after `main()`'s pending check; result is rc 0 without `processCleanupFailed: true`, so the producer treats it as an ordinary probe divergence and removes scratch. |
| F-R16-SEC-02 | **P3** | Confirmed by fresh private probe against the embedded runner source | SIGTERM recorded while `main()` emits its normal success envelope yields two JSON documents on stdout (a `passed: true` envelope followed by the cleanup-failure envelope, rc 86). The producer is protected by checking rc 86 first, but raw stdout is not one structured cleanup-failure JSON document. |
| F-R16-SEC-03 | **P3** | Confirmed by fresh private Node probes | `normalizeTaskId` has no filename-length bound: a 300-character pattern-valid id is accepted by `taskFilePath` and `canonicalTask`. `writeTaskFile`/`claimCompletion` throw `TypeError STATE_PATH_UNSAFE_NAME` on a fresh root but raw `Error ENAMETOOLONG` when `tasks/<team>` already exists — not the uniform TypeError fail-closed boundary claimed. No file/dir is created in either case. |

No P0/P1 was found in the reviewed paths.

---

## F-R16-SEC-01 — P2 — Recorded handled SIGTERM is discarded on ordinary-exception paths

### Contract claimed

- `docs/plans/dsh-behavioral-parity-remediation.md:1009`: "A handled interruption during setup, waiting, cleanup, finalization or reporting becomes a structured `ProcessCleanupError` embedded JSON failure with reserved exit code 86 and is never downgraded to ordinary success or timeout. ... Reporting is robust to catchable `SIGTERM`."
- `docs/plans/dsh-behavioral-parity-remediation.md:1007`: the handler records pending interruption, never raises asynchronously; observations occur at explicit safe checkpoints. The embedded runner reports cleanup failure.
- `docs/platforms/dsh.md:581,583`: same Round-16 guarantee; the embedded runner reports cleanup failure as structured JSON with reserved exit 86, including handled catchable interruption.
- `tools/parity_evidence/receipts.py:1424-1457`: implementation of `_main_exit_code` in the embedded `PROBE_RUNNER` (the archived runner actually emitted to producers).

### Defect location and mechanism

`tools/parity_evidence/receipts.py:1429-1434` checks `_OWNED_TERMINATION_DEFERRED or _OWNED_TERMINATION_PENDING > 0` **only after `main()` returns normally**:

```python
try:
    main()
    if _OWNED_TERMINATION_DEFERRED or _OWNED_TERMINATION_PENDING > 0:
        err = ProcessCleanupError("runner observed a deferred SIGTERM after command execution; reporting cleanup failure")
        err.owned_group_verified = True
        raise err
except ProcessCleanupError as exc:
    ...
    return 86
...
except Exception as exc:
    ...
    payload = {"runnerError": str(exc), "traceback": ..., "commands": COMMANDS, "results": RESULTS}
    _emit_runner_payload(payload)
    return 0
return 0
```

The record-only handler (`receipts.py:559-571`) only increments `_OWNED_TERMINATION_PENDING`. Once the first SIGTERM is deferred, `_OWNED_TERMINATION_DEFERRED` stays true and later checkpoints never raise again; outside supervisor checkpoints the signal is just a counter. Consequences in the actual code:

1. **Pending/deferred signal followed by ordinary `main()` exception.** The pending check is skipped because `main()` raised; control enters `except Exception` at lines 1451-1456. The runner emits an ordinary `runnerError` payload with no `processCleanupFailed` key and returns 0. `_OWNED_TERMINATION_PENDING` may still be 1 and `_OWNED_TERMINATION_DEFERRED` may be true or false; nothing revisits them.
2. **SIGTERM arriving during ordinary-error reporting itself.** Handler runs during formatting/printing in lines 1451-1455, records pending, and returns. Emission completes and line 1456 returns 0 without re-checking pending. This is the sibling of R15-SEC-02, which was fixed only for the `ProcessCleanupError` branch.
3. **Signal after the check.** A signal landing between line 1431's check and line 1457's return is likewise recorded but ignored; this narrow window follows by inspection and was not raced externally.

### Fresh reproduction (private, in-process, actual embedded source)

I compiled the exact `receipts.RUNNER_BYTES` into a private namespace, installed its real `_on_owned_termination` as the process SIGTERM handler, reset its pending/deferred globals, substituted only `main`, and called its actual `_main_exit_code`.

**Probe 1 — owned command completes, then handled SIGTERM, then ordinary error:**

```python
def probe_main():
    p = ns["_run_owned_process"]([sys.executable, "-I", "-c", "print('ok')"],
        cwd=scratch, env=dict(os.environ), timeout=5.0, grace=0.2, hard_timeout=2.0)
    os.kill(os.getpid(), signal.SIGTERM)
    raise RuntimeError("ordinary post-command failure after handled SIGTERM")
ns["main"] = probe_main
rc = ns["_main_exit_code"]()
```

Observed:

```text
rc=0 pending=1 deferred=False
stdout_lines=1
payload_keys=['commands', 'results', 'runnerError', 'traceback']
processCleanupFailed=None runnerError='ordinary post-command failure after handled SIGTERM'
```

The owned child was really spawned and its supervisor returned normally; the catchable SIGTERM was really delivered and handled by the embedded handler; yet rc is 0 and the cleanup-failure marker is absent.

**Probe 2 — SIGTERM during ordinary-error payload formatting:**

```python
def probe_main():
    raise ValueError("ordinary probe failure")
ns["main"] = probe_main
# private-process hook: real json.dumps wrapper sends SIGTERM to self only when
# formatting the payload that has runnerError and lacks processCleanupFailed.
```

Observed:

```text
rc=0 pending=1 deferred=False lines=1 hits=1
keys=['commands', 'results', 'runnerError', 'traceback'] processCleanupFailed=None runnerError='ordinary probe failure'
```

### Impact

- `receipts.py:2351-2353` preserves scratch and raises `ProcessCleanupError` only when the module supervisor raises. `receipts.py:2356-2361` preserves scratch and raises only when the archived runner's return code equals reserved 86. Any other rc proceeds to `json.loads(proc.stdout)` at lines 2365-2370 and normal receipt building; scratch is removed by `_scratch_directory` because `preserve_scratch[0]` was never set.
- In the reproduced paths the handled signal is therefore reported as an ordinary probe error/divergence (rc 0, no `processCleanupFailed: true`), not as the reserved cleanup-failure result. The producer can continue generating receipts instead of failing closed and preserving evidence. In my probes the owned child was already drained/reaped, so I did not reproduce a live-child leak; severity is P2 rather than P1. The contract violation is nonetheless direct: a handled SIGTERM is silently discarded on the ordinary-exception branch, and the runner's own state still records it (pending=1).
- The tests added by R16 cover SIGTERM during setup and during `ProcessCleanupError` reporting (`python/tests/test_parity_evidence.py:2914-3054`), but not signal during/after an ordinary `main()` failure. All 34 targeted R16 tests pass while this hole remains.

### Required remediation

- Make recorded pending/deferred SIGTERM dominate every exit path of `_main_exit_code`: check it after catching ordinary `Exception` too, and re-check after emission before returning. Prefer a single exit-classification function so the normal-return, PCE, `_OwnedTermination`, and ordinary-Exception branches cannot diverge.
- Propagate `owned_group_verified` from actual supervisor proof rather than unconditionally setting True on this deferred path; only a fresh verified drain/reap (or no owned child having been started) establishes proof.
- When pending/deferred is set, emit only the cleanup-failure payload with `processCleanupFailed: true` and return 86; do not return the ordinary-error payload/rc 0. Keep normal probe divergence (no signal) at its established rc 0 behavior.
- Add regression tests (in both relevant embedded/module exit layers as applicable) for: pending and already-deferred SIGTERM followed by an ordinary `Exception` from main; SIGTERM during ordinary-error formatting/printing; and a signal in the post-main check-to-return window via an injected trace/checkpoint. Assert rc 86, single failure JSON with `processCleanupFailed: true`, no ordinary-error payload, and producer scratch preservation.

---

## F-R16-SEC-02 — P3 — Recorded SIGTERM during normal success-envelope emission emits two JSON documents

### Location and mechanism

- `tools/parity_evidence/receipts.py:1410-1412`: `main()` prints its normal envelope, including `"passed": ...`, before returning.
- `tools/parity_evidence/receipts.py:1429-1441`: after `main()` returns, pending SIGTERM raises `ProcessCleanupError`; the handler prints a second JSON document via `_emit_runner_payload` and returns 86.

### Fresh reproduction

Using the actual embedded `_main_exit_code` and real handler, a private `main` emitted a normal envelope-like line and delivered SIGTERM to itself before returning. Observed:

```text
rc=86 pending=1 deferred=False lines=2
0 passed= True processCleanupFailed= None runnerError=
1 passed= None processCleanupFailed= True runnerError= runner observed a deferred SIGTERM after command execution; reporting cleanup failure
```

### Impact

The producer's rc-86 gate at `receipts.py:2356-2361` raises and preserves scratch **before** parsing runner stdout, so the official producer is fail-closed and does not record a false match. The defect is lower severity: embedded stdout for this handled interruption is two concatenated JSON values, the first advertising `passed: true`, not one structured cleanup-failure JSON document. Raw logs or any consumer that reads the first JSON line before checking the exit code can misclassify a killed run. This conflicts with the stated "structured ... embedded JSON failure" wording (`docs/plans/dsh-behavioral-parity-remediation.md:1007,1009`; `docs/platforms/dsh.md:581,583`).

### Required remediation

Emit the success envelope only after pending/deferred SIGTERM has been ruled out, or buffer/withhold it until `_main_exit_code` decides; on cleanup failure emit only the `processCleanupFailed: true` payload with rc 86. Add a test that SIGTERMs during/around the real main success print and asserts exactly one JSON document, the failure payload, rc 86.

---

## F-R16-SEC-03 — P3 — Overlong pattern-valid task ids are not rejected by the normalization boundary

### Claim and locations

- `docs/plans/dsh-behavioral-parity-remediation.md:1011`: task-mirror path handling normalizes ids at every public boundary; "Non-string or trimmed-invalid ids fail closed with `TypeError` and create no files or directories"; direct canonicalization of missing ids throws.
- `adapters/dsh/lib/tasks.js:84-93`: `normalizeTaskId` trims and tests only `NAME_PATTERN`; it has no length bound. `NAME_PATTERN` in `state_paths.js:26` is `/^[A-Za-z0-9_-]+$/` with no length cap.
- `adapters/dsh/lib/tasks.js:95-110`: `taskFilePathForId`/`taskFilePath` return `id + '.json'` without state-path leaf validation. `canonicalTask` line 385 also accepts the id.
- The eventual write reaches `writeStateFileAtomic` → `validateLeaf` (`state_paths.js:75-81,539`), which rejects a leaf over 255 characters with `TypeError STATE_PATH_UNSAFE_NAME`. But before that, `refuseSymlinkedTaskFile` (`tasks.js:325-336`) calls `lstatSync(file)`; when the team directory exists the OS raises `ENAMETOOLONG`, and the catch rethrows all errors except ENOENT.

### Fresh private Node probes

```text
--- long task id (300 x 'a'), fresh root ---
taskFilePath OK /var/.../state/tasks/team1/aaaa...json (length 399)
canonicalTask OK returns 300-char canonical id
writeTaskFile THROW TypeError code=STATE_PATH_UNSAFE_NAME
claimCompletion THROW TypeError code=STATE_PATH_UNSAFE_NAME
read= {}   remove= undefined   tasks dirs created? false

--- same id after tasks/team1 already exists (mode 0700) ---
writeTaskFile THROW Error name=Error code=ENAMETOOLONG
tasks entries after []
```

### Impact and remediation

No file or directory is created and no escape occurs — the defect is fail-closed consistency/overstatement, not a boundary bypass. The public path/canonicalization functions return an unusable id/path, and callers see either `TypeError STATE_PATH_UNSAFE_NAME` or a raw `Error ENAMETOOLONG` depending on whether the parent directory exists. Enforce the component limit in `normalizeTaskId` (task id length plus `.json` ≤ 255, i.e. id ≤ 250) and throw the same domain TypeError; test fresh and existing team directories, `taskFilePath`, `canonicalTask`, read/remove/write/claim. Longer team-name handling is adjacent pre-existing state-path validation, not changed here.

---

## R15 findings re-check and verified strengths

- **R15-SEC-01 (setup SIGTERM): fixed for embedded catchable SIGTERM in the controlled paths.** The handler is record-only (`receipts.py:562-571,1459-1463`). Setup after Popen/readers is guarded (`1065-1121`); checkpoint interruptions trigger anchor recapture and `_run_anchored_cleanup`, then structured PCE verified True only after cleanup returns. The real-SIGTERM-after-spawn-and-readers embedded test and injected module setup test passed. Remaining weakness is only the exit-classification hole F-R16-SEC-01.
- **R15-SEC-02 (SIGTERM during PCE reporting): fixed on the PCE branch.** `_emit_runner_payload` retries up to 8 times catching BaseException while the real handler records only; the PCE except branch returns 86 with `processCleanupFailed: true`. The real reporting test passed. The untouched ordinary-error reporting path is F-R16-SEC-01, and the dual-document success case is F-R16-SEC-02.
- **R15-SEC-03 (interrupt at cleanup entry skipped attempt): fixed.** `_stop_owned_process_impl` catches BaseException at entry (`receipts.py:716-773`), records the interruption, continues against fixed deadlines, and returns the interruption only after a fresh verified drain. `_run_anchored_cleanup` (`945-975`) retries only raw entry/escape failures, bounded to 8. Targeted entry transient/exhausted tests passed.
- **R15-SEC-04 / R15 architect unbounded KILL retry / lost verified attribution: fixed in reviewed paths.** Stop state has fixed per-stage deadlines (`687-695`); each forwarding stage is attempted once, interruption budget is 8 per stage, reap budget 8/32 outer, and exhaustion raises PCE with `owned_group_verified = False`. Verified-drain interrupted cleanup raises PCE True with cause preserved (`779-797`, `861-872,1017-1019`); interrupted verified reap raises PCE True (`930-940`); raw interruption after actual reap is retained without re-signalling (`853-858`). Tests for stage-by-stage repeated interruption, finalizer nested failure, and post-reap interruption passed.
- **Reserved exit 86 and scratch preservation (normal paths): sound.** `_finalize_owned_process` checks cleanup interruption first, then a child return code equal to 86, raising PCE even on normal or timed-out paths with `owned_group_verified = True` after verified cleanup. Producer `_run_non_l8` preserves scratch on any PCE and on rc 86 and aborts without building the receipt. `_scratch_directory` removes only when `preserve[0]` stays false. The only bypass found is an embedded rc 0 ordinary-error return (F-R16-SEC-01).
- **Ownership proof attribution.** All embedded PCE sites setting True were checked: verified-drain wrapper, reap timeout/interruption after drain, post-cleanup reader/finalization interruption, reserved 86 after cleanup, setup/wait after successful cleanup, and final pending check on normal return. They are accurate when a child was supervised; the pre-spawn "no owned child was started" True is vacuous but harmless. Raw `except _OwnedTermination` at lines 1442-1450 would assert True without proof, but the actual handler never raises and checkpoints are wrapped, so it is unreachable naturally and is noted as defense-in-depth only.

## Adapter hardening verification (forge readiness, state paths, task mirror)

**Node tests run:** `node --test adapters/dsh/test/forge_readiness.test.js adapters/dsh/test/tasks.test.js` on Node v26.13.1: **45 tests, 45 pass, 0 fail** (2.27s), including the new R16 W2c case-variant Git config, planted-temp, stale-temp, unsafe-destination, alias, padded-ID and invalid-ID tests.

- **Forge private atomic write:** `writeForgeReadinessRecord` (`forge_readiness.js:379-388`) validates/repairs the canonical `pact-harness` directory through `ensurePrivateDir` to 0700 before cleanup/write. `writeStateFileAtomic` creates a same-directory temp with O_CREAT|O_EXCL and O_NOFOLLOW (when available), unpredictable 32-bit crypto-random suffix plus pid/counter, fstat regular/same-uid, fchmod 0600, writes all bytes, fsyncs, closes, checks leaf symlink/non-regular and renames. Existing symlink parents or record leaf, regular-file parents and foreign/unsupported leaves fail before touching victims. Owned temp is unlinked on failure. A state-root symlink alias is resolved to the real private directory while the returned legacy path remains an alias. **Advisory precision:** an existing directory at the record leaf is not rejected by the typed precheck (`state_paths.js:542-547,579-584` allow isDirectory); rename then fails closed with raw Node `Error EISDIR`, temp removed and victim directory untouched. That is fail-closed but not a typed `StatePathError`; the plan/docs "typed errors"/"unsafe record leaf" wording should either cover only non-regular leaves or the writer should explicitly reject a directory with a typed error.
- **Stale cleanup:** only in the validated private canonical directory, for matching legacy/new names; `lstat` first skips symlinks and non-regular files and foreign UIDs; only old (>1 hour) regular same-UID files are unlinked. Fresh private test confirmed old FIFO with legacy-looking name is skipped without blocking, old symlinks survive untouched, fresh/old regular temps behave as specified. Foreign-UID skip was source-reviewed only. Path-based lstat-then-unlink races by a same-UID actor or through a world-writable operator-owned state root remain within the documented private-directory/same-UID boundary; no cross-UID redirection was found.
- **Remote parsing:** section and `url` key matching are case-insensitive, subsection capture is exact, lowercase `origin` preferred, otherwise first URL. Existing W2c oracle test passes; only canonical quoted `[remote "name"]` syntax is recognized (pre-existing limitation, not a regression).
- **Task mirror IDs:** normalized once at every public entry (`readTaskFile`, `writeTaskFile`, `removeTaskFile`, `taskFilePath`, `canonicalTask`, `claimCompletion`); writes overwrite payload id with canonical form and derive blocks from canonical filenames; invalid/non-string/empty/padded-traversal ids fail closed with TypeError (or return {}/quiet as contracted); null/undefined/missing claim ids no-op. New tests pass and no padded names are created. Only the overlong-id gap F-R16-SEC-03 remains.

## Independent test and probe inventory

1. **Node targeted tests:** `node --test adapters/dsh/test/forge_readiness.test.js adapters/dsh/test/tasks.test.js` → 45 passed / 0 failed (Node v26.13.1, macOS).
2. **Python targeted tests (read-only execution of owned suite):**
   `python3 -m pytest -q python/tests/test_parity_evidence.py -k "cleanup_wrapper_entry_interruptions or organic_real_sigterm_storm or finalizer_never_upgrades or raw_interruption_after_verified_reap or embedded_and_module_supervisor_helpers or repeated_interruption_at_every_cleanup_stage or fixture_cleanup or real_sigterm_after_spawn or module_interruption_during_setup or real_sigterm_during_cleanup_failure"` → **34 passed, 63 deselected, 1 warning in 22.64s**. Total collected 97, matching the collection count stated in the plan; I did not run the deselected 63.
3. **Three fresh Python in-process probes** compiling the exact embedded `PROBE_RUNNER` and running its real `_main_exit_code` with the real record-only handler: results in F-R16-SEC-01 and F-R16-SEC-02. These are deterministic harness probes of the embedded source, not complete archived-runner subprocess runs.
4. **Fresh private Node probes:** overlong id on fresh/existing directory; forge undefined/null/number record payloads (preexisting acceptance writes non-object JSON like `"undefined\n"`; not an R16 finding because caller always passes a built object), directory leaf raw EISDIR, FIFO leaf typed STATE_PATH_UNSAFE and old FIFO stale-temp skip without hang.

## Honest limits

- In-process signal probes substituted `main` and, in probe 3, wrapped `json.dumps` to deliver a genuine SIGTERM at a deterministic point; they did not alter receipts.py on disk and exercised its actual embedded exit code. F-R16-SEC-01's post-check race (item 3) is inspection-only, not externally raced.
- The primary finding's reproduced scenarios had no live owned child at exit; fail-closed cleanup of a still-live inner group on those exact ordinary-exception paths was not reproduced. Scratch removal consequence is from the producer's reviewed control flow, not a separate producer subprocess run.
- Linux-only/macOS-only signal/EPERM nuances, same-UID adversarial scheduling races, SIGKILL/os._exit/native crash, detached setsid descendants and real installed DSH host are outside this review; the plan already documents most of these limits. The "handled catchable SIGTERM never downgraded" claim is nevertheless contradicted within the covered scope by F-R16-SEC-01.

## Reviewer verdict summary

**Blocking / changes required:** F-R16-SEC-01 (P2) is a confirmed contract/reporting defect in the embedded runner and contradicts the Round-16 never-downgrade/structured-86 claims; it should be fixed and freshly tested before the frozen HEAD is certified as zero-residual. F-R16-SEC-02 and F-R16-SEC-03 (P3) are confirmed precision defects that can be fixed in the same round. R15's substantive cleanup/interruption/attribution defects are otherwise fixed in the paths tested, and the adapter hardening is sound for the tested and source-reviewed within-UID boundary.
