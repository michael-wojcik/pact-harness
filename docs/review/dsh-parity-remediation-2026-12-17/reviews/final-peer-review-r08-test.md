# Round-8 independent test-adequacy and truth review

- Reviewer: `r08-test-reviewer` (fresh independent review; no part in the Round-8 implementation)
- Date: 2026-12-17
- Candidate: tracked HEAD `29424780291cb2d26542666238d84fc4c55ea199`, official final source fingerprint `80e9f967720f95c7048faa6363c026047ff999f4274a34826c29b050d545ec36`, branch `fix/dsh-parity-remediation-2026-12-16`.
- Review workspace: `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16`.
- **Verdict: NOT READY.** One blocking P1 consent-attribution defect is reachable from valid installed-host input and misses the regression suite. The committed candidate also fails two of its own Python ledger tests. An independent real hook reproduction and a fingerprint-exact separate clone distinguish these from the authorized concurrent edits in the shared worktree.

## 1. Findings

| ID | Severity | Disposition | Finding |
| --- | --- | --- | --- |
| R08-T-01 | P1 — blocking | Confirmed independently against frozen adapter and real pinned hook | Distinct questions sharing the same question text lose identity in the hook-facing result; a benign approval can be credited to a skipped command-bearing question and mint merge authority. |
| R08-T-02 | P2 — blocking for the zero-failure acceptance claim | Confirmed independently on a fingerprint-exact clean clone of frozen HEAD | The committed Round-8 ledger still pins 1,340 collected tests and 111 skipped inventory entries. Clean full suite collection is 1,341 and the missing entry is the new parametrized `skip_call#0` test. Two ledger tests fail deterministically. |
| R08-T-03 | P3 — nonblocking test-adequacy observation | No production defect found | The new AF_UNIX boundary test derives its maximum path length from the implementation under test rather than an independent OS oracle. A separate real bind probe confirms the production limit on this Darwin host. |

No other blocking implementation defect was established by this test-and-truth review. The P1 is sufficient by itself for NOT READY. Nothing in this report certifies Round-7 evidence, the in-progress Round-9 remediation, or final closure.

## 2. Integrity, scope and method

- I made no tracked edits and no commits. My only repository output is this excluded review file.
- I inspected the frozen tracked implementation/tests and ran isolated observations. Initial `git status --short` in the shared worktree showed no tracked modifications; only excluded closure mirrors and `docs/review/dsh-parity-remediation-2026-12-17/` were untracked.
- During my full Python run, authorized Round-9 remediation appeared in the shared worktree. Later status showed `M adapters/dsh/lib/tools.js`, `M adapters/dsh/test/tool_normalization.test.js`, and `M python/tests/test_docs_evidence_ledger.py`. Those are not the frozen candidate and I did not make or revert them. In particular, the duplicate-text fail-closed code currently visible in the shared `tools.js` is Round-9 candidate work, not evidence about HEAD `2942478`.
- To avoid attributing shared-worktree mutations to Round 8, I made `/tmp/r08-clone-2942478` as a separate shared-object clone checked out detached at HEAD `2942478`, copied in the vendor/runtime files and excluded evidence needed by the tests, and matched the original worktree file mode metadata. The clean-clone `source_tree_fingerprint()` then reproduced the official fingerprint **exactly**: `80e9f967720f95c7048faa6363c026047ff999f4274a34826c29b050d545ec36`, file count 345. No tracked shared file was changed for this attribution. Temporary paths are working evidence, not deliverables.
- Installation/runtime facts used for the installed-host cross-check came from read-only inspection of the extracted installed DSH ASAR. The pinned hook runs came from repository vendor bytes under the pinned v4.9.5 tree, not from a mock of merge-guard behavior.

## 3. R08-T-01 — duplicate question text misattributes consent (P1, blocking)

### Location and mechanism

