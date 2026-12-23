# Round-16 independent test peer review — r16-test-reviewer

- **Date (UTC):** 2026-12-18
- **Reviewer:** `r16-test-reviewer` (fresh, read-only test reviewer; no part in R16 implementation)
- **Task:** `task-238` (teachback gate `task-237` accepted by lead)
- **Frozen tracked HEAD:** `c185e35a3bde3b0bc6e2dcfc924dc01d2829b6e1`, parent `8148c037506dbd892247945851dd95745ce23f4f`
- **R16 diff measured:** 15 tracked files, +2300 / −788 lines; product paths `tools/parity_evidence/receipts.py`, `adapters/dsh/lib/forge_readiness.js`, `adapters/dsh/lib/tasks.js`; tests and truth documents make up the remainder.
- **Verdict:** **READY on the R16 tracked delta — no blocking product, test, or documentation defect reproduced.** One excluded delivery artifact is stale and must be refreshed before final delivery (D-01 below).

## 1. Blocking findings

**None in the R16 tracked delta.** I reproduced no regression in receipt cleanup, forge-readiness symlink/temp safety, task-ID normalization, the hermetic tests, or the Round-16 truth claims. The one required delivery action is an administrative artifact outside the frozen commit and is recorded as D-01 rather than inflated into a code defect.

## 2. What I reviewed and measured

### 2.1 Receipt cleanup and interruption behavior (both copies)

- Read the R16 changes in `tools/parity_evidence/receipts.py` and the embedded `PROBE_RUNNER` copy. The shared owned-process helpers enforce fixed wall-clock deadlines; finite retry budgets are reset only after successful progress; exhaustion fails closed with `ProcessCleanupError` carrying `owned_group_verified=False` while preserving cleanup state. `owned_group_verified=True` is returned only on a fresh verified drain or actual leader-reap proof, and wrappers preserve that flag through normal, timeout, setup, wait, finalize, and reserved-exit paths.
- Waiting-phase interruption becomes a structured cleanup failure rather than escaping as the original exception. A verified drain followed by failure still raises `ProcessCleanupError`; it does not turn into success. The R16 module and embedded copy of `_run_owned_process` were compared manually as well as exercised by tests; no R16 defect found.
- Scope is bounded as documented: catchable handled SIGTERM and injected `BaseException` interruption at controlled checkpoints are covered. `SIGKILL`, `os._exit`, native crashes, detached `setsid`, and metadata helpers invoked outside this path are not claimed. Interruption during the `Popen` call itself remains outside the try/checkpoint shield; that is a residual scope limit, not a contradiction of the stated guarantee.
- The full hermetic `python/tests/test_parity_evidence.py` module passed independently in the original frozen worktree: **97 passed, 1 third-party deprecation warning, 158.30s** (log `/tmp/r16-test-review/fulltest-realwt.log`). A targeted R16 selection had also passed **34 tests in 23.10s**. The only warning is `pytest_asyncio`'s unset `asyncio_default_fixture_loop_scope`, unrelated to R16.

### 2.2 Fixture soundness

- Reviewed the new bounded fixture cleanup and the owner-loopback fixtures. `_fixture_cleanup_unreaped_proc` first sends SIGKILL to the owned process group, tolerates vanished/already-gone cases, waits up to 15s, then falls back to `proc.kill()` for at most 5s; an unexpected cleanup error is attached with `add_note` when a primary test failure exists and raised when none exists. The bounded-reap stub confirms the 15s/5s waits, one fallback kill, and the return-code update. The stubborn-child readiness helper still waits for the process tree's first tick before timing out the test.
- These fixtures are sound for their stated purpose: they reap real children on success, expected exception, and timeout, without masking the primary assertion. Residual theoretical limits are not R16 product defects: cleanup enumerates recorded owned PIDs rather than arbitrary descendants, and the fallback is a leader-only `proc.kill()` if the initial group kill unexpectedly failed. No leaked child or false pass was observed; all 97 tests completed.

### 2.3 Forge readiness: private directory, atomic file, predictable temp links

