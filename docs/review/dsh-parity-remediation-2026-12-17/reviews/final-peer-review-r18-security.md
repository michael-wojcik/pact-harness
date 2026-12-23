# Round-18 Final Security Verify-Only Peer Review

| Field | Value |
| --- | --- |
| Reviewer | `r17-security-reviewer` (security peer-review lane) |
| Date | 2026-12-18 |
| Reviewed frozen tracked HEAD | `5dbdd85e92a553ff08c8b4ce3ec0311ca9b068f3` |
| Parent | `edf252ba771f74b5df9b145a6425d66821ce175d` |
| Branch / worktree | `fix/dsh-parity-remediation-2026-12-16` / `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16` |
| Independently recomputed canonical source fingerprint | `921f6de7eeb849d9c6724b06b3bb6060346088ab45f28971d0d4bdfed6443c46` / `345` files |
| Round-18 change class | Documentation and documentation-test corrections only; no product source change from `edf252ba` |
| Verdict | **PASS / CLEAN — documentation-only final verify-only signoff** |
| New confirmed findings | **None (P0: 0, P1: 0, P2: 0, P3: 0)** |
| Prior security finding closed in this delta | **F-R17-SEC-04 P3 (documentation-only): RESOLVED** |

## 1. Scope and frozen identity

This is a read-only, verify-only Round-18 review. The only file written inside the worktree by this lane is this new, excluded report. No tracked file, official receipt, aggregate, sidecar, closure report or commit was modified by this review.

`git rev-parse HEAD` returned `5dbdd85e92a553ff08c8b4ce3ec0311ca9b068f3` with parent `edf252ba771f74b5df9b145a6425d66821ce175d`; the commit subject is `docs: reconcile Round-18 delivery observer truth`. Recomputing the canonical source fingerprint at this HEAD with `tools.parity_evidence.receipts.source_tree_fingerprint` returned SHA-256 `921f6de7eeb849d9c6724b06b3bb6060346088ab45f28971d0d4bdfed6443c46` and `fileCount=345`, independently matching the assigned frozen identity. `git diff --check edf252ba..HEAD` exited 0. `git status --short` after review showed only the expected excluded/untracked review and closure artifacts, not tracked modifications.

The assignment described nine tracked files; the actual frozen commit changes **eight** tracked files (`git diff --name-status edf252ba..HEAD`):

- `README.md` (+5/-5)
- `docs/conformance/claim-matrix.json` (+3/-3)
- `docs/conformance/gate-matrix.json` (+9/-9)
- `docs/plans/dsh-behavioral-parity-remediation.md` (+43/-33)
- `docs/platforms/dsh.md` (+47/-43)
- `python/tests/test_claim_matrix.py` (+13/-12)
- `python/tests/test_docs_claims.py` (+242/-150)
- `python/tests/test_gate_matrix.py` (+25/-25)

There are no changes in `adapters/dsh/index.js`, `adapters/dsh/lib/decisions.js`, Python product or contract source, `tools/parity_evidence/receipts.py`, or adapter test code. The count discrepancy is recorded as a scope fact, not a product or security finding. The previously independently reviewed product behavior at `edf252ba` is unchanged; Round-18 edits re-label dated evidence, correct observer prose and tests, and update matrix text.

## 2. Findings

### New Round-18 findings

**None.** No P0, P1, P2 or P3 defect was confirmed in the documentation-only delta.

### F-R17-SEC-04 P3 — RESOLVED (documentation-only)

The prior verified-HOLD wording defect was that the controlling plan claimed cleanup serialization retried only while delivery was `confirmed and untouched`, whereas `tools/parity_evidence/receipts.py:1648-1690` serializes/stages before attaching the observer (`:1648-1665`) and retries while delivery remains *unconfirmed and untouched* (`:1667-1689`), returning immediately when confirmed (`:1673-1674`).

The Round-18 correction is accurate in the controlling surfaces:

- `docs/plans/dsh-behavioral-parity-remediation.md:1055` (Revision 21 §30) states serialization and literal cleanup failsafe are bounded in memory before observer attachment, counts Python `str` characters rather than bytes, explains the active `json.dumps` ASCII-escaping coincidence only, and explicitly withdraws the earlier serialization/confirmed wording and `complete-byte counts`. The plan top summary at line 5 carries the corrected account. Revision 20 §29 is explicitly dated historical and superseded.
- `README.md:188` and `README.md:446` carry the corrected observer lifecycle, strict character-count confirmation, bounded-retry/untouched rule, rc86 behavior and residual exclusions.
- `docs/platforms/dsh.md:675-702` accurately describes serialization/staging before attachment, strict built-in `int` character counts, exact count plus clean flush confirmation, retry only on unconfirmed/untouched zero, immediate return on complete confirmation, no further write after touched or ambiguous delivery, reserved exit 86, and the non-transactional / no-exactly-once limit.
- `docs/conformance/claim-matrix.json:180` and `docs/conformance/gate-matrix.json:58` carry the same corrected observer text.