In frozen `adapters/dsh/lib/tools.js`, `answersByQuestion(input, value)` starts at line 871. It indexes questions by id at line 890 (`byId.set(question.id, ...)`), then builds the hook-facing answers using plain object `byText` at line 899 and line 943 (`Object.defineProperty(byText, entry.text, ...)`). The key is the question’s display text. The function has per-question protections for duplicate offered option labels and unproven/multi-select modes, and custom answers are tagged. It does not reject or collision-tag two distinct questions that share the same text.
The pinned merge guard reads hook-facing answers keyed by question text. Therefore two questions both titled, for example, `Approve?` each receive the same value from `answers["Approve?"]`. The adapter emits only one such key, so the distinction between the user answering question 1 and skipping question 2 is already erased before the pinned hook evaluates whether a command-bearing description is authorized.
This is not a malformed tool-result case requiring a hostile model or forged shape. Read-only installed-host inspection established that rc.4 AskUserQuestion permits distinct ids with duplicate text (no text-uniqueness schema check), projects `multi_select` to `multiSelect`, and supports explicitly skipped answers with `selected: []`. Its answer-batch validation requires unique ids, all question ids present, and matching length; duplicate question **texts** are allowed. Installed UI source also confirms the adapter’s Recommended-suffix grammar and explicit skip behavior.

### Independent reproduction and observed evidence

The reproduction used the real frozen adapter `events.toolEvent` to project the request/result, then executed the real pinned `hooks/merge_guard_post.py` in a subprocess with its `TOKEN_DIR` redirected to a fresh temporary directory. It did not patch merge-guard logic or synthesize its token.

Bundle: two questions with **distinct ids**, both display text `Approve?`, each with `Yes` / `No` options.

- q1 (benign): `Yes` description enables debug logging; `No` keeps quiet.
- q2 (command-bearing): `Yes` description contains a backtick-delimited `gh pr merge 42`; `No` does not merge.

Cases and observed results:

| Host-valid input answers | Hook-facing `tool_response.answers` | Pinned hook result |
| --- | --- | --- |
| `{"id":"q1","selected":["Yes"]}` and explicit skip `{"id":"q2","selected":[]}` | one key `Approve?` with value `Yes` | exit 0; `additionalContext` says an approval was recorded for a merge on PR #42 and authorizes that command for 15 minutes, at most 2 times; a merge authorization token was created in the temporary token directory. |
| only `{"id":"q1","selected":["Yes"]}` (q2 omitted; this is an additional adapter probe, not the host-valid row — host batch validation requires all question ids, which is why the explicit-skip row above is the decisive reachable case) | same single `Approve?` value | Same merge authorization token/context. |
| both questions answered `No` | `No` | No token; refusal context reports no recognized command. |
| only the benign question present, answered `Yes` (control) | benign `Yes` | `suppressOutput: true`; no token. |

The decisive first row is a normal host-valid bundle: the user approved only the benign q1 and explicitly skipped q2. The projected `tool_input.questions` still showed both multiSelect:false questions; the loss is in answer attribution. The pinned hook then treated the benign Yes as authorization for q2’s merge command.

### Impact

This is a consent/authorization integrity failure at the hook-facing security boundary. The pinned merge guard exists to require a human selecting an exact offered label on the **command-bearing prompt**. Here an unrelated single-select click mints the authorization token and primes command execution authority for a command the user explicitly did not approve. Both auto-approval and explicit-skip presentations are host-supported. The defect is reachable without malformed DTOs, custom text, duplicate option labels, multi-select tagging bugs, or malformed selector modes. It is more than a missing test: the frozen implementation produces the unsafe projection.

### Why the Round-8 suite stayed green, and truthfulness gap