- Reviewed the complete R16 diff in `adapters/dsh/lib/forge_readiness.js` and the supporting `state_paths.js` primitives. The readiness path repairs a same-UID private directory to 0700, uses an unpredictable `O_EXCL|O_NOFOLLOW` owned temporary file at mode 0600 with fsync then rename, and returns typed refusals rather than fabricating a record. Readiness warning remains nonfatal and leaves the authoritative record undefined.
- Stale cleanup only removes validated regular same-UID files older than one hour inside the private directory, skipping symlinks, foreign-UID entries, and fresh files. Both legacy predictable temp links and attacker-planted atomic-looking temp links are ignored as cleanup candidates and cannot redirect the write. A symlinked root is allowed as a legacy alias only to a verified real private directory; the returned legacy path may still name that alias. Real-git fixture checks cover case-sensitive section/key matching and exact origin preference.
- No R16 code defect found. Coverage limit only: foreign-UID behavior cannot be exercised under a single UID, and no concurrency stress test is added; the primitive's ownership checks and exclusive-create algorithm are the basis for those properties.

### 2.4 Tasks: canonical IDs and confined paths

- Reviewed the full R16 diff in `adapters/dsh/lib/tasks.js`. `normalizeTaskId` requires a string, trims it, and validates it against the existing safe filename pattern; file lookup, canonicalization, write, derived block computation, completion claim, and removal all use the canonical ID. Padded numeric or newline/tab-padded IDs resolve consistently; invalid values (nonstrings, empty/whitespace, traversal, separators, NUL, embedded newline, dot segments) fail closed by throwing, returning empty/no-op, or not creating paths as appropriate to the API.
- Intentional tightening: numeric IDs are no longer silently coerced, missing IDs throw in direct canonicalization, and invalid non-null IDs throw on completion claim; null/undefined/missing-ID objects remain no-ops. Production call sites in `adapters/dsh/index.js` pass string host IDs or catch/log mirror failures; the installed adapter suite passes. Atomic writes now use the shared random temp suffix instead of the removed predictable suffix/counter. No R16 defect found.
- The new deterministic tests plant legacy predictable temp symlinks and verify the published record remains a real regular 0600 file with the victim untouched. Task tests cover padded canonical equivalence across every affected API, invalid-ID refusal, and no-op vs throw boundaries. No product regression reproduced.

### 2.5 Embedded runner AST/hash and exit contract

- Inspected the actual source and tests rather than trusting names. `RUNNER_BYTES` is the UTF-8 encoding of the embedded raw string, `RUNNER_SHA256` is computed dynamically from those bytes, and the reserved cleanup-failure exit is 86. The test parses both the module source and embedded source, requires all listed owned-process helper names to be shared, strips docstrings/annotations, and compares normalized ASTs. The archive path verifies embedded bytes against the dynamic digest; the manifest generator records `runnerSha256 = e4f205a28a1f4f38e0717182f542b3a83ed7efbc1470278563ee9d4bfc36a291`.
- Test-strength observation (nonblocking): the hash assertion is self-consistency by construction, not an independently pinned literal, and the normalized AST set deliberately excludes `_run_owned_process`. I manually checked that excluded function in both copies and found the logic aligned (only the grace parameter spelling/constant differs). The official evidence archive verification and manifest binding are the independent pin; a static expected hash here would conflict with the deliberate fresh-runner design. No false parity claim observed.
- Embedded `_main_exit_code` reports deferred/pending record-only SIGTERM as `ProcessCleanupError` with verified status and exit 86 after `main()`. Only `__main__` installs the record-only SIGTERM handler; importing/calling the module does not install a handler, and the outer producer leaves signal handling to its caller. A SIGTERM arriving after an ordinary JSON print but before the post-main pending check can produce a second failure JSON with exit 86; the producer handles exit 86 before parsing, so this is a harmless narrow diagnostic edge, not a blocker.

### 2.6 Documentation truth and official evidence freshness