A phrase scan of these five controlling surfaces found zero remaining occurrences of `retries serialization only while confirmed`, `retries only while delivery is confirmed`, `confirmed and untouched`, or `strict integer complete`; `complete-byte` occurs only inside the explicit withdrawal at plan line 1055. The historical Round-17 section is no longer presented as current byte-count/retry truth.

### Previously confirmed product security findings — carried forward resolved

- **F-R17-SEC-01 P2** (earlier shadow block suppressing an unrelated later enforced block) remains fixed by enforced-first selection at `adapters/dsh/index.js:2701-2713` (post-execute), `:2746-2766` (pre-step refusal), and `:3100-3138` (turn-stopping), with `adapters/dsh/lib/decisions.js` `blockOf` used only for the all-shadow diagnostic.
- **F-R17-SEC-02 P3** (JavaScript `trim` versus Python `strip` blank-gate disagreement) remains fixed by the shared explicit 30-code-point blank predicate in `adapters/dsh/lib/decisions.js:241-253` and `python/src/pact_harness/contract/directives.py:102-114`.
- **F-R17-SEC-03 P3** (cleanup emitter ignoring a writer's `False` result) remains fixed by the strict `_RunnerDeliveryObserver` and checked staging/fallback flow at `tools/parity_evidence/receipts.py:1494-1710` and truthful rc86 ordinary/cleanup classification at `:1738-1884`.

These product files are outside the `edf252ba..5dbdd85e` diff. Focused product tests were rerun at the reviewed HEAD and remained green (section 4).

## 3. Claim and negative-control audit

**Observer wording matches source behavior.** `tools/parity_evidence/receipts.py:1516-1529` marks positive-short, negative, over-range, non-`int` (`type(written) is not int`, so `None` and booleans do not pass) or raised writes as touched/ambiguous, while a strict zero return remains zero-forwarded and untouched. `:1531-1544` marks raised or non-`None` flush ambiguous and sets confirmed flush only when not ambiguous at exact expected length. `:1549-1554` requires not ambiguous, at least one write, exact forwarded length and full clean flush for `confirmed()`. `:1577-1586` confirms only strict full `int` count after write and flush. `:1632-1690` stages cleanup before attaching the observer, retries only unconfirmed/untouched attempts, returns on confirmed complete delivery, suppresses further write once touched/ambiguous, and at `:1691-1710` allows only one checked direct literal failsafe while still untouched. `:1738-1744` always returns reserved exit 86 from cleanup-failure reporting; `:1746-1884` classifies ordinary partial/ambiguous delivery as cleanup failure at exit 86 with the unrecoverable flag suppressing any cleanup suffix. The docs do not promise transactional delivery, exactly-once output or immunity to native/external writers.

**Limits preserved, not broadened.** `docs/platforms/dsh.md:669-673` and `:699-702` explicitly exclude direct file-descriptor writes, pre-bound native or external writers, `SIGKILL`, `os._exit`, native crash and hard termination; state non-transactional/no exactly-once semantics on a broken stream; and retain handled-SIGTERM-only and non-universal-signal-safety limits. `README.md:188,446` and the matrices repeat the same scope. No tracked documentation or test edit removed these exclusions or changed them into universal containment/delivery claims. `docs/platforms/dsh.md:704-714` retains cleanup deadline, PGID and process-tree limits.

**Raw gate policy versus emitted attribution remains accurate.** The shared 30-code-point raw blank set is unchanged in both languages, raw validated gate/origin behavior is independent of sanitized/bounded emitted log fields and rendered guidance, and shadow/off/missing-origin semantics remain diagnostic or inert as documented. The revised tests continue to require the raw-policy statements and still apply negative mutations for host-trim/blank-set substitution, raw emitted fields, wrong origin ordering and fabricated block/refusal attribution. Revision 20's detailed origin/policy assertions are now checked against `plan_history`, its correctly labelled historical addendum, not discarded.

**Task normalization and confinement unchanged.** No task, worker, state or adapter source changed. The focused `tasks.test.js` and `state_confinement.test.js` checks pass within the 91-test focused run. As an incidental confinement observation, a short symlink alias to lane scratch was refused by the worker private-directory check with `MIRROR_SYMLINKED_COMPONENT`; the alias was immediately removed. This is not a Round-18 finding.

**Documentation tests retain negative controls.** `python/tests/test_docs_claims.py` now requires the corrected observer paragraphs on README, DSH page and matrices, explicitly forbids the old serialization/confirmed and byte-count claims in current controlling text, and still runs its negative-control mutations that would turn limited/exact statements into universal delivery, exactly-once/transactional, host-graceful-stop, raw-field, wrong-order or stale-proof claims. Several Round-17c/d raw-policy and provenance controls were moved from the new current addendum to the dated Revision-20 historical addendum where those facts now live, with additional current Round-18 proof/sidecar/negative checks. `test_claim_matrix.py` advances default binding to plan revision 21 / audit round `round18` while retaining revision-20 rejection; `test_gate_matrix.py` updates pinned wording and adds Round-17c/d labels to stale-proof rejection lists without removing prior controls. The changed truth tests pass.

## 4. Independent commands and results

All pytest/node commands used `TMPDIR=/private/tmp/pact-review-db331ca4/r18/r17-security-reviewer/tmp` (the one short-alias exception and its refusal are described below); no `--basetemp` was passed. Pytest additionally used `PYTHONDONTWRITEBYTECODE=1`, `PYTHONPATH=python/src:.`, and `-p no:cacheprovider`.

| Command | Result |
| --- | --- |
| `PYTHONPATH=. python3 -c ... source_tree_fingerprint(Path.cwd())` | `921f6de7eeb849d9c6724b06b3bb6060346088ab45f28971d0d4bdfed6443c46`, `fileCount=345`; exit 0 |
| `pytest -q python/tests/test_docs_claims.py python/tests/test_claim_matrix.py python/tests/test_gate_matrix.py` | **92 passed**, 0 failed, 1 third-party deprecation warning, 2.57s, exit 0 |
| `node --test adapters/dsh/test/turn_stop.test.js adapters/dsh/test/turn_stopping.test.js adapters/dsh/test/tasks.test.js adapters/dsh/test/state_confinement.test.js adapters/dsh/test/pre_advisories.test.js` | **91 passed**, 0 failed, 0 skipped, 5527.15ms, exit 0 |
| `pytest -q python/tests/test_turn_stop_contract.py python/tests/test_parity_evidence.py -k '<13 named R17d delivery regressions>'` | **26 passed**, 153 deselected, 0 failed, 0.42s, exit 0 |
| `git diff --check edf252ba..HEAD` | exit 0 |

**Full Node suite environment caveat (not a finding).** I also ran `TMPDIR=<mandated lane tmp> node --test adapters/dsh/test/*.test.js`. It collected all 512 tests but returned exit 1 with 490 passed and 22 failed. The captured failure output reports `WORKER_SOCKET_PATH_TOO_LONG` for the Unix-domain worker path derived under the mandated scratch directory (observed `actualBytes: 116`, `limitBytes: 104`, `maxPathBytes: 103`); the remaining assertion failures are downstream worker-unavailable failures (20s wait or worker-failed-to-start responses). This is an environment-path limit of the mandated lane directory, not a product regression. I attempted a shorter symlink alias to the same lane scratch directory; the worker correctly refused it with `MIRROR_SYMLINKED_COMPONENT` (`worker.js:113`), so those results are not counted as product passes. The symlink was removed. I therefore report **91 non-worker focused adapter tests passed** independently and do **not** claim an independent 512/512 run; the lead separately reported its final Node 512/512 result. This limitation does not affect the Round-18 documentation-only verdict because no adapter/worker code changed and changed documentation tests passed.

The full Python suite and final official evidence aggregate acceptance are lead-owned and were still in progress/reported separately during this lane; this report does not invent their counts. The security lane's evidence is the frozen diff/fingerprint, source/claim audit and the passing focused commands above.

## 5. Signoff and residual limits

**Security signoff: PASS / CLEAN for frozen tracked HEAD `5dbdd85e92a553ff08c8b4ce3ec0311ca9b068f3`, canonical fingerprint `921f6de7eeb849d9c6724b06b3bb6060346088ab45f28971d0d4bdfed6443c46`.** The Round-18 delta is documentation/tests only, all three prior product findings remain fixed in unchanged product code, F-R17-SEC-04 is resolved by accurate controlling documentation and retained negative tests, and no new confirmed security finding blocks closure.

External and inherent limits remain as explicitly documented: no installed host patch or graceful host stop; no transactional or exactly-once broken-stream delivery; direct-fd/pre-bound/native/external writers, SIGKILL/os._exit/native crash/hard termination outside the observer; handled catchable SIGTERM and controlled checkpoints only; no universal process-tree containment or universal async-signal safety; D7/D8/worktree gates and EXT-F05 retain their frozen dispositions. This signoff is limited to the frozen source reviewed here and excludes later edits; this report is an excluded review artifact and is not evidence for product claims.