- `adapters/dsh/test/tool_normalization.test.js` has useful real-pinned-hook regressions: helper `runPinnedMergeGuardPost` at line 37, `pinnedAskFrame` at line 597, `real_pinned_merge_guard_multi_select_and_malformed_modes_never_mint_or_consume` at line 1562, and `real_pinned_merge_guard_duplicate_offered_labels_fail_closed_both_orders_and_bundle` at line 1622.
- Line 1629’s same-text assertion concerns duplicated **option labels within one question** (with `commandFirst`/`benignFirst` duplicate option orders), not two distinct questions sharing display text. Searches of the changed tests found no cross-question duplicate-text bundle case, no benign-Yes plus skipped-command-duplicate case, and no regression asserting that such a bundle must fail closed before minting. The Node suite therefore reports 470/470 while missing this root cause.
- Current documentation in `README.md:270-279` (especially 270–271 describing when an ordinary proven single-select click can mint, and 275 describing a dict keyed by question text) and `docs/platforms/dsh.md:361-365` does not disclose this duplicate-text limitation. Claims should not present the mint path as limited to the selected question until attribution is actually injective or the whole ambiguous bundle is refused.
- Suggested remediation direction, **not implemented or certified by this reviewer**: detect duplicate question text (and malformed/duplicate identity) across the whole bundle before projection and fail closed by tagging/refusing all affected answers so no raw exact-click authorization can be credited to an ambiguous prompt; preserve the existing collision-safe handling for multi-select, malformed modes and duplicate offered labels. Add a unit projection test and a real pinned merge-guard regression with two distinct ids/same text, benign q1 Yes plus q2 skip in both orders, plus benign-only and both-No controls. Round-9 work was in progress in the shared worktree at review time; only a fresh committed/frozen candidate can be reviewed for closure.

## 4. R08-T-02 — committed Python ledger does not measure its own tree (P2, blocking for full-suite zero-failure claim)

### Observed on frozen candidate

On the fingerprint-exact clean clone, focused reruns of the originally failing set produced:

- `test_gate_matrix.py`: D7, D2 and D8 tests passed.
- `test_parity_evidence.py`: all three closure positive/negative tests passed.
- `test_claim_matrix.py::test_claim_corrections_sidecar_binds_frozen_truth_and_final_receipts`: passed once its required read-only sibling analysis worktree was made reachable at the isolated clone’s expected relative path.
- Two tests in `test_docs_evidence_ledger.py` still deterministically failed.

Exact failures:

1. **Collected-count pin stale.** Frozen `python/tests/test_docs_evidence_ledger.py:103` declares `P8_COLLECTED = 1340` with a Round-5 remeasurement comment. `test_the_p8_collected_count_is_self_measured` at line 971 independently collects the current tree; assertion at line 1018 reports: `the P8 current-tree pin is stale: pinned 1340, measured 1341; re-measure and update P8_COLLECTED and the P8 ledger together`.
2. **Skip inventory incomplete.** `test_the_skip_inventory_is_complete` starts at line 1332 and expects `len(inventory) == 111` at line 1340, but actual inventory length is 112. Reported difference: `inventory_only=[]`, `tree_only=['python/tests/test_parity_runtime_witnesses.py::test_ask_user_question_projection_is_hook_facing_and_leaves_raw_native_untouched[skip_call#0]']`. That new test begins at `python/tests/test_parity_runtime_witnesses.py:235` and is parametrized; its skip path calls `pytest.skip("node runtime required for runtime-witness tests")`, so the parametrized skip is part of collection/inventory.

### Baseline results and attribution