- Corrected a test-environment false alarm: a first docs run imported the editable main checkout's `pact_harness` and therefore read the main checkout's stale docs/catalog, producing 20 irrelevant failures. The frozen worktree was not at fault. Rerunning from the frozen worktree with `PYTHONPATH=<worktree>/python/src:<worktree>` (confirmed import path is worktree source) passed **117 tests in 3.75s**: `test_claim_matrix.py`, `test_docs_claims.py`, `test_gate_matrix.py`, and `test_docs_evidence_ledger.py`.
- The R16 README, DSH platform document, remediation plan revision 18, claim/gate matrices, and test edits agree with the inspected implementation scope: receipt evidence-tooling hardening and separate adapter hardening; no installed-host patch, runtime-witness behavior, predicate count, arm count, gate verdict, or promotion change. The dated owner observations (97 passed / 98.97s and Node 496) are described as dated observations; my measured timings differ normally and are not a contradiction. The P8 collection pin is 1417 and passed the corrected-run census. The Round-16 optional claims sidecar is not present and is excluded unless separately authorized; its absence is not a defect.
- Read official R16 evidence at the real namespace `docs/review/dsh-parity-remediation-2026-12-17/evidence/` (not the nonexistent `dsh-behavioral-parity-remediation-2026-12-17` path). `manifest.json` generated `2026-12-18T09:17:04Z` binds baseline HEAD `c185e35…`, PACT `4.9.5`, host `0.3.0-rc.4`, and generator runner SHA `e4f205…`. `audit.json` generated `2026-12-18T09:23:39Z` reports pass true, schema errors 0, errors/warnings empty, warnings dispositioned, 75 receipts audited (68 owned + 7 additive), comparison results **74 match, 1 divergence** (the documented `EV-L8-016`), archive verify true, manifest errors empty. `dispositions.json` reports 4 findings all `closed_verified_not_a_defect`, zero verdict changes, and zero existing-test-result dependency.
- Direct runtime receipts read: `runtime-witnesses/receipts/EV-RUNTIME-F01-ARMS.json` — fresh deterministic probe, start/end about 09:18:48–09:19:04Z, comparison match, 801 predicates passed/all true, all 27 arms match pinned hook expectations. `EV-RUNTIME-D7-CALLS.json` — about 09:19:04–09:19:05Z, comparison match, 209 predicates passed/all true. File SHA-256 values independently computed: manifest `002b68adef8fc571b2ef5c99184ee6f58a9dd3eeaee2e9212b2c378ceda7a2f3`; audit `6e5bd927269dd42cf148a239de0c0064c5caa9f5208bc9fc15b17486c9f606d7`; dispositions `d6d320a947683512321875060e77b318c6903a75f2a2512bc50a7ef2bac7f659`; F01 `b40d11f5d9a93a2f3cb45f082382ec07e5dba274e2ba93e859703c7165797fbb`; D7 `8abf48ab5cbe668b4df30d590a5e54542352ee4a68223bcd07f9669d0295532a`. I did not rehash every archived object or rerun the installed-host E2E; this was a freshness/audit-result consistency check for the test/evidence-tooling delta.

### 2.7 Adapter suite

- Independent complete Node adapter run in the frozen worktree (`adapters/dsh && node --test test/*.test.js`): **496 tests, 496 passed, 0 failed, 0 skipped**, exit 0, about 29.7s. Log `/tmp/r16-test-review/jstest.log`. This matches the dated README/plan observation of 496 passing tests. Scratch work for source inspection was private; tests needing git ran only in the original frozen worktree.

## 3. Delivery action outside the frozen tracked delta

### D-01 — stale excluded closure artifact (must refresh before final delivery; not an R16 tracked defect)

The untracked excluded files `docs/review/dsh-behavioral-parity-remediation-closure.{json,md}` still describe an **earlier Round 7**: the Markdown header says `Final Closure Report, Round 7`, baseline HEAD `758f0a2b47072c0df20acb6617bd82e69062cc8a`, plan revision 9, canonical fingerprint `9331d344…` / 344 files. The JSON was generated `2026-12-17T19:59:25Z` and binds audit SHA `70bee0db05bdfa9da5afef7d768edea950d851821c677680d592b8c41335e808`; the current official audit SHA is `6e5bd927…f606d7` (above). Its zero open items and 41 closure rows therefore do not attest the Round-16 frozen HEAD or evidence.

This is not a defect in commit `c185e35…` and no official R16 receipt is missing. It is an untracked delivery artifact that evidently predates the final remediation rounds. Before presenting a zero-residual final closure, regenerate the closure report against the final frozen source and current audit fingerprint; do not cite the present closure files as current proof. I did not modify them (out of scope).

## 4. Nonblocking observations and residual limits

1. AST/hash test strength and fixture fallback limits in §§2.2/2.5 above are advisory only; no reproduced R16 failure and no required source change.
2. Residual interruption boundaries (during `Popen`, native fatal signals, detached children, metadata helpers) are outside the documented shield. No guarantee broader than the disclosure is warranted.
3. I did not modify tracked source, tests, docs, official evidence, closure artifacts, or another reviewer's report. My only repository output is this excluded review file. No self-completion was performed; task-238 is left for lead acceptance.

## 5. Bottom line

The R16 implementation and its tests/docs hold up under independent read-only review and execution. No P0/P1/P2 defect was reproduced in the frozen delta. Refresh D-01 before delivery, and report the evidence as measured here rather than describing the old closure artifact as current.