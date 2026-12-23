# Round-16 Independent Final Verification — DSH Behavioral Parity Remediation

- **Reviewer:** `r16-independent-verifier` (independent, read-only certification lane; task #40).
- **Date:** 2026-12-18 (America/New_York; measurements through approximately 04:44 EST / 09:44Z).
- **Frozen worktree:** `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16`.
- **Verdict: NOT CERTIFIED / NOT READY.** I independently reproduced three supervisor/reporting defects in the frozen Round-16 source. The lead adjudicated F-R16-IV-01 as a valid blocking **P1**, F-R16-IV-02 as **P2**, and F-R16-IV-03 as **P3**, and routed them to Round-17 remediation. Round-16 official evidence is historical and is not certification of a fixed final state. Green suites and internally consistent official artifacts do not override these reproducible counterexamples.
- **Read-only discipline:** the only file I wrote in the worktree is this excluded review report. Probe source, output, and suite logs live only in private `/tmp/r16-independent-verifier` scratch. At the times of my source inspection, fingerprint measurement, probes, and suite runs, tracked working-tree and index diffs were clean (HEAD `c185e35a`; reviewed file hashes tabulated below). No commit was made. A later concurrent teammate modification appeared only after I had written the report; see the concurrency notice in §1 and do not mistake the moving working tree for this frozen review snapshot.

## 1. Frozen snapshot and reviewed artifacts

| Field | Independently measured |
|---|---|
| Tracked HEAD | `c185e35a3bde3b0bc6e2dcfc924dc01d2829b6e1` |
| Canonical fingerprint via `tools.parity_evidence.receipts.source_tree_fingerprint(Path(WT))` | `8558e920249b4500a4362514f929df1a0881a2250dd9099c5f93b1dc5d1f8991`, file count `345` |
| `git diff --quiet` / `git diff --cached --quiet` | both clean |
| `git status --porcelain -uno` | empty |

| Reviewed source | SHA-256 |
|---|---|
| `tools/parity_evidence/receipts.py` | `4bb0dc83bd6fdde7eaf13e02aadfb95a73daf35afe639771ce8c76a6339b284a` |
| `python/tests/test_parity_evidence.py` | `146d84b8682f3648927f5ee5469aa43c78b6405df7a19ea4e076b2977a83df75` |
| `adapters/dsh/lib/forge_readiness.js` | `c753508ce9cd9356a9bbcf64629e534aa606621b0ebc78fc52749bd83aa6b15c` |
| `adapters/dsh/lib/tasks.js` | `0ac72555edc62ec347c2347f162cd9d5dcae61cf7f2cea53e37894bd9f2555f5` |
| `adapters/dsh/lib/state_paths.js` | `6c683b5bc309f0d713f29bcf34873ce5cf0204c31cd932c3114ba04cd25d7cdf` |
| `docs/plans/dsh-behavioral-parity-remediation.md` | `5963025af78639e6a878ea81f0a438bd601d1f5dbec7e927a66c882d11871539` |
| `docs/platforms/dsh.md` | `a6d336b72890d46d890aa090d1aefc17e7d2c1735c1c6558acf1494da5daa8ce` |

**Concurrency notice at final report hash time (2026-12-18 04:45:16 EST / 09:45:16Z):** while finalizing this report, `git status --porcelain -uno` changed from empty to ` M adapters/dsh/lib/tasks.js`. Its mtime was `2026-12-18T04:44:53-0500`, size 20,214 bytes, SHA-256 `c8232c890ac9691befb0d9e88e96e3c9a39af4fe9209c0da360f00a230ea0c3c`, with a 54-insertion/16-deletion diff adding task-ID/dependency bounds. That is another teammate's concurrent remediation activity, not my edit (I have written only this excluded report); I did not test, accept, or certify it. HEAD remains `c185e35a`, index is clean, and all hashes/measurements above describe the frozen tracked snapshot I reviewed before this edit. The workspace is now moving and must not be represented as frozen Round-16 state.

## 2. Confirmed defects

| ID | Severity | Lead adjudication | Finding |
|---|---|---|---|
| F-R16-IV-01 | **P1, blocking** | Valid | Raw `RuntimeError` during the wait phase bypasses the `except BaseException` anchored cleanup in both supervisor copies; embedded wrapper reports ordinary rc 0 while the owned child remains live. |
| F-R16-IV-02 | **P2** | Valid | A real handled record-only SIGTERM delivered during ordinary runner-error reporting is downgraded to rc 0 without `processCleanupFailed`, so the producer does not treat it as a cleanup failure. |
| F-R16-IV-03 | **P3** | Valid | A handled SIGTERM after the normal success JSON was already printed yields rc 86 but two JSON documents on stdout instead of one cleanup-failure document. |

### F-R16-IV-01 — P1 blocking — raw `RuntimeError` escapes wait without cleanup and is reported as ordinary rc 0

**Locations.** `tools/parity_evidence/receipts.py:1142` in the embedded runner and `:2078` in the module both order `except RuntimeError: raise` before `except BaseException`. `ProcessCleanupError` subclasses `RuntimeError` (embedded `:551`, module `:1479`), so the early clause is needed to pass cleanup errors through, but it also passes through every raw `RuntimeError` raised during waiting. The wait bodies are embedded `:1126-1161` and module `:2062-2097`; the documented guarded surface includes catchable `BaseException` interruption during wait. `_main_exit_code` (`:1424-1457`) then catches ordinary `Exception` and returns 0 after printing only an ordinary `runnerError` payload.

**Independent reproduction.** `/tmp/r16-independent-verifier/probe_r16_iv.py` executed the exact `receipts.RUNNER_BYTES` namespace and the module helpers using harmless owned Python sleep children in new sessions. Interruptions were injected only into the probe's own process/namespace; cleanup sent SIGKILL only to the captured own child group and waited for it.

- Embedded `_run_owned_process`, with `_leader_has_exited` raising `RuntimeError('injected RuntimeError during wait')` once: raw `builtins.RuntimeError`, not `ProcessCleanupError`; `owned_group_verified` absent; `proc.returncode is None`; own PGID equal to child PID and child observed live (`Ss`). Only the probe's final SIGKILL removed it; wait returned `-9` and final snapshot rows were empty.
- Module `_run_owned_process`, same injected wait error: raw `builtins.RuntimeError`, `returncode None`, same live-child observation; probe SIGKILL returned `-9`.
- Module real asynchronous interruption: installed a SIGUSR1 handler that raises `RuntimeError`, then had the observer send SIGUSR1 to self once during wait. Result was raw `RuntimeError('SIGUSR1 handler RuntimeError during wait')`; child was still live with `returncode None`; probe SIGKILL returned `-9`.
- Control at the same wait point, embedded and module: injected `KeyboardInterrupt` produced `ProcessCleanupError` with `owned_group_verified=True` and message that anchored owned process-group cleanup verified drained and reaped; child return code `-15`, already reaped (`ProcessLookupError` on `getpgid`), snapshots empty. This confirms the ordinary `BaseException` path works and isolates the raw `RuntimeError` exception from it.
- Full embedded `_main_exit_code` with `main` running the supervised process and the observer injecting that raw `RuntimeError`: return code **0**, `pending=0`, `deferred=False`; one stdout JSON object `{runnerError: 'injected RuntimeError during wait', traceback: ..., commands: [], results: {}}`, with no `processCleanupFailed`; owned child still live in `Ss` with `returncode None`. The probe's final SIGKILL reaped it.

**Impact.** Unlike the reporting defect below, this path leaks a live owned child while the embedded runner exits 0 as an ordinary probe failure. It violates both the catchable-wait fail-closed cleanup contract and reserved rc-86 structured cleanup reporting. A plain record-only SIGTERM does not raise, so triggering requires a `RuntimeError`-raising interruption/custom signal handler or equivalent raw error during wait; the lead adjudicated this synthetic but contract-valid reproduction blocking P1.

**Required remediation direction.** Do not let the `ProcessCleanupError` pass-through swallow unrelated `RuntimeError`s. Re-raise only cleanup errors, or route raw wait `RuntimeError` through the same anchored cleanup/fail-closed path as other catchable `BaseException`s, in both copies. Add embedded and module regression tests with a real owned child and raw wait `RuntimeError`, asserting structured cleanup failure, proof attribution only when actually verified, no raw escape, and no live owned group afterwards.

### F-R16-IV-02 — P2 — handled SIGTERM during ordinary-error reporting is lost and returns rc 0

**Locations.** Embedded `_main_exit_code` at `tools/parity_evidence/receipts.py:1424-1457`: generic `except Exception` builds ordinary `runnerError` payload and returns 0 without consulting pending/deferred SIGTERM. `_emit_runner_payload` (`:1415-1422`) retries printing and ignores the pending state. Producer handling at `:2356-2361` preserves scratch and raises only for rc 86; an rc-0 ordinary runner error is consumed as an ordinary probe error/divergence.

**Independent reproduction.** Exact embedded namespace with the record-only SIGTERM handler installed by running `__main__` setup. A control `main` raising `ValueError('ordinary probe failure')` returned rc 0, `pending=0`, `deferred=False`, one ordinary `runnerError` JSON without `processCleanupFailed`. Then the same failing `main` had a wrapper around `_emit_runner_payload` send real `os.kill(os.getpid(), SIGTERM)` to self only when entering emission of that ordinary-error payload, before delegating to the original emitter. Observed: **rc 0, `pending=1`, `deferred=False`**, one ordinary-error JSON, `processCleanupFailed` absent. The signal was caught by the real record-only handler during reporting, yet the already-selected generic return path discarded it.

**Impact.** A handled interruption in the reporting window is misclassified as ordinary probe failure, does not use reserved rc 86, and can cause the producer to discard scratch rather than preserve cleanup-failure evidence. Independent warm runtime/security reviews reproduced the same reporting family (their F-R16-RT-01 / F-R16-SEC-01, including additional ordinary-exception and post-main windows); this report's finding is based on my own reporting-window probe above.

**Required remediation direction.** Make pending/deferred handled termination dominate every exit classification, including ordinary exceptions and both during/after payload emission. Emit exactly one structured failure JSON with `processCleanupFailed: true`, return reserved 86, and make proof attribution reflect actual cleanup proof rather than an unconditional flag. Add regression coverage for this reporting window and ordinary-exception exit paths.

### F-R16-IV-03 — P3 — handled SIGTERM after normal success JSON emits two JSON documents

**Independent reproduction.** Exact embedded namespace and real record-only handler. Probe `main` printed `{"ok": true, "phase": "normal-main-payload"}`, delivered real SIGTERM to self, and returned 0. `_main_exit_code` returned **86**, `pending=1`, `deferred=False`, but stdout had **two JSON lines**: first the normal success payload; second a `processCleanupFailed: true` payload with `runnerError: 'runner observed a deferred SIGTERM after command execution; reporting cleanup failure'`.

**Impact.** Reserved rc and producer fail-closed handling are correct here, so severity is low P3, not loss of cleanup classification. Raw stdout is still two concatenated JSON values rather than the promised single structured cleanup-failure document; a raw consumer could read the first line as success before checking rc.

**Required remediation direction.** Buffer or defer the normal success envelope until pending/deferred termination has been ruled out, then emit only one cleanup-failure JSON with rc 86. Add a test covering signal around the normal success print.

## 3. Diagnostic record

- Probe script `/tmp/r16-independent-verifier/probe_r16_iv.py`: 9,916 bytes, SHA-256 `d0b98f8703e55d602b2e12b75da63a49c2e64486448ff5e1e1d81a1c5ef60316`; preserved mode `0444`.
- Probe output `/tmp/r16-independent-verifier/probe_r16_iv.out.json`: 7,173 bytes, SHA-256 `ac9d8140fe08b537c3581d220c7fa66a94190177c48babdf32803a1cfdcb37cc`; preserved mode `0444`, empty stderr, process exit 0.
- The script imports no probe framework into product files and patches only its own loaded namespace. All owned groups were cleaned; intentional escapes were proven using only these probe-owned children. These are controlled in-process/synthetic probes, not a claim about production host behavior under SIGKILL, `os._exit`, native crash, detached `setsid`, or ordinary record-only SIGTERM.

## 4. Independent official-artifact measurements

All hashes and byte sizes below were freshly measured with `shasum -a 256`, `wc -c`, `stat`, and JSON reads. They match the dispatch pins; matching hashes establish identity/integrity, not correctness of Round-16 source.

| Official artifact under `docs/review/dsh-parity-remediation-2026-12-17/` | SHA-256 | Bytes |
|---|---|---:|
| `evidence/manifest.json` | `002b68adef8fc571b2ef5c99184ee6f58a9dd3eeaee2e9212b2c378ceda7a2f3` | 174878 |
| `evidence/audit.json` | `6e5bd927269dd42cf148a239de0c0064c5caa9f5208bc9fc15b17486c9f606d7` | 46144 |
| `evidence/dispositions.json` | `d6d320a947683512321875060e77b318c6903a75f2a2512bc50a7ef2bac7f659` | 23765 |
| `evidence/provenance/ext-evidence.json` | `e917fc256e2a7f22b7625694ca18c172d29dece5ca8ffa1441730c773527f495` | 21968 |
| `evidence/runtime-witnesses/audit.json` | `f0f8e3b1274e8c900217bd28ebacc729091b0a3bb9c4031f22f6aab925370815` | 3384 |
| `evidence/runtime-witnesses/receipts/EV-RUNTIME-F01-ARMS.json` | `b40d11f5d9a93a2f3cb45f082382ec07e5dba274e2ba93e859703c7165797fbb` | 405279 |
| `evidence/runtime-witnesses/receipts/EV-RUNTIME-D7-CALLS.json` | `8abf48ab5cbe668b4df30d590a5e54542352ee4a68223bcd07f9669d0295532a` | 191044 |
| `evidence/receipts/EV-AF01-ORIGINAL.json` | `e290252e28446b04a8b943d190f9255d812fb5314b1c7dc508da4f0fc6b18c3d` | 15984 |
| `evidence/receipts/EV-AF01-RETRY.json` | `db14c1cdbfe247f5e0e897408fb3937bdb2641584dd013c93ae78668d0a25498` | 17483 |
| `evidence/receipts/EV-BOUND-D08.json` | `640ab2bc3b41f0fbea5de0dc76acbbd50a478e0ac4dd81575bbcd2cae997e029` | 29395 |
| `evidence/receipts/EV-BOUND-EVIDENCE.json` | `9d8e929a5405a0f9b60749768852c4527080cc31f3064d70f326b5540978f37e` | 34607 |
| `evidence/receipts/EV-BOUND-F04.json` | `f5435bc12a2a686eaab46e7d1afc32b4988c77d067344187fe178a26b3937efa` | 63542 |
| `evidence/receipts/EV-BOUND-F05.json` | `b1adfbd339fccd1c5d787f496bca816fe9e2ddaeb163b06199cfdeee93d3ed0e` | 37063 |
| `evidence/receipts/EV-BOUND-F07.json` | `1ddb9efd58f2be0eaf08615f05ce5e74bf941824d46eb4e86c6ae2d695b57e17` | 98073 |
| `claims/claim-corrections.json` | `db2f27a3025041cd3f36cf760283e77e98913307ff7b367345d961e90cd43c42` | 77808 |

- The nested `evidence/runtime-witnesses` tree measured **10 files, 1,391,286 bytes total**. The seven additive receipt files under `evidence/receipts/` (two AF-01 plus five EV-BOUND) were individually hashed and sized as tabulated; the five boundary sibling copies `evidence/boundaries/ext-{d08,evidence,f04,f05,f07}.json` were also independently measured identical in hash and byte size (regular files, not assumed aliases). `host-contract-report.json` (308,068 bytes, SHA-256 `e9dfe2edb8016ede78e5e4ecfd11169aee9af5a2bdd5691573ca8092c107bb9a`) is also present in `boundaries/` and is not one of the seven additive receipt entries; not treated as an error.
- Manifest metadata observed: schema/kind `dsh-parity-evidence-manifest`, `generatedAtUtc=2026-12-18T09:17:04Z`, `inventoryUpdatedAtUtc=2026-12-18T09:23:39Z`, owned `68` (fresh equivalent `63`, fresh L8 `5`, fresh deterministic `68`, omitted `0`), additive `7`, total `75`, sourceTreeFiles `346` records (including directory entry; canonical fingerprint independent count above is `345`).
- **Fresh inventory recomputation, read-only:** called `receipts._receipt_inventory_entries(E)` and `receipts._inventory_digest(entries)` on the actual files: count **75**, digest **`3d2e431deadb7e9b1628d77e5ea2f7d1a72e105171341b685ce52f4f4b1084b1`**; entries equal manifest `receiptInventory.entries`. Recomputing inventory fields on a deep copy in memory via `receipts.apply_manifest_inventory` (no write/refresh function called) matched manifest on every `INVENTORY_FIELDS` member, including `receiptInventory`, additive map, counts/IDs, and `separateEvidenceRoots`.
- **Fresh archive verification, read-only:** `archive.verify_archive(E)` returned `archive_verify=True`, `objectCount=37`, `receiptReferenceCount=75`, `errors=[]`; each equaled `audit.archiveVerification` stored in `audit.json`. No evidence file was created or modified by this verification.
- Audit metadata independently parsed: `pass=true`, `audit_pass=true`, `schema_errors=0`, errors/warnings both empty, `receiptsAudited=75`, comparison `{match: 74, divergence: 1}`, audited owned `68` plus additive `7`. The single divergence is retained and bounded by the disposition metadata; it was not silently changed to match.
- Dispositions metadata: four findings `AF-03`, `AF-04`, `AF-05`, `AF-06`; summary `{findingsTotal: 4, closed: 4, closed_verified_not_a_defect: 4, allClosed: true, allVerifiedNotADefect: true, verdictChanges: 0, existingTestResultDependencyCount: 0}`; top-level `verdictsChanged=false`. No historical verdict was upgraded in this official artifact.
- Provenance metadata: `frozenEvidenceMode=real_read_only_worktree`, frozen commit `98959a6f2682f71ee35c705dddbdfed29d3964b3`, `oldReceiptCount=9`, `affectedOldRowCount=5`, `oldVerdictsUpgraded=0`, `frozenUnchanged=true`, `externalEvidenceClosure=closed_documented_external_limit`, archive absent for the historical declared hashes with absence basis recorded. These are documented external limits, not equivalence upgrades.
- Nested runtime audit parsed: `generatedAtUtc=2026-12-18T09:19:34Z`, `pass=true`, `audit_pass=true`, schema errors 0, errors/warnings empty, receipts audited 2 (F-01 arms and D7 calls), comparison `{match: 2}`, archive object count 3 and receipt references 2.
- Claims sidecar `claims/claim-corrections.json`: `generatedAtUtc=2026-12-18T09:32:10.621Z`, completeness `complete`, `plan.revision=18`. `codeBinding`: receipt `EV-RUNTIME-F01-ARMS`, receipt hash `b40d11…7fbb`, source tree `8558…f8991`, fileCount `345`, HEAD `c185…9b6e1`, `verifiedAgainstCurrentFingerprint=true`, scope excludes the excluded review namespace. `finalEvidenceAudit`: run `final-round16-8558e920`, planRevision `18`, installedHostVersion `0.3.0-rc.4`, canonical source tree `8558…f8991`, manifest/audit/runtimeWitnessAudit/dispositions/provenance hashes and counts match the actual files above; nested inventory digest `ab21de6df2b7cbf12ced2b22481e7bcf3fb6655781ff1fdc346e21f682aec95d` over 10 files/1,391,286 bytes. Earlier pins in `historicalPinClarification` are explicitly labelled superseded historical snapshots, not current authority.

## 5. Independent suite runs and lead log measurements

Both final runs were fresh hermetic runs with `env -i`, private scratch HOME/TMPDIR/PACT_HOME/DSH_HOME/XDG directories under `/tmp/r16-independent-verifier`, `PATH=/Users/mj/n/bin:/Users/mj/.pyenv/versions/3.14.6/bin:/usr/bin:/bin:/usr/sbin:/sbin`, `PACT_PLUGIN_ROOT=WT/vendor/pact-plugin/pact-plugin`, `PYTHONDONTWRITEBYTECODE=1`, and no `CLAUDE_CONFIG_DIR`.

- **Node, directly observed green:** from `WT/adapters/dsh`, `/Users/mj/n/bin/node --test` redirected to `/tmp/r16-independent-verifier/logs/node.log`; background job completion reported `exit code: 0`. Log: **42,801 bytes, 529 lines, SHA-256 `dd2c13d0652ac11fe28748c11b7779b31bfc574fa4a03d038509d1652661821d`**. TAP summary: `tests 496`, `suites 0`, `pass 496`, `fail 0`, `cancelled 0`, `skipped 0`, `todo 0`, `duration_ms 17575.673375`.
- **Python, directly observed green:** from `WT`, `/Users/mj/.pyenv/versions/3.14.6/bin/python3 -B -m pytest -q -p no:cacheprovider --tb=short python/tests`. Background job completion reported `exit code: 0`; wrapper exit file also `0`. Log: **2,933 bytes, 34 lines, SHA-256 `a0283809058ab657a2e39731076f96db0247317a0a266fb06e369dbd93ea9139`**. Pytest summary: **`1416 passed, 1 skipped, 1 warning in 359.57s (0:05:59)`**, i.e. 1,417 collected outcomes as expected (one intentional skip, zero failures/errors). The warning is third-party `anyio` pytest plugin deprecation `PytestRemovedIn10Warning: CallSpec2 has been renamed to CallSpec`; startup also emits the third-party `pytest_asyncio` unset-loop-scope deprecation. Neither is a product failure.
- **Lead Node log measured read-only:** `/tmp/pact-lead-r16-final-node.log` is **42,803 bytes, 529 lines, SHA-256 `e296e6963ce2f6b9d7d82b00a8cf1e201df9303471b2b520f3d74c705f2762b1`**, final TAP summary `tests 496/pass 496/fail 0/cancelled 0/skipped 0/todo 0`, duration `17599.295 ms`. It differs from my log only in timing digits. Lead-reported exit 0 is relayed, not directly observed by me; my own independent direct run above establishes exit 0.
- **Lead Python log was still incomplete at my last measurement:** `/tmp/pact-lead-r16-final-py.log` was **2,156 bytes, 22 newline-terminated lines, SHA-256 `02d3f55e74511703a200bab4b504345c85c9f750d2841aa7a8e56527c2f05862`**, ending mid-progress near 91% dots with no pytest summary or exit status. Therefore I cannot and do not claim to have verified the lead's final Python counts or exit code from that file. My independent direct full Python run completed green as recorded above.

### Final closure and signoff artifacts are stale

- `WT/docs/review/dsh-behavioral-parity-remediation-closure.json`: 142,206 bytes, mtime `2026-12-17T14:59:25-0500`; parsed `generatedAtUtc=2026-12-17T19:59:25Z`. This predates the Round-16 official evidence generated `2026-12-18T09:17:04Z`–`09:23:39Z` and is not a refreshed final closure for HEAD `c185e35a`.
- `WT/docs/review/dsh-behavioral-parity-remediation-closure.md`: 165,348 bytes, mtime `2026-12-17T15:01:36-0500`, likewise unrefreshed Round-7 delivery state.
- No final round-16 closure/signoff exists to certify. Even absent stale closure, confirmed blocking F-R16-IV-01 (and P2/P3 reporting defects) precludes certification.

## 6. Adapter hardening review and scope limits

- Source review found `forge_readiness.js::parseRemoteUrl` recognizes section header `remote "..."` and `url =` keys case-insensitively while matching subsection remote name exactly; origin is preferred via exact `originUrl`, then first URL. The write path uses shared `ensurePrivateDir`, stale-temp cleanup, and `writeStateFileAtomic` from `state_paths.js` with `O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW`, mode 0600, same-UID regular-file checks, fsync, and final target revalidation before rename. `tasks.js` trims string IDs and validates pattern at public normalization boundaries; tests cover invalid/non-string and absent/nonempty distinctions. I inspected these paths and their tests; I did not independently exhaust every filesystem race/foreign-UID attack shape. Warm security peer reported a separate low P3 overlong task-ID normalization inconsistency (F-R16-SEC-03); it is not needed for the blocking verdict here.
- The green 496 Node and 1,417 Python outcomes show no regression in the existing/in-session tests, but neither suite covers the raw-`RuntimeError` wait path or the ordinary-error reporting window reproduced above. Passing tests therefore do not close those gaps.
- Public truth boundaries remain as documented: only catchable handled interruption/injected synthetic error at covered checkpoints is in scope; SIGKILL, `os._exit`, native crash, detached `setsid`, and metadata helpers invoked directly as subprocesses are outside claims. F-01 and D7 official counts are measured controlled wire/bridge scope; D7 intent/diagnostic evidence is not installed-host graceful end evidence; D7/F-05/D-08 and external limits remain shadow/ineligible/external with no oracle upgrades. Static F-TR-01 eligibility is human-maintained, not independently audit-enforced.
- I did not modify product source, tests, docs, official evidence/archive, dispositions, claims sidecar, closure files, or installed host state. Remediation belongs to Round-17 under a new frozen source snapshot, regenerated evidence, refreshed closure/signoff, and fresh independent certification. This report is only the Round-16 honest NOT CERTIFIED record.