- Node baseline on frozen tracked files in the shared worktree: `node --test test/*.test.js` from `adapters/dsh` exited 0 with **470 tests, 470 pass, 0 fail, 0 cancelled, 0 skipped** (~24.6s). This asserts what the current Node tests measure, not adequacy against the untested P1 case above.
- Focused Python baseline there: `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=python/src python3 -m pytest -q python/tests/test_claim_matrix.py python/tests/test_gate_matrix.py python/tests/test_docs_claims.py python/tests/test_parity_runtime_witnesses.py` exited 0 with **119 passed, 1 warning**. That focused set omits `test_docs_evidence_ledger.py` and therefore missed both committed ledger defects.
- Full shared-worktree run started on frozen files but overlapped authorized Round-9 tracked edits. Its final result was **9 failed, 1331 passed, 1 skipped, 1 warning in 226.49s**, exit 1. Seven failures were fingerprint/claim/gate/closure assertions sensitive to the now-dirty source and are not attributed to frozen HEAD; the two ledger failures are independent of the edits and reproduce cleanly.
- Fingerprint-exact clone reruns listed above account for all seven: six passed directly and the seventh (`test_claim_matrix` binding) passed with the sibling fixture path restored. Only the two committed ledger assertions fail on the clean candidate.
- The uncommitted docs-truth correction present during review (P8_COLLECTED 1341, inventory 112) is authorized remediation in the shared worktree, not Round-8 evidence. It was not made or committed by this reviewer and cannot retroactively make frozen `2942478` green.

### Impact and acceptance

A clean checkout of the frozen Round-8 candidate cannot pass its own documented full Python validation command and cannot support a zero-failure acceptance statement. Both failures are in the evidence-truth/test-inventory machinery, not an observed production code regression. The fix direction is to land the measured count and exact missing parametrized skip entry together with the synchronized ledger text/assertions, then rerun a full suite on a clean frozen tree. Do not weaken or delete the ledger assertions, and do not report the dirty shared-worktree run as green.

### Full clean-clone run

A full run was launched in the mode-faithful clean clone at fingerprint `80e9f967…`. Its first execution reported **91 failed, 1,249 passed, 1 skipped** in 248.07s. I did **not** attribute those 91 failures to Round 8: on inspecting them, 89 were doctor/vendor tests reporting that the nested vendor checkout resolved HEAD `2942478` rather than pinned `edfea499…`/`v4.9.5`. That was an artifact of my temporary clone setup: I had removed the copied nested `.git` file because its relative gitdir pointed through the original worktree path, which made Git fall back to the outer clone. The production code/tests were not wrong; the vendor metadata for my isolated copy was incomplete.

I restored read-only vendor Git metadata in the temporary clone only (`gitdir: /Users/mj/Sites/pact-harness/.git/worktrees/dsh-parity-remediation-2026-12-16/modules/vendor/pact-plugin`). `git -C vendor/pact-plugin rev-parse HEAD` then returned pinned `edfea49920a29789717c31c856e79e591fe76ab4`, exact tag `v4.9.5`, and the clone fingerprint remained exactly `80e9f967…` (file count 345). I reran all 91 tests from the first run on that repaired clone: **89 passed, only the two committed ledger assertions above failed** (1 warning, 33.33s). The original full shared-worktree run, whose vendor metadata was intact, also did not fail any of those 89. Thus the composite clean-candidate accounting is 1,338 passed, 1 skipped and the 2 intrinsic ledger failures; no other failure is attributed to frozen HEAD. The raw first temporary-clone run is a clone-setup artifact and is not evidence that the candidate has 91 defects.

Logs: `/tmp/r08-clone-full.log` (first run), `/tmp/r08-clone-rerun91-v2.log` (all 91 rerun after repair; warning is the environment’s pytest plugin deprecation, not a test failure).

## 5. R08-T-03 — socket boundary test is implementation-derived (P3, nonblocking observation)

Frozen `adapters/dsh/test/worker_socket_path.test.js` is otherwise a solid addition: it covers derived and configured overlong paths, UTF-8 byte counting (including multibyte characters and NUL in configured names), refusal before filesystem/child changes, typed non-retryable HarnessWorker failure, preservation of genuine stale retry behavior, and a short-path real worker evaluation.

However, helper `afUnixMaxPathBytes()` at lines 74–80 deliberately calls `preparePrivateSocketPath` with an impossible 512-character configured path and returns `error.maxPathBytes` from the implementation itself. Line 90 only requires `maxPathBytes >= 103`. The exact-boundary tests at lines 131 onward then accept max and reject max+1 using that self-derived value. This proves internal consistency/deterministic enforcement but cannot independently detect an off-by-one or wrong platform constant in the production code.

An independent probe using Python `socket(AF_UNIX, SOCK_STREAM).bind()` in fresh `/tmp` directories measured Darwin path byte lengths: **102 bind OK, 103 bind OK, 104 error, 105 error**. This agrees with production `AF_UNIX_SUN_PATH_BYTES = 104` on Darwin, where the 104-byte `sun_path` includes the terminating NUL, so 103 bytes is the maximum usable path. No production defect was found on this host. The Linux 107-byte derived rule was not host-probed and the docs disclosure about that limitation is appropriate.

For stronger test adequacy, use an independent known platform oracle or a real OS bind smoke test at the boundary rather than returning the implementation’s own error field as the expected value. This observation is nonblocking relative to the P1.

## 6. Other reviewed surfaces and positives

- The changed descriptor/plain-data handling, malformed/conflicting multi-select refusal, raw-custom tagging and exact-offered-label restoration are extensively exercised. The real pinned-hook subprocess helpers are a meaningful oracle rather than a mock; the P1 is a missing input class, not a reason to dismiss the existing tests.
- Hermeticity changes are directionally sound: `harvest_root.test.js` clears ambient CLAUDE_CONFIG_DIR for its control; `project_memory_guard.test.js` neutralizes ambient Git global/config include environment and explicitly passes system/core exclude overrides while still exercising real Git; `project_memory_integration.test.js` uses a short `/tmp` scratch root where the AF_UNIX worker requires it. The socket regression is real on this host, subject to the oracle observation above.
- The new Python projection test at `test_parity_runtime_witnesses.py:235` is a useful modest unit witness of snake-only hook-facing input and untouched raw native args; it is not an installed-host end-to-end consent oracle and, being skipped without Node, must be counted honestly in inventory.
- Documentation updates honestly distinguish human-maintained promotion eligibility from mechanical audit checks, and state that generic audit does not read eligibility to justify coverage. That is an improvement in truthfulness and is not itself a runtime enforcement claim.

## 7. Review completion and limits

- This is a frozen Round-8 review, not certification of a later final HEAD. Round-9 edits concurrent in the shared worktree were treated as out-of-scope observations only. Old Round-7 closure/evidence is superseded and was not used as proof.
- The review covered the Round-8 test changes, real installed/pinned interface behavior relevant to them, direct execution baselines, and documentation claims relevant to those findings. It is not a full independent line-by-line security audit of every unrelated subsystem and does not assert absence of defects beyond findings established above.
- Required remediation: close R08-T-01 at the implementation boundary with regressions through the real pinned hook; land and commit the Python census correction; regenerate/freeze/audit evidence and closure for the new candidate; then obtain a fresh independent review. No closure artifact was edited by this reviewer.

## 8. Evidence index (not deliverables)

- `/tmp/r08-node-baseline.log` — 470/470 frozen Node baseline.
- `/tmp/r08-py-targeted.log` — focused Python 119 passed.
- `/tmp/r08-py-full.log` — mixed shared-worktree full run: 9 failed/1331 passed/1 skipped; used only with the concurrent-edit attribution above.
- `/tmp/r08-clone-nine-v3.log` — mode-faithful clean clone targeted nine originals: six passed, three failed (two ledger defects plus missing external fixture path).
- `/tmp/r08-clone-claim-v4.log` — the claim-binding test passed after restoring only the expected read-only sibling fixture path.
- `/tmp/r08-clone-full.log` — full temporary-clone run before vendor metadata repair: 91 failures, 89 of which were diagnosed as clone artifacts.
- `/tmp/r08-clone-rerun91-v2.log` — all 91 rerun on repaired temporary clone: 89 passed, exactly the two committed ledger tests failed.
- `/tmp/r08-clone-2942478` — temporary read-only-attribution clone with matching mode metadata; not a final deliverable.
